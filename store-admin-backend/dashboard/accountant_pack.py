"""Tax accountant (税理士) handoff packs, monthly checklist, dashboard radar,
and full tenant data export (ZIP).

All ZIP archives are streamed from in-memory `io.BytesIO` buffers — zero
temporary files left on the 1.7G server's disk."""
import csv
import io
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from branches.models import Branch
from common.accounting import EXPENSE_CATEGORY_JA
from common.features import org_visible_feature_enabled
from dailyreports.models import CashRegisterDefaults, DailyReport
from inventory.models import Stock
from paymentmethods.models import PaymentMethodDef
from purchasing.models import (
    PurchaseRecord, Supplier, SupplierMonthlyPayableOverride,
)
from purchasing.services import compute_prior_purchase_deltas, resolve_supplier_payment_statuses
from staff.models import StaffMember

from .accounting_export import build_accounting_csv
from .analysis import _d, build_monthly_analysis, month_bounds
from .models import MonthlyClosing, MonthlyExpense


def _csv_bytes(rows, encoding='utf-8-sig') -> bytes:
    buf = io.StringIO(newline='')
    writer = csv.writer(buf, lineterminator='\r\n')
    for r in rows:
        writer.writerow(r)
    return buf.getvalue().encode(encoding, errors='replace')


def build_monthly_checklist(*, branch_ids, year: int, month: int, include_tax: bool = True):
    """Automated pre-closing / tax-accountant audit checklist for one month."""
    month_start, month_end = month_bounds(year, month)
    today = timezone.localdate()
    check_end = min(month_end, today) if (year == today.year and month == today.month) else month_end

    reports = list(
        DailyReport.objects.filter(
            branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end,
        ).select_related('branch')
    )
    reported_pairs = {(r.branch_id, r.date) for r in reports}

    # 1. Missing daily reports (up to check_end)
    missing_dates = []
    if check_end >= month_start and branch_ids:
        cur = month_start
        while cur <= check_end:
            missing_branches = [bid for bid in branch_ids if (bid, cur) not in reported_pairs]
            if missing_branches:
                missing_dates.append({'date': cur.isoformat(), 'branchIds': missing_branches})
            cur += timedelta(days=1)

    # 2. Active suppliers this month missing T+13 Qualified Invoice number
    purchases = list(
        PurchaseRecord.objects.filter(
            branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end,
        ).select_related('supplier')
    )
    supplier_totals = defaultdict(Decimal)
    supplier_objs = {}
    for p in purchases:
        supplier_totals[p.supplier_id] += _d(p.amount)
        supplier_objs[p.supplier_id] = p.supplier

    suppliers_missing_invoice = (
        [
            {
                'supplierId': sid,
                'supplierName': supplier_objs[sid].name,
                'amount': str(amt),
            }
            for sid, amt in sorted(supplier_totals.items(), key=lambda kv: kv[1], reverse=True)
            if amt != 0 and not (supplier_objs[sid].invoice_number or '').strip()
        ]
        if include_tax
        else []
    )

    # 3. Uncategorized daily-report expenses (blank or 'other')
    uncategorized_expenses = 0
    uncategorized_amount = Decimal('0')
    for r in reports:
        for exp in r.expenses or []:
            amt = _d(exp.get('amount'))
            if amt > 0 and not (exp.get('category') or '').strip():
                uncategorized_expenses += 1
                uncategorized_amount += amt

    # 4. Cash register discrepancies (only where counts were entered)
    defaults_by_branch = {
        d.branch_id: d.expected_total
        for d in CashRegisterDefaults.objects.filter(branch_id__in=branch_ids)
    }
    cash_discrepancies = []
    for r in reports:
        counts = r.cash_register_counts or {}
        if not any(int(v or 0) > 0 for v in counts.values()):
            continue
        float_map = r.cash_register_float or {}
        actual = 0
        for denom in ('10000', '5000', '1000', '500', '100', '50', '10', '5', '1'):
            qty = int(counts.get(denom, 0) or 0) + int(float_map.get(denom, 0) or 0)
            actual += int(denom) * qty
        expected = defaults_by_branch.get(r.branch_id, 0)
        diff = actual - expected
        if diff != 0:
            cash_discrepancies.append({
                'date': r.date.isoformat(),
                'branchId': r.branch_id,
                'difference': diff,
            })

    # 5. Unpaid suppliers this month (single per-branch source of truth)
    org_id = Branch.objects.filter(id__in=branch_ids).values_list('organization_id', flat=True).first()
    pay_map = resolve_supplier_payment_statuses(org_id, month_start, branch_ids, supplier_ids=supplier_totals.keys()) if org_id else {}
    paid_ids = {sid for sid, st in pay_map.items() if st.get('paid')}
    unpaid_suppliers = [
        {'supplierId': sid, 'supplierName': supplier_objs[sid].name, 'amount': str(amt)}
        for sid, amt in supplier_totals.items()
        if amt > 0 and sid not in paid_ids
    ]

    closings = list(
        MonthlyClosing.objects.filter(branch_id__in=branch_ids, month=month_start)
        .select_related('closed_by')
    )
    closed_branch_ids = [c.branch_id for c in closings if c.status == MonthlyClosing.Status.CLOSED]

    return {
        'month': f'{year}-{month:02d}',
        'closedBranchIds': closed_branch_ids,
        'allClosed': bool(branch_ids) and len(closed_branch_ids) == len(branch_ids),
        'missingReportDatesCount': len(missing_dates),
        'missingReportDates': missing_dates[:31],
        'suppliersMissingInvoiceCount': len(suppliers_missing_invoice),
        'suppliersMissingInvoice': suppliers_missing_invoice[:20],
        'uncategorizedExpenseCount': uncategorized_expenses,
        'uncategorizedExpenseAmount': str(uncategorized_amount),
        'cashDiscrepancyCount': len(cash_discrepancies),
        'cashDiscrepancies': cash_discrepancies[:20],
        'unpaidSuppliersCount': len(unpaid_suppliers),
        'unpaidSuppliersAmount': str(sum((_d(u['amount']) for u in unpaid_suppliers), Decimal('0'))),
    }


def build_accountant_pack_zip(*, organization, branch_ids, year: int, month: int, fmt: str = 'freee', encoding: str = 'utf8') -> bytes:
    """Bundles a complete monthly tax-accountant handoff ZIP."""
    ym = f'{year}-{month:02d}'
    month_start, month_end = month_bounds(year, month)
    csv_enc = 'cp932' if encoding == 'sjis' else 'utf-8-sig'

    include_wages_total = (
        org_visible_feature_enabled(organization, 'wages')
        and org_visible_feature_enabled(organization, 'wages_total')
    )
    include_tax = org_visible_feature_enabled(organization, 'tax')

    # 1. Journal CSV
    journal_bytes = build_accounting_csv(
        branch_ids=branch_ids, year=year, month=month, fmt=fmt, encoding=encoding,
        include_tax=include_tax,
    )

    # 2. P&L + Category + Tax Summary CSV
    analysis = build_monthly_analysis(
        branch_ids=branch_ids, year=year, month=month,
        is_admin_all_branches=len(branch_ids) > 1, locale='ja',
        include_wages_total=include_wages_total,
        include_tax=include_tax,
    )
    pnl_rows = [
        ['区分', '項目', '金額(円)'],
        ['損益', '売上高', analysis['revenue']],
        ['損益', '仕入高', analysis['purchasing']],
        ['損益', '日報経費', analysis['expenses']],
        ['損益', '月次固定費', analysis['fixedExpenses']],
        ['損益', 'キャッシュレス手数料(概算)', analysis['estimatedPaymentFees']],
    ]
    if include_wages_total and 'wagesTotal' in analysis:
        pnl_rows.append(['損益', '確定済み給与', analysis['wagesTotal']])
    pnl_rows.append(['損益', '営業利益目安(給与除く)', analysis['estimatedOperatingProfitExclWages']])
    if include_wages_total and 'estimatedOperatingProfitInclWages' in analysis:
        pnl_rows.append(['損益', '営業利益目安(給与含む)', analysis['estimatedOperatingProfitInclWages']])
    pnl_rows.extend([
        [],
        ['勘定科目別経費', '科目名', '日報経費', '月次固定費', '合計'],
    ])
    for cat in analysis['expenseByCategory']:
        pnl_rows.append(['経費', cat['nameJa'], cat['dailyAmount'], cat['fixedAmount'], cat['totalAmount']])
    if include_tax and analysis['taxBreakdown']:
        pnl_rows.append([])
        pnl_rows.append(['税率別支出', '税率', '仕入', '日報経費', '月次固定費', '合計'])
        for tb in analysis['taxBreakdown']:
            lbl = '未入力' if tb['taxRate'] == 'unspecified' else f"{tb['taxRate']}%"
            pnl_rows.append(['税率', lbl, tb['purchasing'], tb['expenses'], tb['fixedExpenses'], tb['total']])

    # Include accountant handoff notes from MonthlyClosing
    closings = list(MonthlyClosing.objects.filter(branch_id__in=branch_ids, month=month_start).select_related('branch'))
    if any(c.accountant_note for c in closings):
        pnl_rows.append([])
        pnl_rows.append(['月次メモ', '店舗', 'ステータス', '税理士向けメモ'])
        for c in closings:
            if c.accountant_note:
                pnl_rows.append(['メモ', c.branch.name_ja or c.branch.name_zh, c.status, c.accountant_note])

    # 3. Suppliers Payables + Invoice Numbers CSV
    purchases_by_sup = defaultdict(Decimal)
    for row in (
        PurchaseRecord.objects
        .filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end)
        .values('supplier_id')
        .annotate(total=Sum('amount'))
    ):
        purchases_by_sup[row['supplier_id']] = _d(row['total'])

    overrides = {}
    if len(branch_ids) == 1:
        overrides = dict(
            SupplierMonthlyPayableOverride.objects.filter(
                supplier__organization=organization, branch_id=branch_ids[0], month=month_start,
            ).values_list('supplier_id', 'amount')
        )
    payments = resolve_supplier_payment_statuses(organization.id, month_start, branch_ids)

    if include_tax:
        sup_rows = [['仕入先名', 'インボイス番号', '既定税率', '当月未払金(円)', '支払状況', '支払日', '振込先銀行', '支店', '口座種別', '口座番号', '名義カナ']]
    else:
        sup_rows = [['仕入先名', '当月未払金(円)', '支払状況', '支払日', '振込先銀行', '支店', '口座種別', '口座番号', '名義カナ']]
    for sup in Supplier.objects.filter(organization=organization).order_by('name'):
        payable = overrides.get(sup.id, purchases_by_sup.get(sup.id, Decimal('0')))
        if payable == 0 and sup.id not in payments:
            continue
        pay = payments.get(sup.id)
        pay_paid = bool(pay and pay.get('paid'))
        pay_date = pay.get('paid_date') if pay else None
        if include_tax:
            sup_rows.append([
                sup.name,
                sup.invoice_number,
                f'{sup.default_tax_rate}%' if sup.default_tax_rate else '',
                str(int(payable)),
                '支払済' if pay_paid else '未払',
                pay_date.isoformat() if pay_date else '',
                sup.bank_name,
                sup.branch_name,
                sup.account_type,
                sup.account_number,
                sup.account_holder_furigana,
            ])
        else:
            sup_rows.append([
                sup.name,
                str(int(payable)),
                '支払済' if pay_paid else '未払',
                pay_date.isoformat() if pay_date else '',
                sup.bank_name,
                sup.branch_name,
                sup.account_type,
                sup.account_number,
                sup.account_holder_furigana,
            ])

    # 4. Wages Summary CSV (confirmed/locked — only when BOTH wages & wages_total are enabled)
    wage_rows = [['店舗', 'スタッフ名', '雇用形態', '出勤日数', '総勤務時間(分)', '交通費', '賞与', '支給見込合計(円)', '締め状態']]
    if include_wages_total:
        try:
            from wages.models import WageEmployeeResult, WageMonthlyClosing

            for r in (
                WageEmployeeResult.objects
                .filter(
                    closing__branch_id__in=branch_ids,
                    closing__month=month_start,
                    closing__status__in=(WageMonthlyClosing.Status.CONFIRMED, WageMonthlyClosing.Status.LOCKED),
                )
                .select_related('closing__branch', 'employee')
                .order_by('closing__branch_id', 'employee__name')
            ):
                wage_rows.append([
                    r.closing.branch.name_ja or r.closing.branch.name_zh,
                    r.employee.name,
                    r.employment_type,
                    str(r.attendance_days),
                    str(r.total_minutes),
                    str(int(r.transportation_amount)),
                    str(int(r.bonus_amount)),
                    str(int(r.estimated_total)),
                    r.closing.status,
                ])
        except Exception:
            pass

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f'01_journal_{fmt}_{ym}.csv', journal_bytes)
        zf.writestr(f'02_pnl_summary_{ym}.csv', _csv_bytes(pnl_rows, encoding=csv_enc))
        zf.writestr(f'03_suppliers_payables_{ym}.csv', _csv_bytes(sup_rows, encoding=csv_enc))
        if include_wages_total and len(wage_rows) > 1:
            zf.writestr(f'04_wages_summary_{ym}.csv', _csv_bytes(wage_rows, encoding=csv_enc))
    return zip_buf.getvalue()


def build_tenant_full_export_zip(*, organization) -> bytes:
    """One-click full tenant data export (no vendor lock-in)."""
    branch_ids = list(Branch.objects.filter(organization=organization).values_list('id', flat=True))
    branch_names = {b.id: (b.name_ja or b.name_zh) for b in Branch.objects.filter(organization=organization)}

    # Branches
    branch_rows = [['branch_id', 'code', 'name_zh', 'name_ja', 'monthly_revenue_target']]
    for b in Branch.objects.filter(organization=organization):
        branch_rows.append([b.id, b.code, b.name_zh, b.name_ja, str(b.monthly_revenue_target or '')])

    # Daily Reports
    dr_rows = [['date', 'branch', 'total_revenue', 'total_customers', 'group_count', 'expenses_total', 'note']]
    for r in DailyReport.objects.filter(branch_id__in=branch_ids).order_by('date', 'branch_id'):
        exp_sum = sum((_d(e.get('amount')) for e in (r.expenses or [])), Decimal('0'))
        dr_rows.append([
            r.date.isoformat(), branch_names.get(r.branch_id, r.branch_id),
            str(int(r.total_revenue)), str(r.total_customers), str(r.group_count),
            str(int(exp_sum)), r.note or '',
        ])

    # Purchases
    pur_rows = [['date', 'branch', 'supplier', 'record_type', 'tax_rate', 'item_name', 'quantity', 'unit_price', 'amount', 'note']]
    for p in PurchaseRecord.objects.filter(branch_id__in=branch_ids).select_related('supplier').order_by('date', 'id'):
        pur_rows.append([
            p.date.isoformat(), branch_names.get(p.branch_id, p.branch_id), p.supplier.name,
            p.record_type, p.tax_rate, p.item_name, str(p.quantity), str(int(p.unit_price)), str(int(p.amount)), p.note,
        ])

    # Suppliers
    sup_rows = [['name', 'category', 'invoice_number', 'default_tax_rate', 'contact', 'phone', 'bank_name', 'branch_name', 'account_type', 'account_number', 'account_holder_furigana', 'note']]
    for s in Supplier.objects.filter(organization=organization):
        sup_rows.append([
            s.name, s.category, s.invoice_number, s.default_tax_rate, s.contact, s.phone,
            s.bank_name, s.branch_name, s.account_type, s.account_number, s.account_holder_furigana, s.note,
        ])

    # Monthly Expenses
    fe_rows = [['month', 'branch', 'category', 'name', 'amount', 'tax_rate', 'is_recurring', 'note']]
    for fe in MonthlyExpense.objects.filter(branch_id__in=branch_ids).order_by('month', 'branch_id'):
        fe_rows.append([
            fe.month.strftime('%Y-%m'), branch_names.get(fe.branch_id, fe.branch_id),
            EXPENSE_CATEGORY_JA.get(fe.category, fe.category), fe.name, str(int(fe.amount)),
            fe.tax_rate, '1' if fe.is_recurring else '0', fe.note,
        ])

    # Staff
    staff_rows = [['branch', 'name', 'role', 'employment_type', 'status']]
    for st in StaffMember.objects.filter(branch_id__in=branch_ids):
        staff_rows.append([branch_names.get(st.branch_id, st.branch_id), st.name, st.role, st.employment_type, st.status])

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('branches.csv', _csv_bytes(branch_rows))
        zf.writestr('daily_reports.csv', _csv_bytes(dr_rows))
        zf.writestr('purchases.csv', _csv_bytes(pur_rows))
        zf.writestr('suppliers.csv', _csv_bytes(sup_rows))
        zf.writestr('monthly_expenses.csv', _csv_bytes(fe_rows))
        zf.writestr('staff.csv', _csv_bytes(staff_rows))
    return buf.getvalue()


def build_dashboard_radar(*, organization, branch_ids):
    """Real-time action radar for the Dashboard: missing yesterday reports,
    unpaid monthly payables, >10% purchase price spikes, low stock, pending
    attendance corrections, and monthly revenue target progress."""
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    month_start = today.replace(day=1)

    branches = list(Branch.objects.filter(id__in=branch_ids))

    # 1. Missing yesterday reports
    reported_yesterday = set(
        DailyReport.objects.filter(branch_id__in=branch_ids, date=yesterday).values_list('branch_id', flat=True)
    )
    missing_yesterday_branches = [
        {'id': b.id, 'nameZh': b.name_zh, 'nameJa': b.name_ja}
        for b in branches
        if b.id not in reported_yesterday
    ]

    # 2. Unpaid suppliers this month (single per-branch source of truth)
    pur_by_sup = {
        row['supplier_id']: _d(row['total'])
        for row in PurchaseRecord.objects.filter(
            branch_id__in=branch_ids, date__gte=month_start, date__lte=today,
        ).values('supplier_id').annotate(total=Sum('amount'))
        if _d(row['total']) > 0
    }
    pay_map = resolve_supplier_payment_statuses(organization.id, month_start, branch_ids, supplier_ids=pur_by_sup.keys())
    paid_ids = {sid for sid, st in pay_map.items() if st.get('paid')}
    unpaid_items = {sid: amt for sid, amt in pur_by_sup.items() if sid not in paid_ids}

    # 3. Price spikes (>=15% up vs prior purchase) this month
    recent_purchases = list(
        PurchaseRecord.objects
        .filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=today, record_type='purchase')
        .select_related('supplier')
        .order_by('-date', '-id')[:100]
    )
    deltas = compute_prior_purchase_deltas(recent_purchases)
    spikes = []
    seen_items = set()
    for p in recent_purchases:
        info = deltas.get(p.id)
        if not info or info.get('direction') != 'up':
            continue
        pct = info.get('delta_percent')
        if pct is None or float(pct) < 15.0:
            continue
        key = (p.supplier_id, p.item_name_normalized)
        if key in seen_items:
            continue
        seen_items.add(key)
        spikes.append({
            'itemName': p.item_name,
            'supplierName': p.supplier.name,
            'date': p.date.isoformat(),
            'unitPrice': int(p.unit_price),
            'priorUnitPrice': int(info['prior_unit_price']),
            'deltaPct': round(float(pct), 1),
        })
        if len(spikes) >= 3:
            break

    # 4. Low stock count (only when inventory feature is enabled)
    low_stock_count = 0
    if org_visible_feature_enabled(organization, 'inventory'):
        for st in Stock.objects.filter(branch_id__in=branch_ids, product__status='active').select_related('product'):
            if st.product.low_stock_threshold is not None and st.quantity <= st.product.low_stock_threshold:
                low_stock_count += 1

    # 5. Pending attendance correction requests (only when attendance feature is enabled)
    pending_corrections = 0
    if org_visible_feature_enabled(organization, 'attendance'):
        try:
            from scheduling.models import AttendanceCorrectionRequest

            pending_corrections = AttendanceCorrectionRequest.objects.filter(
                branch_id__in=branch_ids, status=AttendanceCorrectionRequest.Status.PENDING,
            ).count()
        except Exception:
            pass

    # 5b. Overdue credit invoices (売掛請求書)
    overdue_invoices_count = 0
    overdue_invoices_amount = Decimal('0')
    try:
        from billing.models import Invoice

        overdue_qs = Invoice.objects.filter(
            organization=organization,
            branch_id__in=branch_ids,
            status=Invoice.Status.ISSUED,
            due_date__lt=today,
        )
        overdue_invoices_count = overdue_qs.count()
        overdue_invoices_amount = _d(overdue_qs.aggregate(s=Sum('total_amount'))['s'])
    except Exception:
        pass

    # 6. Monthly revenue target & purchasing ratio alert
    month_revenue = _d(
        DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=today)
        .aggregate(s=Sum('total_revenue'))['s']
    )
    month_purchasing = _d(
        PurchaseRecord.objects.filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=today)
        .aggregate(s=Sum('amount'))['s']
    )
    targets = [b.monthly_revenue_target for b in branches if b.monthly_revenue_target]
    total_target = sum(targets, Decimal('0')) if targets else None
    target_pct = round(float(month_revenue / total_target * 100), 1) if total_target else None

    purchasing_ratio_pct = round(float(month_purchasing / month_revenue * 100), 1) if month_revenue > 0 else None
    alert_thresholds = [float(b.purchasing_ratio_alert_pct) for b in branches if b.purchasing_ratio_alert_pct]
    alert_threshold = min(alert_thresholds) if alert_thresholds else None

    return {
        'yesterday': yesterday.isoformat(),
        'missingYesterdayBranches': missing_yesterday_branches,
        'unpaidSuppliersCount': len(unpaid_items),
        'unpaidSuppliersAmount': str(sum(unpaid_items.values(), Decimal('0'))),
        'priceSpikes': spikes,
        'lowStockCount': low_stock_count,
        'pendingCorrectionsCount': pending_corrections,
        'monthRevenue': str(month_revenue),
        'monthlyRevenueTarget': str(total_target) if total_target is not None else None,
        'revenueTargetPct': target_pct,
        'purchasingRatioPct': purchasing_ratio_pct,
        'purchasingRatioAlertPct': alert_threshold,
        'purchasingRatioExceeded': bool(
            purchasing_ratio_pct is not None and alert_threshold is not None and purchasing_ratio_pct > alert_threshold
        ),
        'overdueInvoicesCount': overdue_invoices_count,
        'overdueInvoicesAmount': str(overdue_invoices_amount),
    }
