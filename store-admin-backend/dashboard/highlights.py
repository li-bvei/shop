"""
"本月重点" — how this system reads a month (or a year), written as code.

No AI model and no outside service: plain arithmetic over rows that
`analysis.py` has already loaded for the page, so it adds no query of its own
and nothing leaves the server. The order of thought is always the same:

  1. compare fairly      a period still running is compared with the *same
                         days* of the previous one, and only branches (for a
                         year: months) with reports on both sides (`compare`)
  2. find the cause      split the change in yen into customers × average
                         spend, branches, and calendar / missing reports
  3. find odd days       each day against the *same weekday* of the same
                         branch, never against the overall daily average (a
                         Saturday is not odd for being a Saturday); days in a
                         row become one finding
  4. look at the cost    suppliers and unit prices rising while revenue isn't
  5. look ahead          month-end forecast from the same-weekday average
  6. rank                by yen, so the page can show the few that matter
                         (`level='key'`) and fold the rest (`level='more'`)

Every finding carries the numbers behind it in `params` — the frontend words
it from those in the viewer's language (`monthlyAnalysis.insightTitles` /
`insightDetails`); `message` is a short Chinese fallback. A rule with too
little data stays silent rather than guessing, and the terminology guardrails
at the top of `analysis.py` apply here too: neutral wording, no "利润".

Amounts here are estimates for reading, never stored, so plain int/float
arithmetic is enough; the exact totals stay Decimal in `analysis.py`.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date as date_cls
from datetime import timedelta
from statistics import mean, median
from typing import NamedTuple, Optional

# ---- Centralized, retunable thresholds -------------------------------------

MIN_REPORT_DAYS = 5          # fewer report days than this: say so, judge nothing
MIN_FORECAST_DAYS = 7        # report days needed before forecasting the month end
MIN_WEEKDAY_SAMPLES = 3      # same-weekday days needed before calling a day odd
COMPARABLE_SHARE = 0.5       # one side needs at least half the other's reports
FLAT_PCT = 3                 # a change smaller than this is "about the same"
MAIN_CAUSE_SHARE = 0.7       # one side explains this much of a change: name it alone
CALENDAR_MIN_PCT = 2         # calendar effect worth mentioning, % of previous revenue
RUN_PCT, RUN_NOISE = 15, 1.5   # days in a row: at least 15 %, or 1.5 × the usual wobble
DAY_PCT, DAY_NOISE = 30, 3     # a single day: at least 30 %, or 3 × the usual wobble
RUN_MIN_DAYS = 3
RUN_MAX_GAP_DAYS = 3         # a closed day between two days doesn't break a run
SUPPLIER_PCT = 10            # supplier growth, and how far it must outrun revenue
SUPPLIER_MIN_REVENUE_PCT = 0.2
RATIO_POINTS = 2             # purchasing ratio moved by this many points
PRICE_PCT = 10               # unit price rise against last month's steady price
PRICE_STEADY_SPREAD = 1.05   # last month's highest / lowest price to count as steady
MIN_MONTHS = 5               # full months needed before calling one of them odd
MONTH_PCT = 15               # a month's daily average against the other months
TREND_PCT = 5                # last three full months against the three before
HEAVY_EDIT_COUNT = 3         # "modified several times" starting at this count
KEY_LIMIT = 5                # findings shown up front …
KEY_PER_RULE = 2             # … at most this many of the same kind …
KEY_MIN_REVENUE_PCT = 0.3    # … each worth at least this share of revenue


class Day(NamedTuple):
    """One branch's daily report, reduced to what the analysis reads."""
    branch_id: str
    date: date_cls
    revenue: int
    customers: int
    note: str = ''


class Purchase(NamedTuple):
    branch_id: str
    supplier_id: int
    date: date_cls
    amount: int
    item: str = ''
    item_key: str = ''
    unit_price: int = 0
    quantity: float = 0
    is_return: bool = False


@dataclass
class Period:
    """Everything one analysis reads. `previous_*` hold the whole previous
    period; `compare` cuts them down to the days that can fairly be compared."""
    unit: str                      # 'month' | 'year'
    end: date_cls
    partial: bool                  # still running today
    days: list
    previous_days: list
    purchases: list
    previous_purchases: list
    branch_names: dict
    supplier_names: dict
    monthly_target: Optional[int] = None
    ratio_alert_pct: Optional[float] = None
    edit_counts: dict = field(default_factory=dict)


def _pct(current, previous):
    return round((current - previous) / previous * 100, 1) if previous else None


def _finding(rule, message, *, params, tone='info', impact=None, link=None, value=None,
             threshold=None, variant=None, level=None):
    return {
        'rule': rule,
        'severity': 'notice' if tone in ('bad', 'warn') else 'info',
        'tone': tone,
        'level': level,
        'message': message,
        'threshold': threshold,
        'value': value,
        'impact': None if impact is None else str(round(impact)),
        'link': link,
        'params': {**({'variant': variant} if variant else {}), **params},
    }


# ---- 1. Compare fairly -------------------------------------------------------

@dataclass
class Comparison:
    """Both sides cut down to what can be compared; every total below is of
    the cut lists, so it can be smaller than the period's own total."""
    partial: bool
    through: Optional[date_cls]
    days: list
    previous_days: list
    purchases: list
    previous_purchases: list
    left_out_branches: list        # month: no (or hardly any) previous reports
    months: Optional[list]         # year: the months compared, None for all of them

    def __post_init__(self):
        self.revenue = sum(d.revenue for d in self.days)
        self.previous_revenue = sum(d.revenue for d in self.previous_days)
        self.customers = sum(d.customers for d in self.days)
        self.previous_customers = sum(d.customers for d in self.previous_days)
        self.purchasing = sum(p.amount for p in self.purchases)
        self.previous_purchasing = sum(p.amount for p in self.previous_purchases)

    @property
    def revenue_pct(self):
        return _pct(self.revenue, self.previous_revenue)

    @property
    def ratio(self):
        return self.purchasing / self.revenue * 100 if self.revenue > 0 else None

    @property
    def previous_ratio(self):
        return self.previous_purchasing / self.previous_revenue * 100 if self.previous_revenue > 0 else None

    def as_dict(self):
        spend = self.revenue / self.customers if self.customers else 0
        previous_spend = self.previous_revenue / self.previous_customers if self.previous_customers else 0
        return {
            'partial': self.partial,
            'through': self.through.isoformat() if self.through else None,
            'leftOutBranchIds': self.left_out_branches,
            'months': self.months,
            'previousRevenue': str(self.previous_revenue),
            'revenueDeltaPct': self.revenue_pct,
            'previousCustomers': self.previous_customers,
            'customersDeltaPct': _pct(self.customers, self.previous_customers),
            'previousAvgSpend': str(round(previous_spend)),
            'avgSpendDeltaPct': _pct(spend, previous_spend),
            'previousPurchasing': str(self.previous_purchasing),
            'purchasingDeltaPct': _pct(self.purchasing, self.previous_purchasing),
            'previousPurchasingRatioPct': None if self.previous_ratio is None else round(self.previous_ratio, 1),
        }


def compare(period):
    """The two periods, cut to what can fairly be put side by side.

    A running period stops at the day each branch has reached — a branch that
    hasn't entered yesterday yet is compared one day shorter instead of
    looking worse. Purchases are often entered on another day than the
    report, so they get their own cut.

    Then only pairs with reports on both sides stay: branch by branch for a
    month (a new shop is not "growth"), branch and month for a year (a shop
    that started using the system last November is compared on November and
    December, not on twelve months against two)."""
    monthly = period.unit == 'month'

    def place(when):
        return when.day if monthly else (when.month, when.day)

    def pair(row):
        return row.branch_id if monthly else (row.branch_id, row.date.month)

    previous_days, previous_purchases = period.previous_days, period.previous_purchases
    through = max((d.date for d in period.days), default=None)
    partial = period.partial and through is not None and through < period.end
    if partial:
        reached, bought = {}, {}
        for d in period.days:
            reached[d.branch_id] = max(reached.get(d.branch_id, d.date), d.date)
        for p in period.purchases:
            bought[p.branch_id] = max(bought.get(p.branch_id, p.date), p.date)
        for branch_id, last in reached.items():
            bought[branch_id] = max(bought.get(branch_id, last), last)
        previous_days = [
            d for d in previous_days if d.branch_id in reached and place(d.date) <= place(reached[d.branch_id])
        ]
        previous_purchases = [
            p for p in previous_purchases if p.branch_id in bought and place(p.date) <= place(bought[p.branch_id])
        ]

    now, before = Counter(map(pair, period.days)), Counter(map(pair, previous_days))
    both = {key for key in now if min(now[key], before[key]) >= COMPARABLE_SHARE * max(now[key], before[key])}
    months = None if monthly else sorted({key[1] for key in both})
    return Comparison(
        partial=partial, through=through,
        days=[d for d in period.days if pair(d) in both],
        previous_days=[d for d in previous_days if pair(d) in both],
        purchases=[p for p in period.purchases if pair(p) in both],
        previous_purchases=[p for p in previous_purchases if pair(p) in both],
        left_out_branches=sorted(now.keys() - both) if monthly else [],
        months=None if monthly or both == now.keys() else months,
    )


# ---- 2. Find the cause -------------------------------------------------------

def _customer_spend_split(days, previous_days):
    """The change in yen, split exactly into "more/fewer customers" and
    "each spent more/less". None when too many reports have no customer count."""
    now = [d for d in days if d.customers > 0]
    before = [d for d in previous_days if d.customers > 0]
    for counted, everything in ((now, days), (before, previous_days)):
        total = sum(d.revenue for d in everything)
        if total <= 0 or sum(d.revenue for d in counted) < total * 0.95:
            return None
    revenue, customers = sum(d.revenue for d in now), sum(d.customers for d in now)
    previous_revenue, previous_customers = sum(d.revenue for d in before), sum(d.customers for d in before)
    spend, previous_spend = revenue / customers, previous_revenue / previous_customers
    return {
        'customersBefore': previous_customers, 'customersAfter': customers,
        'customersEffect': str(round((customers - previous_customers) * previous_spend)),
        'spendBefore': str(round(previous_spend)), 'spendAfter': str(round(spend)),
        'spendEffect': str(round((spend - previous_spend) * customers)),
    }


def _revenue_change(comparison):
    pct = comparison.revenue_pct
    if pct is None:
        return _finding('no_previous', '没有可以对比的上期数据', params={})
    change = comparison.revenue - comparison.previous_revenue
    split = _customer_spend_split(comparison.days, comparison.previous_days)
    params = {'pct': abs(pct), 'amount': str(abs(change)), **(split or {})}
    if abs(pct) < FLAT_PCT:
        return _finding('revenue_change', f'营业额和上期基本持平（{pct:+}%）', params=params,
                        variant='flat', value=pct, impact=change)
    variant = 'up' if change > 0 else 'down'
    if split:
        by_customers = int(split['customersEffect']) / change
        if by_customers >= MAIN_CAUSE_SHARE:
            variant += '_customers'
        elif by_customers <= 1 - MAIN_CAUSE_SHARE:
            variant += '_spend'
        else:
            variant += '_both'
    return _finding(
        'revenue_change', f"营业额比上期{'多' if change > 0 else '少'}{abs(pct)}%（¥{abs(change):,}）",
        params=params, variant=variant, value=pct, impact=change, tone='good' if change > 0 else 'bad',
    )


def _branch_change(period, comparison):
    if len(period.branch_names) < 2:
        return None
    now, before = defaultdict(int), defaultdict(int)
    for d in comparison.days:
        now[d.branch_id] += d.revenue
    for d in comparison.previous_days:
        before[d.branch_id] += d.revenue
    rows = [
        {'branchId': b, 'branchName': name, 'pct': _pct(now[b], before[b]), 'change': now[b] - before[b]}
        for b, name in period.branch_names.items() if before[b] > 0 and now[b] > 0
    ]
    if len(rows) < 2:
        return None
    rows.sort(key=lambda r: abs(r['change']), reverse=True)
    top = rows[0]
    listed = [{'branchId': r['branchId'], 'branchName': r['branchName'], 'pct': r['pct']} for r in rows]
    params = {'count': len(rows), 'branches': listed}
    names = '、'.join(f"{r['branchName']} {r['pct']:+}%" for r in rows)
    for sign, way, tone in ((-1, 'down', 'bad'), (1, 'up', 'good')):
        if all(r['pct'] * sign >= FLAT_PCT for r in rows):
            return _finding(
                'branch_change', f"{len(rows)}家店都在{'下降' if sign < 0 else '增长'}：{names}",
                params=params, variant=f'all_{way}', tone=tone, impact=top['change'],
            )
        same_way = sum(r['change'] for r in rows if r['change'] * sign > 0)
        if top['change'] * sign > 0 and abs(top['pct']) >= FLAT_PCT and top['change'] / same_way >= MAIN_CAUSE_SHARE:
            share = round(top['change'] / same_way * 100)
            return _finding(
                'branch_change', f"{'减少' if sign < 0 else '增加'}主要来自{top['branchName']}（{top['pct']:+}%）",
                params={**params, 'branchId': top['branchId'], 'branchName': top['branchName'],
                        'share': share, 'amount': str(abs(top['change']))},
                variant=f'one_{way}', tone=tone, impact=top['change'],
            )
    if abs(top['pct']) < FLAT_PCT:
        return None
    return _finding('branch_change', f'各店涨跌不同：{names}', params=params, variant='mixed', impact=top['change'])


def _calendar_effect(period, comparison):
    """How much of the change is only "different days": a missing report, or
    a month with one Sunday fewer. Priced at that branch's weekday average."""
    if not comparison.previous_revenue:
        return None
    now, before = defaultdict(list), defaultdict(list)
    for bucket, days in ((now, comparison.days), (before, comparison.previous_days)):
        for d in days:
            if d.revenue > 0:
                bucket[(d.branch_id, d.date.weekday())].append(d.revenue)
    effect = 0
    by_weekday = defaultdict(int)
    for key in now.keys() | before.keys():
        extra = len(now[key]) - len(before[key])
        effect += extra * mean(now[key] + before[key])
        by_weekday[key[1]] += extra
    if abs(effect) < comparison.previous_revenue * CALENDAR_MIN_PCT / 100:
        return None
    count, previous_count = sum(map(len, now.values())), sum(map(len, before.values()))
    params = {'amount': str(round(abs(effect)))}
    longer = 0
    if period.unit == 'month' and not comparison.partial:
        longer = period.end.day - (period.end.replace(day=1) - timedelta(days=1)).day
    if longer and count - previous_count == longer * len({d.branch_id for d in comparison.days}):
        return _finding(
            'calendar_effect', f"本月比上月{'多' if longer > 0 else '少'}{abs(longer)}天，约影响¥{abs(effect):,.0f}",
            params={**params, 'days': abs(longer)}, variant='longer' if longer > 0 else 'shorter', impact=effect,
        )
    if count != previous_count:
        return _finding(
            'calendar_effect', f'日报份数和上期不同（{previous_count}→{count}），约影响¥{abs(effect):,.0f}',
            params={**params, 'count': count, 'previousCount': previous_count},
            variant='fewer' if count < previous_count else 'more', impact=effect,
        )
    gained, lost = max(by_weekday, key=by_weekday.get), min(by_weekday, key=by_weekday.get)
    return _finding(
        'calendar_effect', f'星期的排列和上期不同，约影响¥{abs(effect):,.0f}',
        params={**params, 'gainedWeekday': gained, 'lostWeekday': lost},
        variant='mix_down' if effect < 0 else 'mix_up', impact=effect,
    )


# ---- 3. Find odd days --------------------------------------------------------

class DayGap(NamedTuple):
    date: date_cls
    revenue: int
    usual: float
    complete: bool       # every branch that reported has a usual value
    worst_branch: str    # the branch furthest from its usual that day

    @property
    def gap(self):
        return self.revenue - self.usual

    @property
    def pct(self):
        return self.gap / self.usual * 100


def days_against_usual(days, previous_days):
    """Every day next to the median of the same weekday, branch by branch and
    leaving the day itself out. Adding only the branches that reported that
    day keeps a missing report from looking like a bad day. Days with no
    revenue are closed days and are left out on both sides."""
    by_weekday = defaultdict(list)
    for d in (*days, *previous_days):
        if d.revenue > 0:
            by_weekday[(d.branch_id, d.date.weekday())].append((d.date, d.revenue))
    by_date = defaultdict(list)
    for d in (*days, *previous_days):
        if d.revenue <= 0:
            continue
        others = [revenue for when, revenue in by_weekday[(d.branch_id, d.date.weekday())] if when != d.date]
        by_date[d.date].append((d, median(others) if len(others) >= MIN_WEEKDAY_SAMPLES else None))
    gaps = {}
    for when, rows in by_date.items():
        known = [(d, usual) for d, usual in rows if usual is not None]
        if known:
            gaps[when] = DayGap(
                date=when, revenue=sum(d.revenue for d, _ in known), usual=sum(usual for _, usual in known),
                complete=len(known) == len(rows),
                worst_branch=max(known, key=lambda row: abs(row[0].revenue - row[1]))[0].branch_id,
            )
    return gaps


def _odd_days(period, gaps):
    """Days in a row on one side of their usual → one finding; a single day
    has to stand out much further. Both limits grow with how much this shop
    normally wobbles, so a small shop isn't flagged every week."""
    current = sorted((g for g in gaps.values() if g.date in {d.date for d in period.days}), key=lambda g: g.date)
    if not current:
        return []
    wobble = median(abs(g.pct) for g in gaps.values())
    run_limit, day_limit = max(RUN_PCT, RUN_NOISE * wobble), max(DAY_PCT, DAY_NOISE * wobble)

    groups = []
    for g in current:
        if abs(g.pct) < run_limit:
            continue
        last = groups[-1][-1] if groups else None
        in_a_row = (
            last is not None and (last.pct > 0) == (g.pct > 0)
            and (g.date - last.date).days <= RUN_MAX_GAP_DAYS
            and not any(last.date < other.date < g.date for other in current)
        )
        if in_a_row:
            groups[-1].append(g)
        else:
            groups.append([g])

    notes = defaultdict(list)
    for d in period.days:
        if d.note.strip():
            notes[d.date].append(d.note.strip())

    findings = []
    for group in groups:
        # A run covering most of the month isn't an exception; the change of
        # the whole month already says it.
        if RUN_MIN_DAYS <= len(group) <= len(current) * 0.6:
            findings.append(_odd_run(group, notes))
        elif len(group) < RUN_MIN_DAYS:
            findings.extend(_odd_day(g, notes) for g in group if abs(g.pct) >= day_limit)
    return findings


def _note_param(dates, notes):
    text = next((note for when in dates for note in notes.get(when, ())), '')
    return {'note': text if len(text) <= 60 else f'{text[:59]}…'} if text else {}


def _odd_run(group, notes):
    furthest = max(group, key=lambda g: abs(g.gap))
    low = furthest.gap < 0
    sizes = sorted(round(abs(g.pct)) for g in group)
    total = sum(g.gap for g in group)
    first, last = group[0].date, group[-1].date
    return _finding(
        'odd_run', f"{first:%m/%d}〜{last:%m/%d} 连续{len(group)}天比平时同一星期{'低' if low else '高'}",
        params={'from': first.isoformat(), 'to': last.isoformat(), 'days': len(group),
                'minPct': sizes[0], 'maxPct': sizes[-1], 'amount': str(round(abs(total))),
                **_note_param([g.date for g in sorted(group, key=lambda g: -abs(g.gap))], notes)},
        variant='low' if low else 'high', tone='bad' if low else 'good', impact=total,
        link={'type': 'daily-report', 'date': furthest.date.isoformat(), 'branchId': furthest.worst_branch},
    )


def _odd_day(g, notes):
    low = g.gap < 0
    return _finding(
        'odd_day', f"{g.date:%m/%d} 比平时同一星期{'低' if low else '高'}{abs(g.pct):.0f}%，建议看一下",
        params={'date': g.date.isoformat(), 'pct': round(abs(g.pct)), 'revenueAmount': str(g.revenue),
                'usualAmount': str(round(g.usual)), 'amount': str(round(abs(g.gap))),
                **_note_param([g.date], notes)},
        variant='low' if low else 'high', tone='warn' if low else 'good', impact=g.gap,
        link={'type': 'daily-report', 'date': g.date.isoformat(), 'branchId': g.worst_branch},
    )


# ---- 4. Look at the cost -----------------------------------------------------

def _supplier_costs(period, comparison):
    revenue_pct = comparison.revenue_pct
    if revenue_pct is None:
        return []
    now, before = defaultdict(int), defaultdict(int)
    for p in comparison.purchases:
        now[p.supplier_id] += p.amount
    for p in comparison.previous_purchases:
        before[p.supplier_id] += p.amount
    findings = []
    for supplier_id, amount in now.items():
        previous = before[supplier_id]
        pct = _pct(amount, previous) if previous > 0 else None
        if (
            pct is None or pct < SUPPLIER_PCT or pct - revenue_pct < SUPPLIER_PCT
            or amount - previous < comparison.revenue * SUPPLIER_MIN_REVENUE_PCT / 100
        ):
            continue
        name = period.supplier_names.get(supplier_id, '')
        findings.append(_finding(
            'supplier_cost_up', f'{name} 的进货比上期多{pct}%（+¥{amount - previous:,}），建议确认',
            params={'supplierName': name, 'pct': pct, 'revenuePct': abs(revenue_pct),
                    'beforeAmount': str(previous), 'afterAmount': str(amount), 'amount': str(amount - previous)},
            variant='revenue_down' if revenue_pct <= -FLAT_PCT
            else 'revenue_up' if revenue_pct >= FLAT_PCT else 'revenue_flat',
            tone='warn', impact=previous - amount, value=pct, threshold=SUPPLIER_PCT,
            link={'type': 'suppliers', 'supplierId': supplier_id},
        ))
    return findings


def _purchasing_ratio(period, comparison):
    link = {'type': 'purchasing'}
    revenue, purchasing = sum(d.revenue for d in period.days), sum(p.amount for p in period.purchases)
    alert = period.ratio_alert_pct
    if alert is not None and revenue > 0 and purchasing / revenue * 100 > alert:
        pct, extra = round(purchasing / revenue * 100, 1), purchasing - revenue * alert / 100
        return _finding(
            'purchasing_ratio', f'进货率{pct}%，超过设定的{alert}%',
            params={'pct': pct, 'alertPct': alert, 'amount': str(round(extra))},
            variant='over_alert', tone='warn', impact=-extra, value=pct, threshold=alert, link=link,
        )
    ratio, previous = comparison.ratio, comparison.previous_ratio
    if not ratio or not previous or abs(ratio - previous) < RATIO_POINTS:
        return None
    extra = (ratio - previous) / 100 * comparison.revenue
    went_up = extra > 0
    return _finding(
        'purchasing_ratio', f"进货率从{previous:.1f}%{'升' if went_up else '降'}到{ratio:.1f}%",
        params={'pct': round(ratio, 1), 'previousPct': round(previous, 1),
                'amount': str(round(abs(extra)))},
        variant='up' if went_up else 'down', tone='warn' if went_up else 'good', impact=-extra,
        value=round(ratio, 1), threshold=RATIO_POINTS, link=link,
    )


def _price_increases(period):
    """Items whose unit price was steady last month and is higher now. The
    "steady" condition is what keeps lump sums entered as one item (a price
    that is different every time) from being read as a price rise."""
    before, now = defaultdict(list), defaultdict(list)
    for bucket, purchases in ((before, period.previous_purchases), (now, period.purchases)):
        for p in purchases:
            if p.item_key and p.unit_price > 0 and not p.is_return:
                bucket[(p.supplier_id, p.item_key)].append(p)
    rises = []
    for key, records in now.items():
        old = [p.unit_price for p in before.get(key, ())]
        if len(old) < 2 or max(old) > min(old) * PRICE_STEADY_SPREAD:
            continue
        old_price = median(old)
        latest = max(records, key=lambda p: p.date)
        extra = sum((p.unit_price - old_price) * p.quantity for p in records)
        pct = _pct(latest.unit_price, old_price)
        if pct >= PRICE_PCT and extra > 0:
            rises.append((extra, pct, old_price, latest))
    if not rises:
        return None
    rises.sort(key=lambda r: r[0], reverse=True)
    extra, pct, old_price, latest = rises[0]
    total = sum(r[0] for r in rises)
    return _finding(
        'price_increase', f'{len(rises)}种商品涨价，按本月用量约多花¥{total:,.0f}',
        params={'count': len(rises), 'amount': str(round(total)), 'item': latest.item,
                'supplierName': period.supplier_names.get(latest.supplier_id, ''), 'pct': pct,
                'beforeAmount': str(round(old_price)), 'afterAmount': str(latest.unit_price)},
        variant='one' if len(rises) == 1 else 'many', tone='warn', impact=-total, threshold=PRICE_PCT,
        link={'type': 'suppliers', 'supplierId': latest.supplier_id},
    )


# ---- 5. Look ahead -----------------------------------------------------------

def month_outlook(period, comparison):
    """Where the running month will end if the remaining days are like the
    same weekdays so far. A weekday a branch never opened on counts as 0."""
    if period.unit != 'month' or not comparison.partial:
        return None
    revenue = sum(d.revenue for d in period.days)
    outlook = {
        'forecast': None, 'remainingDays': (period.end - comparison.through).days,
        'target': None if period.monthly_target is None else str(period.monthly_target),
        'actualPct': None, 'forecastPct': None,
    }
    if period.monthly_target:
        outlook['actualPct'] = round(revenue / period.monthly_target * 100, 1)
    if len({d.date for d in period.days}) < MIN_FORECAST_DAYS:
        return outlook

    now, both, last = defaultdict(list), defaultdict(list), {}
    for d in period.days:
        last[d.branch_id] = max(last.get(d.branch_id, d.date), d.date)
        if d.revenue > 0:
            now[(d.branch_id, d.date.weekday())].append(d.revenue)
    for d in (*period.days, *period.previous_days):
        if d.revenue > 0:
            both[(d.branch_id, d.date.weekday())].append(d.revenue)
    forecast = revenue
    for branch_id, day in last.items():
        while (day := day + timedelta(days=1)) <= period.end:
            key = (branch_id, day.weekday())
            samples = now[key] if len(now[key]) >= 2 else both[key]
            forecast += mean(samples) if samples else 0
    outlook['forecast'] = str(round(forecast))
    if period.monthly_target:
        outlook['forecastPct'] = round(forecast / period.monthly_target * 100, 1)
    return outlook


def _below_target(outlook):
    if not outlook or outlook['forecastPct'] is None or outlook['forecastPct'] >= 100:
        return None
    shortfall = int(outlook['target']) - int(outlook['forecast'])
    return _finding(
        'below_target', f"按现在的速度，月底约为目标的{outlook['forecastPct']}%",
        params={'amount': str(shortfall), 'forecastAmount': outlook['forecast'], 'targetAmount': outlook['target'],
                'pct': outlook['forecastPct'], 'days': outlook['remainingDays']},
        tone='warn', impact=-shortfall, value=outlook['forecastPct'], threshold=100,
    )


# ---- 6. Rank -----------------------------------------------------------------

def _rank(findings, revenue):
    """Biggest yen first; `level` says what the page shows without a tap. The
    change of the whole period (or why there is none) always leads."""
    leading = ('insufficient_sample', 'no_previous', 'revenue_change')
    findings.sort(key=lambda f: (f['rule'] not in leading, -abs(int(f['impact'] or 0))))
    shown = defaultdict(int)
    for f in findings:
        worth_it = f['rule'] in leading or abs(int(f['impact'] or 0)) >= revenue * KEY_MIN_REVENUE_PCT / 100
        if worth_it and sum(shown.values()) < KEY_LIMIT and shown[f['rule']] < KEY_PER_RULE:
            f['level'] = 'key'
            shown[f['rule']] += 1
        else:
            f['level'] = 'more'
    return sorted(findings, key=lambda f: f['level'] != 'key')


def _too_little_data(report_days):
    return _finding(
        'insufficient_sample', f'有日报的天数不足{MIN_REPORT_DAYS}天，数据不足，暂不判断',
        params={'days': MIN_REPORT_DAYS, 'count': report_days}, threshold=MIN_REPORT_DAYS, value=report_days,
    )


def month_highlights(period, comparison, gaps, outlook):
    report_days = len({d.date for d in period.days})
    if report_days < MIN_REPORT_DAYS:
        found = [_too_little_data(report_days)]
    else:
        found = [
            _revenue_change(comparison),
            _branch_change(period, comparison),
            _calendar_effect(period, comparison),
            *_odd_days(period, gaps),
            *_supplier_costs(period, comparison),
            _purchasing_ratio(period, comparison),
            _price_increases(period),
            _below_target(outlook),
        ]
    return _rank([f for f in found if f], comparison.revenue or sum(d.revenue for d in period.days)) + _month_facts(period)


def year_highlights(period, comparison):
    report_days = len({d.date for d in period.days})
    if report_days < MIN_REPORT_DAYS:
        found = [_too_little_data(report_days)]
    else:
        found = [
            _revenue_change(comparison),
            _branch_change(period, comparison),
            _calendar_effect(period, comparison),
            _recent_trend(period),
            *_odd_months(period),
            *_supplier_costs(period, comparison),
            _purchasing_ratio(period, comparison),
        ]
    return _rank([f for f in found if f], comparison.revenue or sum(d.revenue for d in period.days)) + _year_facts(period)


# ---- Year only: whole months instead of single days ---------------------------

def _full_months(period, days):
    """{(year, month): days} without the month that is still running."""
    months = defaultdict(list)
    for d in days:
        if d.revenue > 0:
            months[(d.date.year, d.date.month)].append(d)
    if period.partial and months:
        running = max(d.date for d in period.days)
        if (running + timedelta(days=1)).month == running.month:
            months.pop((running.year, running.month), None)
    return months


def _recent_trend(period):
    """The last three full months against the three before, as revenue per
    report, over the branches that were open throughout."""
    months = _full_months(period, [*period.previous_days, *period.days])
    year = period.end.year
    recent = sorted(key for key in months if key[0] <= year)[-6:]
    if len(recent) < 6 or recent[3][0] != year:
        return None
    first, last = recent[0], recent[-1]
    if (last[0] - first[0]) * 12 + last[1] - first[1] != 5:
        return None
    steady = set.intersection(*({d.branch_id for d in months[key]} for key in recent))
    if not steady:
        return None
    before, after = (
        [d.revenue for key in keys for d in months[key] if d.branch_id in steady] for keys in (recent[:3], recent[3:])
    )
    pct = _pct(mean(after), mean(before))
    if abs(pct) < TREND_PCT:
        return None
    impact = (mean(after) - mean(before)) * len(after)
    return _finding(
        'recent_trend', f"最近3个月的日均比再前3个月{'高' if pct > 0 else '低'}{abs(pct)}%",
        params={'pct': abs(pct), 'from': f'{recent[3][0]}-{recent[3][1]:02d}', 'to': f'{last[0]}-{last[1]:02d}',
                'amount': str(round(abs(impact)))},
        variant='up' if pct > 0 else 'down', tone='good' if pct > 0 else 'bad', impact=impact, value=pct,
        threshold=TREND_PCT,
    )


def _odd_months(period):
    months = _full_months(period, period.days)
    averages = {key: mean(d.revenue for d in days) for key, days in months.items()}
    if len(averages) < MIN_MONTHS:
        return []
    findings = []
    for key, average in averages.items():
        usual = median(value for other, value in averages.items() if other != key)
        pct = _pct(average, usual)
        if abs(pct) < MONTH_PCT:
            continue
        month = f'{key[0]}-{key[1]:02d}'
        impact = (average - usual) * len(months[key])
        findings.append(_finding(
            'odd_month', f"{month} 的日均比其他月份{'高' if pct > 0 else '低'}{abs(pct)}%",
            params={'month': month, 'pct': abs(pct), 'revenueAmount': str(round(average)),
                    'usualAmount': str(round(usual)), 'amount': str(round(abs(impact)))},
            variant='high' if pct > 0 else 'low', tone='good' if pct > 0 else 'warn', impact=impact,
            value=pct, threshold=MONTH_PCT, link={'type': 'month', 'month': month},
        ))
    return findings


# ---- Plain facts, always folded ------------------------------------------------

def _top_branch(period):
    totals = defaultdict(int)
    for d in period.days:
        totals[d.branch_id] += d.revenue
    if len(period.branch_names) < 2 or not any(totals.values()):
        return []
    top = max(totals, key=totals.get)
    name = period.branch_names.get(top, '')
    return [_finding(
        'top_branch_by_revenue', f'营业额最高的分店为 {name}', level='more',
        params={'branchId': top, 'branchName': name, 'amount': str(totals[top])},
    )]


def _month_facts(period):
    facts = []
    by_date = defaultdict(int)
    for d in period.days:
        by_date[d.date] += d.revenue
    open_days = {when: revenue for when, revenue in by_date.items() if revenue > 0}
    if open_days:
        for rule, pick, word in (('highest_revenue_day', max, '最高'), ('lowest_revenue_day', min, '最低')):
            when = pick(open_days, key=open_days.get)
            facts.append(_finding(
                rule, f'营业额{word}日为 {when.isoformat()}（¥{open_days[when]:,}）', level='more',
                params={'date': when.isoformat(), 'amount': str(open_days[when])},
            ))
    facts += _top_branch(period)
    heavy = {when: count for when, count in period.edit_counts.items() if count >= HEAVY_EDIT_COUNT}
    if heavy:
        when = max(heavy, key=heavy.get)
        facts.append(_finding(
            'daily_report_heavily_edited', f'{when.isoformat()} 的日报修改了 {heavy[when]} 次，建议确认',
            level='more', tone='warn', value=heavy[when], threshold=HEAVY_EDIT_COUNT,
            params={'date': when.isoformat(), 'count': heavy[when], 'days': len(heavy)},
            variant='one' if len(heavy) == 1 else 'many',
        ))
    return facts


def _year_facts(period):
    facts = []
    months = _full_months(period, period.days)
    usual_reports = max(map(len, months.values()), default=0)
    # A month with only a few days entered isn't the "lowest" month.
    totals = {
        key: sum(d.revenue for d in days) for key, days in months.items()
        if len(days) >= usual_reports * COMPARABLE_SHARE
    }
    if len(totals) >= 2:
        best, worst = max(totals, key=totals.get), min(totals, key=totals.get)
        best_month, worst_month = (f'{key[0]}-{key[1]:02d}' for key in (best, worst))
        facts.append(_finding(
            'best_worst_month', f'营业额最高月为 {best_month}，最低月为 {worst_month}（不含未结束的月份）', level='more',
            params={'best': best_month, 'bestAmount': str(totals[best]),
                    'worst': worst_month, 'worstAmount': str(totals[worst])},
        ))
    return facts + _top_branch(period)
