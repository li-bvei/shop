"""
Monthly business analysis — real aggregation plus a deterministic,
rule-based "automatic analysis" pass. No external AI is used anywhere in
this module; every finding is a fixed threshold check against real numbers,
and every finding states the rule, the threshold, and the actual value so
it's auditable rather than a black box.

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

Thresholds are centralized as module constants below so they can be
retuned without touching the aggregation logic itself.
"""
from collections import defaultdict
from datetime import date as date_cls
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Sum

from common.accounting import EXPENSE_CATEGORY_JA, EXPENSE_CATEGORY_ZH, TAX_RATE_0, TAX_RATE_8, TAX_RATE_10
from dailyreports.models import DailyReport, DailyReportHistory
from paymentmethods.models import PaymentMethodDef
from purchasing.models import PurchaseRecord

from .models import MonthlyExpense

# ---- Centralized, retunable thresholds -------------------------------------

MIN_SAMPLE_SIZE_FOR_TREND_ANALYSIS = 5
ANOMALY_DEVIATION_THRESHOLD_PCT = Decimal('40')  # flag a day this far from the monthly average
HISTORY_HEAVY_EDIT_THRESHOLD = 3  # "modified several times" starting at this count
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


def _payment_breakdown_rows_and_fees(payment_breakdown):
    """Builds paymentMethodBreakdown rows enriched with feeRate and estimatedFee,
    plus total estimated cashless commission in whole yen."""
    methods = {
        str(m.id): m
        for m in PaymentMethodDef.objects.filter(id__in=payment_breakdown.keys())
    }
    rows = []
    total_fee = Decimal('0')
    names = {}
    for mid, amount in payment_breakdown.items():
        method = methods.get(str(mid))
        fee_rate = _d(method.fee_rate) if (method and not method.protected) else Decimal('0')
        if method:
            names[str(mid)] = method.custom_name or method.code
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
    return rows, total_fee, names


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

    reports_qs = DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end)
    reports = list(reports_qs.order_by('date'))
    prev_reports = list(
        DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=prev_start, date__lte=prev_end)
    )

    revenue = sum((_d(r.total_revenue) for r in reports), Decimal('0'))
    customers = sum((r.total_customers or 0) for r in reports)
    prev_revenue = sum((_d(r.total_revenue) for r in prev_reports), Decimal('0'))
    prev_customers = sum((r.total_customers or 0) for r in prev_reports)

    avg_spend = round_avg(revenue, customers)
    prev_avg_spend = round_avg(prev_revenue, prev_customers)

    purchases_qs = PurchaseRecord.objects.filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end)
    prev_purchases_qs = PurchaseRecord.objects.filter(
        branch_id__in=branch_ids, date__gte=prev_start, date__lte=prev_end,
    )
    purchasing_total = sum((_d(p.amount) for p in purchases_qs), Decimal('0'))
    prev_purchasing_total = sum((_d(p.amount) for p in prev_purchases_qs), Decimal('0'))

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
    for p in purchases_qs:
        purchasing_by_date[p.date] += _d(p.amount)
    # One point per day (all branches added together), not one per report.
    daily_trend = [
        {
            'date': d.isoformat(),
            'revenue': str(day_revenue),
            'customers': customers_by_date[d],
            'avgSpend': str(round_avg(day_revenue, customers_by_date[d])),
            'purchasing': str(purchasing_by_date.get(d, Decimal('0'))),
        }
        for d, day_revenue in reports_by_date.items()
    ]

    payment_breakdown = _payment_method_breakdown(reports)
    payment_rows, estimated_payment_fees, payment_method_names = _payment_breakdown_rows_and_fees(payment_breakdown)
    purchases_list = list(purchases_qs.select_related('supplier'))

    supplier_totals = defaultdict(Decimal)
    supplier_names = {}
    for p in purchases_list:
        supplier_totals[p.supplier_id] += _d(p.amount)
        supplier_names[p.supplier_id] = p.supplier.name
    supplier_ranking = sorted(
        (
            {'supplierId': sid, 'supplierName': supplier_names[sid], 'amount': str(amount)}
            for sid, amount in supplier_totals.items()
        ),
        key=lambda row: Decimal(row['amount']), reverse=True,
    )

    expense_by_category = _expense_by_category(reports, fixed_expenses)
    tax_breakdown = _tax_breakdown(reports, purchases_list, fixed_expenses)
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

    history_counts = defaultdict(int)
    history_counts_by_branch_date = defaultdict(int)
    for h in DailyReportHistory.objects.filter(branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end):
        history_counts[h.date] += 1
        history_counts_by_branch_date[(h.branch_id, h.date)] += 1

    daily_detail = [
        {
            'date': r.date.isoformat(),
            'branchId': r.branch_id,
            'revenue': str(_d(r.total_revenue)),
            'customers': r.total_customers,
            'avgSpend': str(round_avg(_d(r.total_revenue), r.total_customers)),
            # That branch's edits of that day, not every branch's combined.
            'editCount': history_counts_by_branch_date.get((r.branch_id, r.date), 0),
        }
        for r in reports
    ]

    branch_comparison = None
    if is_admin_all_branches:
        branch_comparison = _branch_comparison(branch_ids, month_start, month_end, prev_start, prev_end, locale)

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
        'supplierRanking': supplier_ranking,
        'expenseByCategory': expense_by_category,
        'taxBreakdown': tax_breakdown if include_tax else [],
        'weekdayAverages': weekday_rows,
        'branchComparison': branch_comparison,
        'dailyDetail': daily_detail,
    }
    if include_wages_total:
        result['wagesTotal'] = str(wages_total)
        result['estimatedOperatingProfitInclWages'] = str(estimated_profit_incl_wages)
    result['insights'] = build_insights(
        result, reports_by_date, customers_by_date, branch_comparison, payment_breakdown, supplier_ranking,
        history_counts, revenue, purchasing_total, payment_method_names,
    )
    return result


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

    reports_qs = DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=year_start, date__lte=year_end)
    reports = list(reports_qs.order_by('date'))
    prev_reports = list(
        DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=prev_start, date__lte=prev_end),
    )

    revenue = sum((_d(r.total_revenue) for r in reports), Decimal('0'))
    customers = sum((r.total_customers or 0) for r in reports)
    prev_revenue = sum((_d(r.total_revenue) for r in prev_reports), Decimal('0'))
    prev_customers = sum((r.total_customers or 0) for r in prev_reports)

    avg_spend = round_avg(revenue, customers)
    prev_avg_spend = round_avg(prev_revenue, prev_customers)

    purchases_qs = PurchaseRecord.objects.filter(branch_id__in=branch_ids, date__gte=year_start, date__lte=year_end)
    prev_purchases_qs = PurchaseRecord.objects.filter(
        branch_id__in=branch_ids, date__gte=prev_start, date__lte=prev_end,
    )
    purchasing_total = sum((_d(p.amount) for p in purchases_qs), Decimal('0'))
    prev_purchasing_total = sum((_d(p.amount) for p in prev_purchases_qs), Decimal('0'))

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
    for p in purchases_qs:
        purchasing_by_month[p.date.month] += _d(p.amount)

    history_counts_by_month = defaultdict(int)
    for h in DailyReportHistory.objects.filter(branch_id__in=branch_ids, date__gte=year_start, date__lte=year_end):
        history_counts_by_month[h.date.month] += 1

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

    payment_breakdown = _payment_method_breakdown(reports)
    payment_rows, estimated_payment_fees, payment_method_names = _payment_breakdown_rows_and_fees(payment_breakdown)
    purchases_list = list(purchases_qs.select_related('supplier'))

    supplier_totals = defaultdict(Decimal)
    supplier_names = {}
    for p in purchases_list:
        supplier_totals[p.supplier_id] += _d(p.amount)
        supplier_names[p.supplier_id] = p.supplier.name
    supplier_ranking = sorted(
        (
            {'supplierId': sid, 'supplierName': supplier_names[sid], 'amount': str(amount)}
            for sid, amount in supplier_totals.items()
        ),
        key=lambda row: Decimal(row['amount']), reverse=True,
    )

    expense_by_category = _expense_by_category(reports, fixed_expenses)
    tax_breakdown = _tax_breakdown(reports, purchases_list, fixed_expenses)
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
            'editCount': history_counts_by_month[m],
        }
        for m in range(1, 13)
    ]

    branch_comparison = None
    if is_admin_all_branches:
        branch_comparison = _branch_comparison(branch_ids, year_start, year_end, prev_start, prev_end, locale)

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
        'supplierRanking': supplier_ranking,
        'expenseByCategory': expense_by_category,
        'taxBreakdown': tax_breakdown if include_tax else [],
        'branchComparison': branch_comparison,
        'monthlyDetail': monthly_detail,
    }
    if include_wages_total:
        result['wagesTotal'] = str(wages_total)
        result['estimatedOperatingProfitInclWages'] = str(estimated_profit_incl_wages)
    result['insights'] = build_yearly_insights(
        result, branch_comparison, payment_breakdown, supplier_ranking, revenue, purchasing_total,
        payment_method_names,
    )
    return result


def _branch_comparison(branch_ids, month_start, month_end, prev_start, prev_end, locale='zh'):
    from branches.models import Branch

    cur_by_branch = {
        row['branch_id']: _d(row['total'])
        for row in DailyReport.objects.filter(
            branch_id__in=branch_ids, date__gte=month_start, date__lte=month_end,
        ).values('branch_id').annotate(total=Sum('total_revenue'))
    }
    prev_by_branch = {
        row['branch_id']: _d(row['total'])
        for row in DailyReport.objects.filter(
            branch_id__in=branch_ids, date__gte=prev_start, date__lte=prev_end,
        ).values('branch_id').annotate(total=Sum('total_revenue'))
    }
    rows = []
    for branch in Branch.objects.filter(id__in=branch_ids):
        cur = cur_by_branch.get(branch.id, Decimal('0'))
        prev = prev_by_branch.get(branch.id, Decimal('0'))
        rows.append({
            'branchId': branch.id,
            'branchName': branch.name_ja if locale == 'ja' else branch.name_zh,
            'revenue': str(cur), 'previousRevenue': str(prev),
            'deltaPct': _pct_delta(cur, prev),
        })
    return rows


def build_insights(summary, reports_by_date, customers_by_date, branch_comparison,
                    payment_breakdown, supplier_ranking, history_counts, revenue, purchasing_total,
                    payment_method_names=None):
    """Deterministic, rule-based findings only — no external AI. Each
    finding carries the rule name, the threshold used, and the actual
    value, so every claim is independently checkable. `params` holds the
    pieces of the sentence so the frontend can word it in the viewer's
    current language (`monthlyAnalysis.insightRules*`); `message` is the
    Chinese wording, kept for older clients."""
    insights = []

    if summary['revenueDeltaPct'] is not None:
        insights.append({
            'rule': 'revenue_mom_change', 'severity': 'info',
            'message': f"本月营业额较上月{'增长' if summary['revenueDeltaPct'] >= 0 else '下降'}{abs(summary['revenueDeltaPct'])}%",
            'threshold': None, 'value': summary['revenueDeltaPct'],
            'params': {'variant': 'up' if summary['revenueDeltaPct'] >= 0 else 'down',
                       'pct': abs(summary['revenueDeltaPct'])},
        })
        if summary['customersDeltaPct'] is not None and summary['avgSpendDeltaPct'] is not None:
            closer_to_customers = abs(summary['customersDeltaPct'] - summary['revenueDeltaPct']) <= \
                abs(summary['avgSpendDeltaPct'] - summary['revenueDeltaPct'])
            insights.append({
                'rule': 'revenue_change_driver', 'severity': 'info',
                'message': f"营业额变化更接近{'客数' if closer_to_customers else '客单价'}的变化幅度",
                'threshold': None, 'value': None,
                'params': {'variant': 'customers' if closer_to_customers else 'avgSpend'},
            })

    if len(reports_by_date) < MIN_SAMPLE_SIZE_FOR_TREND_ANALYSIS:
        insights.append({
            'rule': 'insufficient_sample', 'severity': 'info',
            'message': f'本月有日报天数不足{MIN_SAMPLE_SIZE_FOR_TREND_ANALYSIS}天，数据不足，暂不判断趋势类异常',
            'threshold': MIN_SAMPLE_SIZE_FOR_TREND_ANALYSIS, 'value': len(reports_by_date),
            'params': {'days': MIN_SAMPLE_SIZE_FOR_TREND_ANALYSIS},
        })
    else:
        values = list(reports_by_date.values())
        mean = sum(values, Decimal('0')) / len(values)
        if mean > 0:
            for d, v in reports_by_date.items():
                deviation_pct = abs(v - mean) / mean * 100
                if deviation_pct >= ANOMALY_DEVIATION_THRESHOLD_PCT:
                    insights.append({
                        'rule': 'revenue_deviation_from_monthly_average', 'severity': 'notice',
                        'message': f"{d.isoformat()} 营业额与本月日均相比差异较大，建议确认",
                        'threshold': float(ANOMALY_DEVIATION_THRESHOLD_PCT), 'value': round(float(deviation_pct), 1),
                        'params': {'date': d.isoformat()},
                    })

    if summary['highestRevenueDay']:
        insights.append({
            'rule': 'highest_revenue_day', 'severity': 'info',
            'message': f"本月营业额最高日为 {summary['highestRevenueDay']['date']}（¥{summary['highestRevenueDay']['revenue']}）",
            'threshold': None, 'value': None,
            'params': {'date': summary['highestRevenueDay']['date'], 'amount': summary['highestRevenueDay']['revenue']},
        })
    if summary['lowestRevenueDay']:
        insights.append({
            'rule': 'lowest_revenue_day', 'severity': 'info',
            'message': f"本月营业额最低日为 {summary['lowestRevenueDay']['date']}（¥{summary['lowestRevenueDay']['revenue']}）",
            'threshold': None, 'value': None,
            'params': {'date': summary['lowestRevenueDay']['date'], 'amount': summary['lowestRevenueDay']['revenue']},
        })

    weekday_rows = [r for r in summary['weekdayAverages'] if r['averageRevenue'] is not None]
    if weekday_rows:
        best = max(weekday_rows, key=lambda r: Decimal(r['averageRevenue']))
        worst = min(weekday_rows, key=lambda r: Decimal(r['averageRevenue']))
        insights.append({
            'rule': 'best_worst_weekday', 'severity': 'info',
            'message': f"平均营业额最高的星期为{best['nameZh']}，最低为{worst['nameZh']}",
            'threshold': None, 'value': None,
            'params': {'bestWeekday': best['weekday'], 'worstWeekday': worst['weekday']},
        })

    if revenue > 0:
        purchasing_ratio = round(float(purchasing_total / revenue * 100), 1)
        insights.append({
            'rule': 'purchasing_to_revenue_ratio', 'severity': 'info',
            'message': f'本月进货额占营业额约{purchasing_ratio}%',
            'threshold': None, 'value': purchasing_ratio,
            'params': {'pct': purchasing_ratio},
        })

    if branch_comparison:
        with_revenue = [r for r in branch_comparison if Decimal(r['revenue']) > 0]
        if with_revenue:
            top = max(with_revenue, key=lambda r: Decimal(r['revenue']))
            insights.append({
                'rule': 'top_branch_by_revenue', 'severity': 'info',
                'message': f"本月营业额最高的分店为 {top['branchName']}",
                'threshold': None, 'value': None,
                'params': {'branchId': top['branchId'], 'branchName': top['branchName']},
            })
        with_delta = [r for r in branch_comparison if r['deltaPct'] is not None]
        if with_delta:
            biggest_change = max(with_delta, key=lambda r: abs(r['deltaPct']))
            insights.append({
                'rule': 'branch_with_largest_change', 'severity': 'info',
                'message': f"环比变化最大的分店为 {biggest_change['branchName']}（{biggest_change['deltaPct']}%）",
                'threshold': None, 'value': biggest_change['deltaPct'],
                'params': {'branchId': biggest_change['branchId'], 'branchName': biggest_change['branchName'],
                           'pct': biggest_change['deltaPct']},
            })

    if payment_breakdown:
        top_method = max(payment_breakdown.items(), key=lambda kv: kv[1])
        method_name = (payment_method_names or {}).get(top_method[0], str(top_method[0]))
        insights.append({
            'rule': 'top_payment_method', 'severity': 'info',
            'message': f"占比最高的支付方式为 {method_name}",
            'threshold': None, 'value': None,
            'params': {'paymentMethodId': str(top_method[0]), 'paymentMethodName': method_name},
        })

    if supplier_ranking:
        insights.append({
            'rule': 'top_supplier_by_purchasing', 'severity': 'info',
            'message': f"本月进货额最高的供应商为 {supplier_ranking[0]['supplierName']}",
            'threshold': None, 'value': None,
            'params': {'supplierName': supplier_ranking[0]['supplierName']},
        })

    heavy_edits = [(d, c) for d, c in history_counts.items() if c >= HISTORY_HEAVY_EDIT_THRESHOLD]
    for d, c in sorted(heavy_edits):
        insights.append({
            'rule': 'daily_report_heavily_edited', 'severity': 'notice',
            'message': f"{d.isoformat()} 的日报当日修改了 {c} 次，建议确认",
            'threshold': HISTORY_HEAVY_EDIT_THRESHOLD, 'value': c,
            'params': {'date': d.isoformat(), 'count': c},
        })

    return insights


def build_yearly_insights(summary, branch_comparison, payment_breakdown, supplier_ranking,
                           revenue, purchasing_total, payment_method_names=None):
    """A smaller rule set than build_insights — day-level anomaly detection
    and "heavily edited day" don't carry meaning at yearly granularity, so
    those are dropped rather than forced onto a mismatched period."""
    insights = []

    if summary['revenueDeltaPct'] is not None:
        insights.append({
            'rule': 'revenue_yoy_change', 'severity': 'info',
            'message': f"本年营业额较去年同期{'增长' if summary['revenueDeltaPct'] >= 0 else '下降'}{abs(summary['revenueDeltaPct'])}%",
            'threshold': None, 'value': summary['revenueDeltaPct'],
            'params': {'variant': 'up' if summary['revenueDeltaPct'] >= 0 else 'down',
                       'pct': abs(summary['revenueDeltaPct'])},
        })

    months_with_revenue = [m for m in summary['monthlyTrend'] if Decimal(m['revenue']) > 0]
    if months_with_revenue:
        best = max(months_with_revenue, key=lambda m: Decimal(m['revenue']))
        worst = min(months_with_revenue, key=lambda m: Decimal(m['revenue']))
        insights.append({
            'rule': 'best_worst_month', 'severity': 'info',
            'message': f"本年营业额最高月为 {best['month']}（¥{best['revenue']}），最低月为 {worst['month']}（¥{worst['revenue']}）",
            'threshold': None, 'value': None,
            'params': {'best': best['month'], 'bestAmount': best['revenue'],
                       'worst': worst['month'], 'worstAmount': worst['revenue']},
        })

    if revenue > 0:
        purchasing_ratio = round(float(purchasing_total / revenue * 100), 1)
        insights.append({
            'rule': 'purchasing_to_revenue_ratio', 'severity': 'info',
            'message': f'本年进货额占营业额约{purchasing_ratio}%',
            'threshold': None, 'value': purchasing_ratio,
            'params': {'pct': purchasing_ratio},
        })

    if branch_comparison:
        with_revenue = [r for r in branch_comparison if Decimal(r['revenue']) > 0]
        if with_revenue:
            top = max(with_revenue, key=lambda r: Decimal(r['revenue']))
            insights.append({
                'rule': 'top_branch_by_revenue', 'severity': 'info',
                'message': f"本年营业额最高的分店为 {top['branchName']}",
                'threshold': None, 'value': None,
                'params': {'branchId': top['branchId'], 'branchName': top['branchName']},
            })
        with_delta = [r for r in branch_comparison if r['deltaPct'] is not None]
        if with_delta:
            biggest_change = max(with_delta, key=lambda r: abs(r['deltaPct']))
            insights.append({
                'rule': 'branch_with_largest_change', 'severity': 'info',
                'message': f"同比变化最大的分店为 {biggest_change['branchName']}（{biggest_change['deltaPct']}%）",
                'threshold': None, 'value': biggest_change['deltaPct'],
                'params': {'branchId': biggest_change['branchId'], 'branchName': biggest_change['branchName'],
                           'pct': biggest_change['deltaPct']},
            })

    if payment_breakdown:
        top_method = max(payment_breakdown.items(), key=lambda kv: kv[1])
        method_name = (payment_method_names or {}).get(top_method[0], str(top_method[0]))
        insights.append({
            'rule': 'top_payment_method', 'severity': 'info',
            'message': f"占比最高的支付方式为 {method_name}",
            'threshold': None, 'value': None,
            'params': {'paymentMethodId': str(top_method[0]), 'paymentMethodName': method_name},
        })

    if supplier_ranking:
        insights.append({
            'rule': 'top_supplier_by_purchasing', 'severity': 'info',
            'message': f"本年进货额最高的供应商为 {supplier_ranking[0]['supplierName']}",
            'threshold': None, 'value': None,
            'params': {'supplierName': supplier_ranking[0]['supplierName']},
        })

    return insights
