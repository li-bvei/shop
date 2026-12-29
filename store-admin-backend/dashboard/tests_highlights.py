"""The rules behind "本月重点" (highlights.py) and the merged payment methods."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext

from branches.models import Branch
from common.test_utils import ApiTestCase
from dailyreports.models import DailyReport
from paymentmethods.models import PaymentMethodDef

from .analysis import _branch_targets
from .highlights import (
    Day, Period, Purchase, compare, days_against_usual, month_highlights, month_outlook, year_highlights,
)

NAMES = {'a': 'A店', 'b': 'B店', 'c': 'C店'}


def usual_revenue(when):
    """A shop that is busy on Friday and Saturday, every week."""
    return {4: 150_000, 5: 200_000}.get(when.weekday(), 100_000)


def month_days(year, month, *, branches=('a',), until=None, factor=None, customers_factor=None, spend=2_000):
    """One report a day; `factor(branch, date)` scales revenue and customers
    alike unless `customers_factor` says otherwise."""
    days = []
    for n in range(1, (until or monthrange(year, month)[1]) + 1):
        when = date(year, month, n)
        for branch in branches:
            revenue = usual_revenue(when) * (factor(branch, when) if factor else 1)
            by_customers = customers_factor(branch, when) if customers_factor else 1
            customers = usual_revenue(when) * by_customers if customers_factor else revenue
            days.append(Day(branch, when, round(revenue), round(customers / spend)))
    return days


def make_period(
    days, previous_days, *, end=date(2026, 9, 30), partial=False, purchases=(), previous_purchases=(), **extra
):
    branches = {d.branch_id for d in (*days, *previous_days)}
    return Period(
        unit=extra.pop('unit', 'month'), end=end, partial=partial, days=days, previous_days=previous_days,
        purchases=list(purchases), previous_purchases=list(previous_purchases),
        branch_names={b: NAMES[b] for b in sorted(branches)}, supplier_names={1: '肉屋', 2: '酒屋'}, **extra,
    )


def analyse(period):
    comparison = compare(period)
    gaps = days_against_usual(period.days, period.previous_days)
    return month_highlights(period, comparison, gaps, month_outlook(period, comparison))


def by_rule(findings, rule):
    return [f for f in findings if f['rule'] == rule]


class FairComparisonTests(SimpleTestCase):
    def test_running_month_is_compared_with_the_same_days(self):
        period = make_period(month_days(2026, 9, until=10), month_days(2026, 8), partial=True)
        comparison = compare(period)
        self.assertTrue(comparison.partial)
        self.assertEqual(len(comparison.previous_days), 10)
        self.assertEqual(max(d.date for d in comparison.previous_days), date(2026, 8, 10))

    def test_branch_that_is_a_day_behind_is_compared_one_day_shorter(self):
        days = month_days(2026, 9, until=10) + month_days(2026, 9, branches=('b',), until=9)
        period = make_period(days, month_days(2026, 8, branches=('a', 'b')), partial=True)
        before = compare(period).previous_days
        self.assertEqual(sum(d.branch_id == 'a' for d in before), 10)
        self.assertEqual(sum(d.branch_id == 'b' for d in before), 9)

    def test_finished_month_is_compared_with_the_whole_previous_one(self):
        comparison = compare(make_period(month_days(2026, 9), month_days(2026, 8)))
        self.assertFalse(comparison.partial)
        self.assertEqual(len(comparison.previous_days), 31)

    def test_new_branch_is_left_out_instead_of_counting_as_growth(self):
        period = make_period(month_days(2026, 9, branches=('a', 'b')), month_days(2026, 8))
        comparison = compare(period)
        self.assertEqual(comparison.left_out_branches, ['b'])
        self.assertEqual({d.branch_id for d in comparison.days}, {'a'})
        self.assertLess(abs(comparison.revenue_pct), 10)

    def test_year_only_uses_months_both_years_have(self):
        days = [d for m in range(1, 13) for d in month_days(2026, m)]
        previous = [d for m in (11, 12) for d in month_days(2025, m)]
        comparison = compare(make_period(days, previous, unit='year', end=date(2026, 12, 31)))
        self.assertEqual(comparison.months, [11, 12])
        self.assertLess(abs(comparison.revenue_pct), 5)

    def test_nothing_to_compare_with_says_so(self):
        findings = analyse(make_period(month_days(2026, 9), []))
        self.assertEqual(findings[0]['rule'], 'no_previous')
        self.assertFalse(by_rule(findings, 'revenue_change'))


class RevenueCauseTests(SimpleTestCase):
    def change(self, **kwargs):
        # August and September 2026 both cut to 28 days: four of each weekday.
        days = month_days(2026, 9, until=28, **kwargs)
        return by_rule(analyse(make_period(days, month_days(2026, 8, until=28))), 'revenue_change')[0]

    def test_fewer_customers(self):
        finding = self.change(factor=lambda *_: 0.8)
        self.assertEqual(finding['params']['variant'], 'down_customers')
        self.assertEqual(finding['tone'], 'bad')

    def test_each_customer_spending_less(self):
        finding = self.change(factor=lambda *_: 0.8, customers_factor=lambda *_: 1)
        self.assertEqual(finding['params']['variant'], 'down_spend')

    def test_the_two_effects_add_up_to_the_change(self):
        finding = self.change(factor=lambda *_: 0.9 * 1.05, customers_factor=lambda *_: 0.9)
        effects = int(finding['params']['customersEffect']) + int(finding['params']['spendEffect'])
        self.assertAlmostEqual(effects, int(finding['impact']), delta=2)

    def test_small_change_is_called_flat(self):
        self.assertEqual(self.change(factor=lambda *_: 0.99)['params']['variant'], 'flat')

    def test_no_split_when_customers_were_not_entered(self):
        finding = self.change(factor=lambda *_: 0.8, customers_factor=lambda *_: 0)
        self.assertEqual(finding['params']['variant'], 'down')
        self.assertNotIn('customersEffect', finding['params'])

    def test_change_is_traced_to_the_branch_behind_it(self):
        days = month_days(2026, 9, until=28, branches=('a', 'b', 'c'), factor=lambda b, _: 0.7 if b == 'b' else 1)
        finding = by_rule(analyse(make_period(days, month_days(2026, 8, until=28, branches=('a', 'b', 'c')))), 'branch_change')[0]
        self.assertEqual((finding['params']['variant'], finding['params']['branchId']), ('one_down', 'b'))


class OddDayTests(SimpleTestCase):
    def test_busy_saturdays_are_not_odd(self):
        findings = analyse(make_period(month_days(2026, 9), month_days(2026, 8)))
        self.assertEqual(by_rule(findings, 'odd_day') + by_rule(findings, 'odd_run'), [])

    def test_low_days_in_a_row_become_one_finding(self):
        low = {date(2026, 9, n) for n in range(8, 13)}
        days = month_days(2026, 9, factor=lambda _, when: 0.6 if when in low else 1)
        findings = analyse(make_period(days, month_days(2026, 8)))
        runs = by_rule(findings, 'odd_run')
        self.assertEqual(len(runs), 1)
        self.assertEqual(by_rule(findings, 'odd_day'), [])
        self.assertEqual((runs[0]['params']['from'], runs[0]['params']['to'], runs[0]['params']['days']),
                         ('2026-09-08', '2026-09-12', 5))
        # Opens the day (and branch) that is furthest from its usual: Saturday the 12th.
        self.assertEqual(runs[0]['link'], {'type': 'daily-report', 'date': '2026-09-12', 'branchId': 'a'})

    def test_single_day_carries_the_memo_written_on_it(self):
        days = [
            d._replace(revenue=40_000, note='台風のため早じまい') if d.date == date(2026, 9, 16) else d
            for d in month_days(2026, 9)
        ]
        found = by_rule(analyse(make_period(days, month_days(2026, 8))), 'odd_day')
        self.assertEqual([f['params']['date'] for f in found], ['2026-09-16'])
        self.assertEqual(found[0]['params']['note'], '台風のため早じまい')

    def test_missing_report_does_not_look_like_a_bad_day(self):
        days = [d for d in month_days(2026, 9, branches=('a', 'b')) if (d.branch_id, d.date.day) != ('b', 16)]
        findings = analyse(make_period(days, month_days(2026, 8, branches=('a', 'b'))))
        self.assertEqual(by_rule(findings, 'odd_day'), [])


class CostTests(SimpleTestCase):
    def purchases(self, month, *, amount=50_000, price=1_000, supplier=1, days=(3, 10, 17, 24)):
        return [
            Purchase('a', supplier, date(2026, month, n), amount, item='牛バラ', item_key='牛バラ', unit_price=price, quantity=amount / price)
            for n in days
        ]

    def analyse(self, now, before, factor=0.8):
        return analyse(make_period(
            month_days(2026, 9, until=28, factor=lambda *_: factor), month_days(2026, 8, until=28),
            purchases=now, previous_purchases=before,
        ))

    def test_supplier_up_while_revenue_is_down(self):
        found = by_rule(self.analyse(self.purchases(9, amount=70_000), self.purchases(8)), 'supplier_cost_up')
        self.assertEqual(found[0]['params']['variant'], 'revenue_down')
        self.assertEqual(found[0]['link'], {'type': 'suppliers', 'supplierId': 1})

    def test_supplier_growing_with_revenue_is_fine(self):
        found = self.analyse(self.purchases(9, amount=65_000), self.purchases(8), factor=1.3)
        self.assertEqual(by_rule(found, 'supplier_cost_up'), [])

    def test_price_rise_needs_a_steady_price_before(self):
        dearer = self.purchases(9, price=1_300)
        self.assertEqual(len(by_rule(self.analyse(dearer, self.purchases(8)), 'price_increase')), 1)
        lump_sums = [p._replace(unit_price=800 + 100 * n) for n, p in enumerate(self.purchases(8))]
        self.assertEqual(by_rule(self.analyse(dearer, lump_sums), 'price_increase'), [])

    def test_purchasing_ratio_over_the_shops_own_limit(self):
        period = make_period(
            month_days(2026, 9, until=28), month_days(2026, 8, until=28),
            purchases=self.purchases(9, amount=400_000), previous_purchases=self.purchases(8, amount=400_000), ratio_alert_pct=30,
        )
        self.assertEqual(by_rule(analyse(period), 'purchasing_ratio')[0]['params']['variant'], 'over_alert')


class OutlookTests(SimpleTestCase):
    def outlook(self, until, **extra):
        period = make_period(month_days(2026, 9, until=until), month_days(2026, 8), partial=True, **extra)
        return month_outlook(period, compare(period))

    def test_remaining_days_use_their_own_weekday(self):
        whole_month = sum(usual_revenue(date(2026, 9, 1) + timedelta(days=n)) for n in range(30))
        outlook = self.outlook(15, monthly_target=whole_month * 2)
        self.assertEqual(int(outlook['forecast']), whole_month)
        self.assertEqual((outlook['remainingDays'], outlook['forecastPct']), (15, 50.0))

    def test_no_forecast_in_the_first_days_of_the_month(self):
        self.assertIsNone(self.outlook(6)['forecast'])

    def test_finished_month_has_no_outlook(self):
        period = make_period(month_days(2026, 9), month_days(2026, 8))
        self.assertIsNone(month_outlook(period, compare(period)))


class RankingTests(SimpleTestCase):
    def test_too_few_days_judges_nothing(self):
        findings = analyse(make_period(month_days(2026, 9, until=4), month_days(2026, 8), partial=True))
        self.assertEqual([f['rule'] for f in findings if f['level'] == 'key'], ['insufficient_sample'])

    def test_at_most_five_up_front_biggest_first(self):
        odd = {3: 0.3, 9: 0.2, 15: 0.1, 23: 1.9}
        days = month_days(2026, 9, branches=('a', 'b', 'c'), factor=lambda b, when: odd.get(when.day, 0.8 if b == 'a' else 0.95))
        findings = analyse(make_period(days, month_days(2026, 8, branches=('a', 'b', 'c'))))
        key = [f for f in findings if f['level'] == 'key']
        self.assertLessEqual(len(key), 5)
        self.assertLessEqual(len(by_rule(key, 'odd_day')), 2)
        self.assertEqual(key[0]['rule'], 'revenue_change')
        sizes = [abs(int(f['impact'])) for f in key[1:]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_year_finds_the_month_that_stands_out(self):
        days = [d for m in range(1, 13) for d in month_days(2026, m, factor=lambda _, when: 0.7 if when.month == 2 else 1)]
        period = make_period(days, [], unit='year', end=date(2026, 12, 31))
        found = by_rule(year_highlights(period, compare(period)), 'odd_month')
        self.assertEqual([f['params']['month'] for f in found], ['2026-02'])


class PaymentMethodGroupTests(ApiTestCase):
    def method(self, branch, key):
        return PaymentMethodDef.objects.get(branch=branch, i18n_key=key)

    def groups(self, amounts):
        by_branch = {}
        for method_id, branch, amount in amounts:
            by_branch.setdefault(branch, {})[str(method_id)] = amount
        for branch, paid in by_branch.items():
            DailyReport.objects.create(
                branch=branch, date=date(2026, 1, 5), total_revenue=sum(paid.values()), total_customers=1, payment_amounts=paid,
            )
        self.login_as(self.admin)
        data = self.client.get('/api/dashboard/monthly-analysis/?month=2026-01').data
        return data, {g['key']: g for g in data['paymentMethodGroups']}

    def test_the_same_method_in_two_branches_is_one_entry(self):
        cash_a, cash_b = (self.method(b, 'paymentMethod.cash') for b in (self.branch_a, self.branch_b))
        data, groups = self.groups([(cash_a.id, self.branch_a, 3000), (cash_b.id, self.branch_b, 2000)])
        self.assertEqual(list(groups), ['paymentMethod.cash'])
        self.assertEqual(Decimal(groups['paymentMethod.cash']['amount']), 5000)
        self.assertEqual(len(data['paymentMethodBreakdown']), 2)

    def test_renamed_default_still_merges(self):
        card = self.method(self.branch_a, 'paymentMethod.creditCard')
        own = PaymentMethodDef.objects.create(branch=self.branch_b, code='own-card', custom_name='クレジット')
        _, groups = self.groups([(card.id, self.branch_a, 3000), (own.id, self.branch_b, 2000)])
        self.assertEqual(list(groups), ['paymentMethod.creditCard'])

    def test_fee_is_added_up_and_the_rate_is_empty_when_branches_differ(self):
        card_a, card_b = (self.method(b, 'paymentMethod.creditCard') for b in (self.branch_a, self.branch_b))
        PaymentMethodDef.objects.filter(id=card_a.id).update(fee_rate=Decimal('3'))
        PaymentMethodDef.objects.filter(id=card_b.id).update(fee_rate=Decimal('2'))
        data, groups = self.groups([(card_a.id, self.branch_a, 10000), (card_b.id, self.branch_b, 10000)])
        self.assertIsNone(groups['paymentMethod.creditCard']['feeRate'])
        self.assertEqual(Decimal(groups['paymentMethod.creditCard']['estimatedFee']), 500)
        self.assertEqual(Decimal(data['estimatedPaymentFees']), 500)

    def test_method_deleted_later_keeps_its_amount(self):
        own = PaymentMethodDef.objects.create(branch=self.branch_a, code='own', custom_name='商品券')
        _, groups = self.groups([(own.id, self.branch_a, 1200)])
        self.assertEqual(groups['custom:商品券']['customName'], '商品券')
        PaymentMethodDef.objects.filter(id=own.id).delete()
        data = self.client.get('/api/dashboard/monthly-analysis/?month=2026-01').data
        self.assertEqual([(g['key'], Decimal(g['amount'])) for g in data['paymentMethodGroups']], [('deleted', Decimal(1200))])


class MonthlyAnalysisLoadTests(ApiTestCase):
    def test_queries_do_not_grow_with_the_number_of_reports(self):
        self.login_as(self.admin)

        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client.get('/api/dashboard/monthly-analysis/?month=2026-01').status_code, 200)
            return len(captured)

        def reports(branch, days):
            DailyReport.objects.bulk_create([
                DailyReport(branch=branch, date=date(2026, 1, n), total_revenue=1000, total_customers=1) for n in days
            ])

        reports(self.branch_a, range(1, 8))
        queries()  # the first request also fills caches
        few = queries()
        reports(self.branch_a, range(8, 32))
        reports(self.branch_b, range(1, 32))
        self.assertEqual(queries(), few)


class BranchTargetTests(SimpleTestCase):
    def test_target_only_counts_when_every_branch_in_view_has_one(self):
        with_target, without = Branch(monthly_revenue_target=5_000_000), Branch()
        self.assertEqual(_branch_targets([with_target, with_target])[0], 10_000_000)
        self.assertIsNone(_branch_targets([with_target, without])[0])
