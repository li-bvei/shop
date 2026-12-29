"""
Monthly / yearly business analysis — the real aggregation. The "本月重点"
findings are worked out from the same rows in `highlights.py`: deterministic
rules, no external AI anywhere, every finding with the numbers behind it.

Terminology guardrails (do not relax these without the user's explicit
sign-off — see the project spec this module was built against):
  - "暂定经营差额" is revenue minus purchasing minus expenses. It is NOT
    profit (it excludes rent, utilities, payroll, depreciation, tax, etc.)
    and must never be labeled "利润" anywhere in the API or the frontend
    that renders it. (Hourly/temp wages used to be subtracted here too;
    that line was removed at the user's request — payroll now lives only
    in the dedicated 工资 feature.)
  - The purchasing/revenue ratio is not "毛利率" (gross margin) — it only
    covers ingredient/goods purchasing, not all cost of goods sold.
  - Anomaly findings use neutral wording ("建议确认" / "与通常数据差异较
    大") — never words implying wrongdoing.

Every table is read once per request, as plain rows with only the columns
used here — the page adds up thousands of reports and purchases for a year,
and full model objects (with each report's cash count, or each edit's whole
snapshot) cost several times the memory for nothing.
"""
import unicodedata
from collections import defaultdict
from datetime import date as date_cls
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from branches.models import Branch
from common.accounting import EXPENSE_CATEGORY_JA, EXPENSE_CATEGORY_ZH, TAX_RATE_0, TAX_RATE_8, TAX_RATE_10
from dailyreports.models import DailyReport, DailyReportHistory
from paymentmethods.models import DEFAULT_METHOD_SPECS, PaymentMethodDef
from purchasing.models import PurchaseRecord, Supplier

from . import highlights
from .models import MonthlyExpense

WEEKDAY_NAMES_ZH = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
WEEKDAY_NAMES_JA = ['月曜', '火曜', '水曜', '木曜', '金曜', '土曜', '日曜']


def _d(value):
    """Decimal-safe conversion — JSON-sourced amounts must go through
    Decimal(str(value)), never Decimal(float) or plain float arithmetic."""
    if value is None:
        return Decimal('0')
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def month_bounds(year, month):
    start = date_cls(year, month, 1)
    next_start = date_cls(year + 1, 1, 1) if month == 12 else date_cls(year, month + 1, 1)
    return start, next_start - timedelta(days=1)


def previous_month(year, month):
    """January's previous month is correctly December of the prior year."""
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _pct_delta(curr, prev):
    if not prev:
        return None
    return round(float((curr - prev) / prev * 100), 1)


def _payment_method_breakdown(reports):
    """Sums DailyReport.payment_amounts (keyed by the real PaymentMethodDef
    id, per the established convention) across the given reports."""
    totals = defaultdict(Decimal)
    for report in reports:
        for method_id, amount in (report.payment_amounts or {}).items():
            totals[method_id] += _d(amount)
    return totals


def _expense_total(reports):
    total = Decimal('0')
    for report in reports:
        for expense in report.expenses or []:
            total += _d(expense.get('amount'))
    return total


def _expense_by_category(reports, fixed_expenses):
    """Sums daily-report expenses and monthly fixed expenses by category."""
    daily_totals = defaultdict(Decimal)
    fixed_totals = defaultdict(Decimal)
    for report in reports:
        for expense in report.expenses or []:
            amt = _d(expense.get('amount'))
            if amt:
                cat = expense.get('category') or 'other'
                daily_totals[cat] += amt
    for fe in fixed_expenses:
        amt = _d(fe.amount)
        if amt:
            fixed_totals[fe.category or 'other'] += amt
    all_cats = set(daily_totals.keys()) | set(fixed_totals.keys())
    rows = []
    for cat in all_cats:
        d_amt = daily_totals.get(cat, Decimal('0'))
        f_amt = fixed_totals.get(cat, Decimal('0'))
        rows.append({
            'category': cat,
            'nameJa': EXPENSE_CATEGORY_JA.get(cat, cat),
            'nameZh': EXPENSE_CATEGORY_ZH.get(cat, cat),
            'dailyAmount': str(d_amt),
            'fixedAmount': str(f_amt),
            'totalAmount': str(d_amt + f_amt),
        })
    rows.sort(key=lambda r: Decimal(r['totalAmount']), reverse=True)
    return rows


def _tax_breakdown(reports, purchases, fixed_expenses):
    """Summarizes outgoing spending (purchasing, daily expenses, fixed expenses)
    by Japanese consumption tax rate (10% / 8% / 0% / unspecified). Blank or
    missing tax rates are grouped into `unspecified` rather than guessed."""
    valid = (TAX_RATE_10, TAX_RATE_8, TAX_RATE_0)
    buckets = {
        TAX_RATE_10: {'purchasing': Decimal('0'), 'expenses': Decimal('0'), 'fixedExpenses': Decimal('0')},
        TAX_RATE_8: {'purchasing': Decimal('0'), 'expenses': Decimal('0'), 'fixedExpenses': Decimal('0')},
        TAX_RATE_0: {'purchasing': Decimal('0'), 'expenses': Decimal('0'), 'fixedExpenses': Decimal('0')},
        'unspecified': {'purchasing': Decimal('0'), 'expenses': Decimal('0'), 'fixedExpenses': Decimal('0')},
    }
    has_unspecified = False
    for p in purchases:
        rate = p.tax_rate if p.tax_rate in valid else 'unspecified'
        if rate == 'unspecified':
            has_unspecified = True
        buckets[rate]['purchasing'] += _d(p.amount)
    for report in reports:
        for expense in report.expenses or []:
            amt = _d(expense.get('amount'))
            if not amt:
                continue
            raw_rate = str(expense.get('taxRate') or '').strip()
            rate = raw_rate if raw_rate in valid else 'unspecified'
            if rate == 'unspecified':
                has_unspecified = True
            buckets[rate]['expenses'] += amt
    for fe in fixed_expenses:
        rate = fe.tax_rate if fe.tax_rate in valid else 'unspecified'
        if rate == 'unspecified':
            has_unspecified = True
        buckets[rate]['fixedExpenses'] += _d(fe.amount)
    keys = [TAX_RATE_10, TAX_RATE_8, TAX_RATE_0]
    if has_unspecified:
        keys.append('unspecified')
    return [
        {
            'taxRate': rate,
            'purchasing': str(buckets[rate]['purchasing']),
            'expenses': str(buckets[rate]['expenses']),
            'fixedExpenses': str(buckets[rate]['fixedExpenses']),
            'total': str(buckets[rate]['purchasing'] + buckets[rate]['expenses'] + buckets[rate]['fixedExpenses']),
        }
        for rate in keys
    ]


def _wages_total(branch_ids, start_month, end_month):
    """Confirmed/locked payroll totals from the wages module for optional P&L view."""
    try:
        from wages.models import WageEmployeeResult, WageMonthlyClosing
    except Exception:
        return Decimal('0')
    total = (
        WageEmployeeResult.objects
        .filter(
            closing__branch_id__in=branch_ids,
            closing__month__gte=start_month,
            closing__month__lte=end_month,
            closing__status__in=(WageMonthlyClosing.Status.CONFIRMED, WageMonthlyClosing.Status.LOCKED),
        )
        .aggregate(total=Sum('estimated_total'))['total']
    )
    return _d(total)


# The default methods' names, so a branch that typed "現金" as a custom name is
# still the same method as another branch's built-in cash row.
_DEFAULT_KEY_BY_CODE = {code: i18n_key for code, i18n_key, _, _ in DEFAULT_METHOD_SPECS}
_DEFAULT_KEY_BY_NAME = {
    '現金': 'paymentMethod.cash', '现金': 'paymentMethod.cash',
    'クレジットカード': 'paymentMethod.creditCard', 'クレジット': 'paymentMethod.creditCard',
    '信用卡': 'paymentMethod.creditCard',
    'paypay': 'paymentMethod.paypay',
    '電子マネー': 'paymentMethod.emoney', '电子货币': 'paymentMethod.emoney',
    'ポイント': 'paymentMethod.points', '积分': 'paymentMethod.points',
    'wechat pay': 'paymentMethod.wechat', 'wechatpay': 'paymentMethod.wechat', 'wechat': 'paymentMethod.wechat',
    '微信': 'paymentMethod.wechat', '微信支付': 'paymentMethod.wechat',
    '大阪プレミアム券': 'paymentMethod.osakaCoupon',
    '掛金': 'paymentMethod.onCredit',
    '昨日不足分': 'paymentMethod.previousShortage',
}


def _payment_method_identity(method):
    """(key, i18n key, own name) — the same key in two branches means the same
    way of paying. A branch's own name wins over the default it started from,
    exactly as it does on screen."""
    if method is None:
        return 'deleted', 'monthlyAnalysis.deletedPaymentMethod', ''
    own_name = method.custom_name.strip()
    if own_name:
        folded = unicodedata.normalize('NFKC', own_name).casefold()
        i18n_key = _DEFAULT_KEY_BY_NAME.get(folded, '')
        return i18n_key or f'custom:{folded}', i18n_key, '' if i18n_key else own_name
    i18n_key = method.i18n_key or _DEFAULT_KEY_BY_CODE.get(method.code, '')
    return i18n_key or f'custom:{method.code}', i18n_key, '' if i18n_key else method.code


def _payment_methods(payment_breakdown):
    """(rows per branch's method, the same merged across branches, total fee).

    Method ids are per branch, so three branches' cash used to be three
    slices of the chart; merged, it is one. The estimated fee stays the sum
    of the per-branch fees, each rounded to whole yen, so both lists add up
    to the same total. `feeRate` is None when the branches' rates differ."""
    methods = {str(m.id): m for m in PaymentMethodDef.objects.filter(id__in=payment_breakdown.keys())}
    rows, merged = [], {}
    total_fee = Decimal('0')
    for mid, amount in payment_breakdown.items():
        method = methods.get(str(mid))
        fee_rate = _d(method.fee_rate) if (method and not method.protected) else Decimal('0')
        est_fee = (
            (amount * fee_rate / Decimal('100')).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            if amount > 0 and fee_rate > 0
            else Decimal('0')
        )
        total_fee += est_fee
        rows.append({
            'paymentMethodId': mid,
            'amount': str(amount),
            'feeRate': str(fee_rate),
            'estimatedFee': str(est_fee),
        })
        key, i18n_key, own_name = _payment_method_identity(method)
        group = merged.setdefault(key, {
            'key': key, 'i18nKey': i18n_key, 'customName': own_name,
            'amount': Decimal('0'), 'estimatedFee': Decimal('0'), 'rates': set(),
        })
        group['amount'] += amount
        group['estimatedFee'] += est_fee
        if amount:
            group['rates'].add(fee_rate)
    groups = [
        {
            'key': g['key'], 'i18nKey': g['i18nKey'], 'customName': g['customName'],
            'amount': str(g['amount']), 'estimatedFee': str(g['estimatedFee']),
            'feeRate': str(next(iter(g['rates']))) if len(g['rates']) == 1 else None,
        }
        for g in sorted(merged.values(), key=lambda g: g['amount'], reverse=True) if g['amount']
    ]
    return rows, groups, total_fee


# --- Reading, once per table --------------------------------------------------

def _load_reports(branch_ids, start, end):
    return list(
        DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=start, date__lte=end)
        .order_by('date', 'branch_id')
        .values_list(
            'branch_id', 'date', 'total_revenue', 'total_customers', 'payment_amounts', 'expenses', 'note', named=True,
        )
    )


def _load_days(branch_ids, start, end):
    """The previous period: only what a comparison needs."""
    return [
        highlights.Day(branch_id, date, int(revenue), customers or 0)
        for branch_id, date, revenue, customers in DailyReport.objects
        .filter(branch_id__in=branch_ids, date__gte=start, date__lte=end)
        .order_by('date').values_list('branch_id', 'date', 'total_revenue', 'total_customers')
    ]


def _purchases_between(branch_ids, start, end):
    return PurchaseRecord.objects.filter(branch_id__in=branch_ids, date__gte=start, date__lte=end).order_by('date', 'id')


_PURCHASE_ITEM_FIELDS = (
    'branch_id', 'supplier_id', 'date', 'amount', 'tax_rate',
    'item_name', 'item_name_normalized', 'unit_price', 'quantity', 'record_type',
)


def _purchase_items(rows):
    return [
        highlights.Purchase(
            r.branch_id, r.supplier_id, r.date, int(r.amount), r.item_name, r.item_name_normalized,
            int(r.unit_price), float(r.quantity), r.record_type == PurchaseRecord.RecordType.RETURN,
        )
        for r in rows
    ]


def _purchase_totals(rows):
    """For a whole year: supplier and date are enough, without the items."""
    return [highlights.Purchase(r.branch_id, r.supplier_id, r.date, int(r.amount)) for r in rows]


def _edit_counts(branch_ids, start, end):
    """{(branch, date): edits} — counted by the database; the snapshots
    themselves are never loaded."""
    return {
        (branch_id, date): count
        for branch_id, date, count in DailyReportHistory.objects
        .filter(branch_id__in=branch_ids, date__gte=start, date__lte=end)
        .order_by().values_list('branch_id', 'date').annotate(count=Count('id'))
    }


def _supplier_ranking(purchases):
    totals = defaultdict(Decimal)
    for p in purchases:
        totals[p.supplier_id] += _d(p.amount)
    names = dict(Supplier.objects.filter(id__in=totals.keys()).values_list('id', 'name'))
    ranking = sorted(
        ({'supplierId': sid, 'supplierName': names[sid], 'amount': str(amount)} for sid, amount in totals.items()),
        key=lambda row: Decimal(row['amount']), reverse=True,
    )
    return ranking, names


def _branch_targets(branches):
    """(monthly target, purchasing ratio alert) for the branches in view. The
    target only counts when every one of them has one — three branches'
    revenue against one branch's target would always look like a success."""
    targets = [b.monthly_revenue_target for b in branches]
    alerts = [float(b.purchasing_ratio_alert_pct) for b in branches if b.purchasing_ratio_alert_pct]
    return (
        int(sum(targets)) if targets and all(targets) else None,
        min(alerts) if alerts else None,
    )


def _weekday_averages(reports_by_date):
    buckets = defaultdict(list)
    for d, revenue in reports_by_date.items():
        buckets[d.weekday()].append(revenue)
    return {
        wd: (sum(values) / len(values) if values else None)
        for wd, values in buckets.items()
    }


def build_monthly_analysis(
    *, branch_ids, year, month, is_admin_all_branches, locale='zh',
    include_wages_total=True, include_tax=True,
):
    """branch_ids: list of Branch ids to include (a single id for a scoped
    view, or every branch's id for admin's all-branches view)."""
    month_start, month_end = month_bounds(year, month)
    prev_year, prev_month = previous_month(year, month)
    prev_start, prev_end = month_bounds(prev_year, prev_month)

    branches = list(Branch.objects.filter(id__in=branch_ids))
    reports = _load_reports(branch_ids, month_start, month_end)
    prev_days = _load_days(branch_ids, prev_start, prev_end)

    revenue = sum((_d(r.total_revenue) for r in reports), Decimal('0'))
    customers = sum((r.total_customers or 0) for r in reports)
    prev_revenue = _d(sum(d.revenue for d in prev_days))
    prev_customers = sum(d.customers for d in prev_days)

    avg_spend = round_avg(revenue, customers)
    prev_avg_spend = round_avg(prev_revenue, prev_customers)

    purchases = list(
        _purchases_between(branch_ids, month_start, month_end).values_list(*_PURCHASE_ITEM_FIELDS, named=True),
    )
    prev_purchases = _purchase_items(
        _purchases_between(branch_ids, prev_start, prev_end).values_list(*_PURCHASE_ITEM_FIELDS, named=True),
    )
    purchasing_total = sum((_d(p.amount) for p in purchases), Decimal('0'))
    prev_purchasing_total = _d(sum(p.amount for p in prev_purchases))

    expense_total = _expense_total(reports)

    fixed_expenses = list(MonthlyExpense.objects.filter(branch_id__in=branch_ids, month=month_start))
    prev_fixed_total = _d(
        MonthlyExpense.objects.filter(branch_id__in=branch_ids, month=prev_start).aggregate(s=Sum('amount'))['s'],
    )
    fixed_expense_total = sum((_d(fe.amount) for fe in fixed_expenses), Decimal('0'))
    wages_total = _wages_total(branch_ids, month_start, month_start)

    # Payroll is deliberately NOT part of `tentativeOperatingGap` — it stays
    # strictly revenue - purchasing - daily expenses. The new P&L fields below
    # layer fixed expenses, estimated cashless fees, and optional wages on top.
    tentative_operating_gap = revenue - purchasing_total - expense_total

    reports_by_date, customers_by_date = _totals_by_date(reports)
    days_with_reports = len(reports_by_date)
    daily_average_revenue = _whole_yen(revenue / days_with_reports) if days_with_reports else Decimal('0')

    highest_day = max(reports_by_date.items(), key=lambda kv: kv[1]) if reports_by_date else None
    lowest_day = min(reports_by_date.items(), key=lambda kv: kv[1]) if reports_by_date else None

    purchasing_by_date = defaultdict(Decimal)
    for p in purchases:
        purchasing_by_date[p.date] += _d(p.amount)

    supplier_ranking, supplier_names = _supplier_ranking(purchases)
    edit_counts = _edit_counts(branch_ids, month_start, month_end)
    edits_by_date = defaultdict(int)
    for (_, day), count in edit_counts.items():
        edits_by_date[day] += count
    monthly_target, ratio_alert_pct = _branch_targets(branches)
    today = timezone.localdate()
    period = highlights.Period(
        unit='month', end=month_end, partial=month_start <= today <= month_end,
        days=_as_days(reports), previous_days=prev_days,
        purchases=_purchase_items(purchases), previous_purchases=prev_purchases,
        branch_names=_branch_names(branches, locale), supplier_names=supplier_names,
        monthly_target=monthly_target, ratio_alert_pct=ratio_alert_pct, edit_counts=edits_by_date,
    )
    comparison = highlights.compare(period)
    gaps = highlights.days_against_usual(period.days, period.previous_days)
    outlook = highlights.month_outlook(period, comparison)

    # One point per day (all branches added together), not one per report.
    daily_trend = [
        {
            'date': d.isoformat(),
            'revenue': str(day_revenue),
            'customers': customers_by_date[d],
            'avgSpend': str(round_avg(day_revenue, customers_by_date[d])),
            'purchasing': str(purchasing_by_date.get(d, Decimal('0'))),
            # What this weekday usually brings; None without enough history.
            'usual': str(round(gaps[d].usual)) if d in gaps and gaps[d].complete else None,
        }
        for d, day_revenue in reports_by_date.items()
    ]

    payment_rows, payment_groups, estimated_payment_fees = _payment_methods(_payment_method_breakdown(reports))
    expense_by_category = _expense_by_category(reports, fixed_expenses)
    tax_breakdown = _tax_breakdown(reports, purchases, fixed_expenses)
    estimated_profit_excl_wages = (
        revenue - purchasing_total - expense_total - fixed_expense_total - estimated_payment_fees
    )
    estimated_profit_incl_wages = estimated_profit_excl_wages - wages_total

    weekday_avg = _weekday_averages(reports_by_date)
    weekday_rows = [
        {
            'weekday': wd,
            'nameZh': WEEKDAY_NAMES_ZH[wd],
            'nameJa': WEEKDAY_NAMES_JA[wd],
            'averageRevenue': str(_d(weekday_avg.get(wd)).quantize(Decimal('1'))) if weekday_avg.get(wd) is not None else None,
        }
        for wd in range(7)
    ]

    daily_detail = [
        {
            'date': r.date.isoformat(),
            'branchId': r.branch_id,
            'revenue': str(_d(r.total_revenue)),
            'customers': r.total_customers,
            'avgSpend': str(round_avg(_d(r.total_revenue), r.total_customers)),
            # That branch's edits of that day, not every branch's combined.
            'editCount': edit_counts.get((r.branch_id, r.date), 0),
        }
        for r in reports
    ]

    branch_comparison = None
    if is_admin_all_branches:
        branch_comparison = _branch_comparison(period)

    result = {
        'month': month_start.isoformat()[:7],
        'revenue': str(revenue), 'previousRevenue': str(prev_revenue), 'revenueDeltaPct': _pct_delta(revenue, prev_revenue),
        'customers': customers, 'previousCustomers': prev_customers, 'customersDeltaPct': _pct_delta(customers, prev_customers),
        'avgSpend': str(avg_spend), 'previousAvgSpend': str(prev_avg_spend), 'avgSpendDeltaPct': _pct_delta(avg_spend, prev_avg_spend),
        'purchasing': str(purchasing_total), 'previousPurchasing': str(prev_purchasing_total),
        'purchasingDeltaPct': _pct_delta(purchasing_total, prev_purchasing_total),
        'expenses': str(expense_total),
        'fixedExpenses': str(fixed_expense_total),
        'previousFixedExpenses': str(prev_fixed_total),
        'fixedExpensesDeltaPct': _pct_delta(fixed_expense_total, prev_fixed_total),
        'estimatedPaymentFees': str(estimated_payment_fees),
        'estimatedOperatingProfitExclWages': str(estimated_profit_excl_wages),
        'tentativeOperatingGap': str(tentative_operating_gap),
        'daysWithReports': days_with_reports,
        'dailyAverageRevenue': str(daily_average_revenue),
        'highestRevenueDay': {'date': highest_day[0].isoformat(), 'revenue': str(highest_day[1])} if highest_day else None,
        'lowestRevenueDay': {'date': lowest_day[0].isoformat(), 'revenue': str(lowest_day[1])} if lowest_day else None,
        'dailyTrend': daily_trend,
        'paymentMethodBreakdown': payment_rows,
        'paymentMethodGroups': payment_groups,
        'supplierRanking': supplier_ranking,
        'expenseByCategory': expense_by_category,
        'taxBreakdown': tax_breakdown if include_tax else [],
        'weekdayAverages': weekday_rows,
        'branchComparison': branch_comparison,
        'dailyDetail': daily_detail,
        'comparison': comparison.as_dict(),
        'outlook': outlook,
    }
    if include_wages_total:
        result['wagesTotal'] = str(wages_total)
        result['estimatedOperatingProfitInclWages'] = str(estimated_profit_incl_wages)
    result['insights'] = highlights.month_highlights(period, comparison, gaps, outlook)
    return result


def _as_days(reports):
    return [
        highlights.Day(r.branch_id, r.date, int(r.total_revenue), r.total_customers or 0, r.note or '')
        for r in reports
    ]


def _branch_names(branches, locale):
    return {b.id: b.name_ja if locale == 'ja' else b.name_zh for b in branches}


def _totals_by_date(reports):
    """Revenue and customers per calendar day, summed over every branch in
    the report list. Keyed by date alone, one report per branch per day used
    to overwrite the others — with all branches selected the weekday
    averages, best/worst day and trend showed one arbitrary branch, while
    "days with reports" counted each branch's day separately (90 for three
    branches in a month). Customers stay None for a day nobody entered them."""
    revenue_by_date = {}
    customers_by_date = {}
    for r in reports:
        revenue_by_date[r.date] = revenue_by_date.get(r.date, Decimal('0')) + _d(r.total_revenue)
        if r.total_customers is not None:
            customers_by_date[r.date] = (customers_by_date.get(r.date) or 0) + r.total_customers
        else:
            customers_by_date.setdefault(r.date, None)
    return revenue_by_date, customers_by_date


def _whole_yen(value):
    return value.quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def round_avg(revenue, customers):
    if not customers:
        return Decimal('0')
    return (revenue / customers).quantize(Decimal('1'))


def build_yearly_analysis(
    *, branch_ids, year, is_admin_all_branches, locale='zh',
    include_wages_total=True, include_tax=True,
):
    """Same shape and terminology guardrails as build_monthly_analysis, just
    aggregated over a calendar year instead of a calendar month. Field names
    are kept identical to the monthly result wherever the concept carries
    over unchanged (revenue/customers/purchasing/expenses/tentativeOperatingGap/
    highestRevenueDay/lowestRevenueDay all still mean "over the period, and
    the single best/worst day within it") so the frontend can share one
    rendering path for both. Weekday averages don't carry over — a whole
    year averages out any single weekday's ups and downs — and the
    daily-granularity fields (dailyTrend/dailyDetail) become monthly ones."""
    year_start = date_cls(year, 1, 1)
    year_end = date_cls(year, 12, 31)
    prev_start = date_cls(year - 1, 1, 1)
    prev_end = date_cls(year - 1, 12, 31)

    branches = list(Branch.objects.filter(id__in=branch_ids))
    reports = _load_reports(branch_ids, year_start, year_end)
    prev_days = _load_days(branch_ids, prev_start, prev_end)

    revenue = sum((_d(r.total_revenue) for r in reports), Decimal('0'))
    customers = sum((r.total_customers or 0) for r in reports)
    prev_revenue = _d(sum(d.revenue for d in prev_days))
    prev_customers = sum(d.customers for d in prev_days)

    avg_spend = round_avg(revenue, customers)
    prev_avg_spend = round_avg(prev_revenue, prev_customers)

    total_fields = ('branch_id', 'supplier_id', 'date', 'amount', 'tax_rate')
    purchases = list(
        _purchases_between(branch_ids, year_start, year_end).values_list(*total_fields, named=True),
    )
    prev_purchases = _purchase_totals(
        _purchases_between(branch_ids, prev_start, prev_end).values_list(*total_fields, named=True),
    )
    purchasing_total = sum((_d(p.amount) for p in purchases), Decimal('0'))
    prev_purchasing_total = _d(sum(p.amount for p in prev_purchases))

    expense_total = _expense_total(reports)
    fixed_expenses = list(
        MonthlyExpense.objects.filter(branch_id__in=branch_ids, month__gte=year_start, month__lte=year_end),
    )
    prev_fixed_total = _d(
        MonthlyExpense.objects.filter(branch_id__in=branch_ids, month__gte=prev_start, month__lte=prev_end)
        .aggregate(s=Sum('amount'))['s'],
    )
    fixed_expense_total = sum((_d(fe.amount) for fe in fixed_expenses), Decimal('0'))
    wages_total = _wages_total(branch_ids, year_start, date_cls(year, 12, 1))
    tentative_operating_gap = revenue - purchasing_total - expense_total

    reports_by_date, _ = _totals_by_date(reports)
    days_with_reports = len(reports_by_date)
    daily_average_revenue = _whole_yen(revenue / days_with_reports) if days_with_reports else Decimal('0')

    highest_day = max(reports_by_date.items(), key=lambda kv: kv[1]) if reports_by_date else None
    lowest_day = min(reports_by_date.items(), key=lambda kv: kv[1]) if reports_by_date else None

    revenue_by_month = defaultdict(Decimal)
    customers_by_month = defaultdict(int)
    purchasing_by_month = defaultdict(Decimal)
    for r in reports:
        revenue_by_month[r.date.month] += _d(r.total_revenue)
        customers_by_month[r.date.month] += r.total_customers or 0
    for p in purchases:
        purchasing_by_month[p.date.month] += _d(p.amount)

    edits_by_month = defaultdict(int)
    for (_, day), count in _edit_counts(branch_ids, year_start, year_end).items():
        edits_by_month[day.month] += count

    supplier_ranking, supplier_names = _supplier_ranking(purchases)
    period = highlights.Period(
        unit='year', end=year_end, partial=year == timezone.localdate().year,
        days=_as_days(reports), previous_days=prev_days,
        purchases=_purchase_totals(purchases), previous_purchases=prev_purchases,
        branch_names=_branch_names(branches, locale), supplier_names=supplier_names,
        ratio_alert_pct=_branch_targets(branches)[1],
    )
    comparison = highlights.compare(period)

    monthly_trend = [
        {
            'month': f'{year}-{m:02d}',
            'revenue': str(revenue_by_month[m]),
            'customers': customers_by_month[m],
            'avgSpend': str(round_avg(revenue_by_month[m], customers_by_month[m])),
            'purchasing': str(purchasing_by_month[m]),
        }
        for m in range(1, 13)
    ]

    payment_rows, payment_groups, estimated_payment_fees = _payment_methods(_payment_method_breakdown(reports))
    expense_by_category = _expense_by_category(reports, fixed_expenses)
    tax_breakdown = _tax_breakdown(reports, purchases, fixed_expenses)
    estimated_profit_excl_wages = (
        revenue - purchasing_total - expense_total - fixed_expense_total - estimated_payment_fees
    )
    estimated_profit_incl_wages = estimated_profit_excl_wages - wages_total

    monthly_detail = [
        {
            'month': f'{year}-{m:02d}',
            'revenue': str(revenue_by_month[m]),
            'customers': customers_by_month[m],
            'avgSpend': str(round_avg(revenue_by_month[m], customers_by_month[m])),
            'editCount': edits_by_month[m],
        }
        for m in range(1, 13)
    ]

    branch_comparison = None
    if is_admin_all_branches:
        branch_comparison = _branch_comparison(period)

    result = {
        'year': str(year),
        'revenue': str(revenue), 'previousRevenue': str(prev_revenue), 'revenueDeltaPct': _pct_delta(revenue, prev_revenue),
        'customers': customers, 'previousCustomers': prev_customers, 'customersDeltaPct': _pct_delta(customers, prev_customers),
        'avgSpend': str(avg_spend), 'previousAvgSpend': str(prev_avg_spend), 'avgSpendDeltaPct': _pct_delta(avg_spend, prev_avg_spend),
        'purchasing': str(purchasing_total), 'previousPurchasing': str(prev_purchasing_total),
        'purchasingDeltaPct': _pct_delta(purchasing_total, prev_purchasing_total),
        'expenses': str(expense_total),
        'fixedExpenses': str(fixed_expense_total),
        'previousFixedExpenses': str(prev_fixed_total),
        'fixedExpensesDeltaPct': _pct_delta(fixed_expense_total, prev_fixed_total),
        'estimatedPaymentFees': str(estimated_payment_fees),
        'estimatedOperatingProfitExclWages': str(estimated_profit_excl_wages),
        'tentativeOperatingGap': str(tentative_operating_gap),
        'daysWithReports': days_with_reports,
        'dailyAverageRevenue': str(daily_average_revenue),
        'highestRevenueDay': {'date': highest_day[0].isoformat(), 'revenue': str(highest_day[1])} if highest_day else None,
        'lowestRevenueDay': {'date': lowest_day[0].isoformat(), 'revenue': str(lowest_day[1])} if lowest_day else None,
        'monthlyTrend': monthly_trend,
        'paymentMethodBreakdown': payment_rows,
        'paymentMethodGroups': payment_groups,
        'supplierRanking': supplier_ranking,
        'expenseByCategory': expense_by_category,
        'taxBreakdown': tax_breakdown if include_tax else [],
        'branchComparison': branch_comparison,
        'monthlyDetail': monthly_detail,
        'comparison': comparison.as_dict(),
    }
    if include_wages_total:
        result['wagesTotal'] = str(wages_total)
        result['estimatedOperatingProfitInclWages'] = str(estimated_profit_incl_wages)
    result['insights'] = highlights.year_highlights(period, comparison)
    return result


def _branch_comparison(period):
    """Each branch against its own *whole* previous period."""
    current, previous = defaultdict(int), defaultdict(int)
    for totals, days in ((current, period.days), (previous, period.previous_days)):
        for d in days:
            totals[d.branch_id] += d.revenue
    return [
        {
            'branchId': branch_id,
            'branchName': name,
            'revenue': str(current[branch_id]), 'previousRevenue': str(previous[branch_id]),
            'deltaPct': _pct_delta(current[branch_id], previous[branch_id]),
        }
        for branch_id, name in period.branch_names.items()
    ]
