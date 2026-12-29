from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from accounts.models import User
from billing.models import CreditCustomer, Invoice
from common.test_utils import ApiTestCase, TEST_PASSWORD
from dailyreports.models import DailyReport
from paymentmethods.models import PaymentMethodDef


class BillingInvoiceTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.customer = CreditCustomer.objects.create(
            organization=self.org,
            name='株式会社大阪商事',
            honorific='御中',
            contact_name='田中様',
            payment_terms='月末締め・翌月末払い',
        )
        self.accountant = User.objects.create_user(
            username='billing-accountant',
            password=TEST_PASSWORD,
            role=User.Role.ACCOUNTANT,
            organization=self.org,
        )

    def test_invoice_auto_number_inner_tax_lifecycle_and_reconciliation(self):
        self.login_as(self.admin)
        today = timezone.localdate()
        # Seed a DailyReport with ¥55,000 onCredit (掛金)
        credit_pm = PaymentMethodDef.objects.filter(branch=self.branch_a, code='onCredit').first()
        if credit_pm:
            DailyReport.objects.create(
                branch=self.branch_a,
                date=today,
                total_revenue=100000,
                total_customers=20,
                payment_amounts={str(credit_pm.id): 55000},
            )

        # Create invoice with 10% + 8% lines
        resp = self.client.post('/api/billing/invoices/', {
            'branch': self.branch_a.id,
            'customer': self.customer.id,
            'subject': 'ご飲食代',
            'issue_date': today.isoformat(),
            'due_date': (today + timedelta(days=30)).isoformat(),
            'lines': [
                {'description': 'コース料理・飲料（10%）', 'quantity': 1, 'unit': '式', 'unit_price': 44000, 'tax_rate': '10'},
                {'description': 'テイクアウト弁当（8%）', 'quantity': 10, 'unit': '個', 'unit_price': 1080, 'tax_rate': '8'},
            ],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        inv_id = resp.data['id']
        self.assertTrue(resp.data['invoice_number'].startswith(f'INV-{today:%Y%m}-'))
        self.assertEqual(int(resp.data['subtotal_10']), 44000)
        self.assertEqual(int(resp.data['tax_10']), 4000)
        self.assertEqual(int(resp.data['subtotal_8']), 10800)
        self.assertEqual(int(resp.data['tax_8']), 800)
        self.assertEqual(int(resp.data['total_amount']), 54800)

        # Mark issued, then backdate due_date -> overdue appears on Dashboard Radar
        iss = self.client.post(f'/api/billing/invoices/{inv_id}/mark_issued/')
        self.assertEqual(iss.status_code, 200)
        Invoice.objects.filter(pk=inv_id).update(due_date=today - timedelta(days=2))

        radar = self.client.get(f'/api/dashboard/radar/?branch={self.branch_a.id}')
        self.assertEqual(radar.status_code, 200)
        self.assertEqual(radar.data['overdueInvoicesCount'], 1)
        self.assertEqual(int(radar.data['overdueInvoicesAmount']), 54800)

        # Mark paid -> clears overdue & appears in accounting CSV
        paid = self.client.post(f'/api/billing/invoices/{inv_id}/mark_paid/', {'paid_date': today.isoformat()}, format='json')
        self.assertEqual(paid.status_code, 200)
        self.assertEqual(paid.data['status'], 'paid')

        csv_resp = self.client.get(f'/api/dashboard/accounting-export/?month={today:%Y-%m}&branch={self.branch_a.id}&software=freee')
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('売掛金回収', csv_resp.content.decode('utf-8-sig'))

        # Reconciliation endpoint works
        rec = self.client.get(f'/api/billing/invoices/reconciliation/?month={today:%Y-%m}&branch={self.branch_a.id}')
        self.assertEqual(rec.status_code, 200)
        self.assertEqual(int(rec.data['invoicedTotal']), 54800)
        if credit_pm:
            self.assertEqual(int(rec.data['dailyReportOnCreditTotal']), 55000)

        # Accountant can read invoices but cannot create/mutate
        self.login_as(self.accountant)
        self.assertEqual(self.client.get('/api/billing/invoices/').status_code, 200)
        self.assertEqual(self.client.post('/api/billing/customers/', {'name': '不正'}, format='json').status_code, 403)
