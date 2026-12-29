import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from common.test_utils import ApiTestCase
from dailyreports.models import DailyReport
from dashboard.models import MonthlyExpense
from paymentmethods.models import PaymentMethodDef
from purchasing.models import PurchaseRecord, Supplier
from staff.models import StaffMember
from wages.models import WageEmployeeResult, WageMonthlyClosing


class BookkeepingSlicesBackendTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.cash_a = PaymentMethodDef.objects.get(branch=self.branch_a, protected=True)
        self.card_a = PaymentMethodDef.objects.get(branch=self.branch_a, code='creditCard')
        self.card_a.fee_rate = Decimal('3.00')
        self.card_a.save(update_fields=['fee_rate'])
        self.supplier_a = Supplier.objects.create(
            organization=self.org,
            name='築地青果',
            invoice_number='T1234567890123',
            default_tax_rate='8',
        )

    def test_monthly_expense_crud_and_copy_previous_is_idempotent(self):
        self.login_as(self.branch_a_user)

        # Create recurring + one-off expenses in January
        r1 = self.client.post('/api/monthly-expenses/', {
            'month': '2026-01', 'category': 'rent', 'name': '店舗家賃',
            'amount': 250000, 'tax_rate': '10', 'is_recurring': True,
        }, format='json')
        self.assertEqual(r1.status_code, 201, r1.data)

        r2 = self.client.post('/api/monthly-expenses/', {
            'month': '2026-01', 'category': 'repairs', 'name': '冷蔵庫修理',
            'amount': 35000, 'tax_rate': '10', 'is_recurring': False,
        }, format='json')
        self.assertEqual(r2.status_code, 201, r2.data)

        # Copy recurring into February
        cp = self.client.post('/api/monthly-expenses/copy_previous/', {'month': '2026-02'}, format='json')
        self.assertEqual(cp.status_code, 200, cp.data)
        self.assertEqual(cp.data['copiedCount'], 1)

        # Re-clicking copy_previous is idempotent (0 duplicates)
        cp2 = self.client.post('/api/monthly-expenses/copy_previous/', {'month': '2026-02'}, format='json')
        self.assertEqual(cp2.status_code, 200)
        self.assertEqual(cp2.data['copiedCount'], 0)

        feb_list = self.client.get('/api/monthly-expenses/?month=2026-02')
        self.assertEqual(len(feb_list.data), 1)
        self.assertEqual(feb_list.data[0]['name'], '店舗家賃')

        # Staff role cannot access monthly expenses
        self.login_as(self.staff_user)
        self.assertEqual(self.client.get('/api/monthly-expenses/').status_code, 403)

    def test_pnl_tax_category_fees_and_wages_in_monthly_and_yearly_analysis(self):
        # Opt into monthly wage totals (off by default per A2 privacy switch).
        self.org.hidden_features = []
        self.org.save(update_fields=['hidden_features'])

        # Revenue 100,000: card 50,000 (3% fee = 1,500), cash 50,000; daily expense 4,000 (consumables, 10%)
        DailyReport.objects.create(
            branch=self.branch_a,
            date=date(2026, 3, 10),
            total_revenue=100000,
            total_customers=40,
            payment_amounts={str(self.card_a.id): 50000},
            expenses=[{'itemName': '洗剤', 'amount': 4000, 'purpose': '清掃', 'category': 'consumables', 'taxRate': '10'}],
        )
        # Purchase 20,000 (8%) and Return -2,000 (8%) => net purchasing 18,000
        PurchaseRecord.objects.create(
            branch=self.branch_a, date=date(2026, 3, 11), supplier=self.supplier_a,
            record_type=PurchaseRecord.RecordType.PURCHASE, tax_rate='8',
            item_name='トマト', quantity=10, unit_price=2000,
        )
        PurchaseRecord.objects.create(
            branch=self.branch_a, date=date(2026, 3, 12), supplier=self.supplier_a,
            record_type=PurchaseRecord.RecordType.RETURN, tax_rate='8',
            item_name='トマト返品', quantity=1, unit_price=2000,
        )
        # Fixed expense 30,000 (rent, 10%)
        MonthlyExpense.objects.create(
            branch=self.branch_a, month=date(2026, 3, 1), category='rent',
            name='家賃', amount=30000, tax_rate='10',
        )
        # Confirmed wage closing 25,000
        emp = StaffMember.objects.create(branch=self.branch_a, name='佐藤')
        closing = WageMonthlyClosing.objects.create(
            branch=self.branch_a, month=date(2026, 3, 1), status=WageMonthlyClosing.Status.CONFIRMED,
        )
        WageEmployeeResult.objects.create(
            closing=closing, employee=emp, employment_type='hourly', estimated_total=25000,
        )

        self.login_as(self.branch_a_user)
        resp = self.client.get('/api/dashboard/monthly-analysis/?month=2026-03')
        self.assertEqual(resp.status_code, 200, resp.data)
        d = resp.data
        self.assertEqual(d['revenue'], '100000')
        self.assertEqual(d['purchasing'], '18000')
        self.assertEqual(d['expenses'], '4000')
        self.assertEqual(d['tentativeOperatingGap'], '78000')  # unchanged formula
        self.assertEqual(d['fixedExpenses'], '30000')
        self.assertEqual(d['estimatedPaymentFees'], '1500')
        self.assertEqual(d['wagesTotal'], '25000')
        # 100000 - 18000 - 4000 - 30000 - 1500 = 46500
        self.assertEqual(d['estimatedOperatingProfitExclWages'], '46500')
        # 46500 - 25000 = 21500
        self.assertEqual(d['estimatedOperatingProfitInclWages'], '21500')

        tax_by_rate = {row['taxRate']: row for row in d['taxBreakdown']}
        self.assertEqual(tax_by_rate['8']['purchasing'], '18000')
        self.assertEqual(tax_by_rate['10']['expenses'], '4000')
        self.assertEqual(tax_by_rate['10']['fixedExpenses'], '30000')

        cats = {row['category']: row for row in d['expenseByCategory']}
        self.assertEqual(cats['rent']['fixedAmount'], '30000')
        self.assertEqual(cats['consumables']['dailyAmount'], '4000')

        # Yearly analysis carries the same P&L totals
        y_resp = self.client.get('/api/dashboard/yearly-analysis/?year=2026')
        self.assertEqual(y_resp.status_code, 200)
        self.assertEqual(y_resp.data['fixedExpenses'], '30000')
        self.assertEqual(y_resp.data['estimatedOperatingProfitInclWages'], '21500')

    def test_accounting_csv_exports_freee_mf_and_yayoi_sjis(self):
        DailyReport.objects.create(
            branch=self.branch_a, date=date(2026, 4, 5), total_revenue=50000, total_customers=20,
            payment_amounts={str(self.card_a.id): 20000},
            expenses=[{'itemName': 'レシート用紙', 'amount': 1200, 'purpose': '', 'category': 'consumables', 'taxRate': '10'}],
        )
        PurchaseRecord.objects.create(
            branch=self.branch_a, date=date(2026, 4, 6), supplier=self.supplier_a,
            record_type=PurchaseRecord.RecordType.PURCHASE, tax_rate='8',
            item_name='牛肉', quantity=2, unit_price=3000,
        )
        MonthlyExpense.objects.create(
            branch=self.branch_a, month=date(2026, 4, 1), category='utilities',
            name='電気代', amount=15000, tax_rate='10',
        )

        self.login_as(self.branch_a_user)

        # freee UTF-8
        r_freee = self.client.get('/api/dashboard/accounting-export/?month=2026-04&software=freee&encoding=utf8')
        self.assertEqual(r_freee.status_code, 200)
        rows_freee = list(csv.reader(io.StringIO(r_freee.content.decode('utf-8-sig'))))
        self.assertEqual(rows_freee[0][0], '収支区分')
        self.assertGreaterEqual(len(rows_freee), 6)  # header + 2 sales + 1 daily exp + 1 purchase + 1 fixed exp
        joined_freee = '\n'.join(','.join(r) for r in rows_freee)
        self.assertIn('T1234567890123', joined_freee)
        self.assertIn('課対仕入8%（軽）', joined_freee)
        self.assertIn('水道光熱費', joined_freee)

        # Money Forward UTF-8
        r_mf = self.client.get('/api/dashboard/accounting-export/?month=2026-04&software=mf')
        self.assertEqual(r_mf.status_code, 200)
        rows_mf = list(csv.reader(io.StringIO(r_mf.content.decode('utf-8-sig'))))
        self.assertEqual(rows_mf[0][0], '取引No')
        self.assertEqual(rows_mf[0][2], '借方勘定科目')

        # Yayoi 25-column Shift-JIS (CP932)
        r_yayoi = self.client.get('/api/dashboard/accounting-export/?month=2026-04&software=yayoi&encoding=sjis')
        self.assertEqual(r_yayoi.status_code, 200)
        rows_yayoi = list(csv.reader(io.StringIO(r_yayoi.content.decode('cp932'))))
        self.assertGreaterEqual(len(rows_yayoi), 5)
        self.assertEqual(len(rows_yayoi[0]), 25)
        self.assertEqual(rows_yayoi[0][0], '2000')

        # Staff blocked
        self.login_as(self.staff_user)
        self.assertEqual(self.client.get('/api/dashboard/accounting-export/?month=2026-04&software=freee').status_code, 403)

    def test_supplier_invoice_validation_and_payment_status(self):
        self.login_as(self.admin)

        bad = self.client.post('/api/suppliers/', {'name': 'BadInv', 'invoice_number': '12345'}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertIn('invalid-invoice-number', str(bad.data))

        good = self.client.post('/api/suppliers/', {'name': 'GoodInv', 'invoice_number': 't9876543210123'}, format='json')
        self.assertEqual(good.status_code, 201, good.data)
        self.assertEqual(good.data['invoice_number'], 'T9876543210123')

        # Mark paid for 2026-04
        pay = self.client.patch(
            f"/api/suppliers/{self.supplier_a.id}/payment-status/?month=2026-04&branch={self.branch_a.id}",
            {'paid': True, 'paid_date': '2026-05-05', 'note': '三井住友振込'},
            format='json',
        )
        self.assertEqual(pay.status_code, 200, pay.data)
        self.assertTrue(pay.data['paid'])
        self.assertEqual(pay.data['paid_date'], '2026-05-05')

        listed = self.client.get(f'/api/suppliers/?month=2026-04&branch={self.branch_a.id}')
        row = next(s for s in listed.data if s['id'] == self.supplier_a.id)
        self.assertTrue(row['payment_status']['paid'])
        self.assertEqual(row['payment_status']['note'], '三井住友振込')

    def test_purchase_return_and_negative_guard(self):
        self.login_as(self.branch_a_user)

        # Negative quantity rejected
        neg = self.client.post('/api/purchases/', {
            'date': '2026-04-10', 'supplier': self.supplier_a.id,
            'item_name': 'ネギ', 'quantity': -2, 'unit_price': 500,
        }, format='json')
        self.assertEqual(neg.status_code, 400)

        # Return record with positive quantity/unit_price computes negative amount
        ret = self.client.post('/api/purchases/', {
            'date': '2026-04-10', 'supplier': self.supplier_a.id,
            'record_type': 'return', 'tax_rate': '8',
            'item_name': 'ネギ不良返品', 'quantity': 2, 'unit_price': 500,
        }, format='json')
        self.assertEqual(ret.status_code, 201, ret.data)
        self.assertEqual(Decimal(ret.data['amount']), Decimal('-1000'))

    def test_payment_method_fee_rate_validation_and_cash_guard(self):
        self.login_as(self.branch_a_user)

        # Cannot set fee_rate on cash
        r_cash = self.client.patch(f'/api/payment-methods/{self.cash_a.id}/', {'fee_rate': '1.50'}, format='json')
        self.assertEqual(r_cash.status_code, 400)

        # Out-of-range fee rejected
        r_bad = self.client.patch(f'/api/payment-methods/{self.card_a.id}/', {'fee_rate': '120.00'}, format='json')
        self.assertEqual(r_bad.status_code, 400)

        # Valid fee accepted
        r_ok = self.client.patch(f'/api/payment-methods/{self.card_a.id}/', {'fee_rate': '3.24'}, format='json')
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(Decimal(r_ok.data['fee_rate']), Decimal('3.24'))

    def test_expense_suggestions_bounded_to_180_days_and_returns_category(self):
        today = timezone.localdate()
        DailyReport.objects.create(
            branch=self.branch_a, date=today - timedelta(days=5), total_revenue=10000,
            expenses=[{'itemName': '氷', 'amount': 500, 'purpose': '補充', 'category': 'consumables', 'taxRate': '8'}],
        )
        DailyReport.objects.create(
            branch=self.branch_a, date=today - timedelta(days=250), total_revenue=10000,
            expenses=[{'itemName': '古い経費', 'amount': 999, 'purpose': '', 'category': 'other', 'taxRate': '10'}],
        )

        self.login_as(self.branch_a_user)
        resp = self.client.get(f'/api/daily-reports/expense_suggestions/?branch={self.branch_a.id}')
        self.assertEqual(resp.status_code, 200)
        names = [r['itemName'] for r in resp.data]
        self.assertIn('氷', names)
        self.assertNotIn('古い経費', names)
        ice = next(r for r in resp.data if r['itemName'] == '氷')
        self.assertEqual(ice['lastCategory'], 'consumables')
        self.assertEqual(ice['lastTaxRate'], '8')
