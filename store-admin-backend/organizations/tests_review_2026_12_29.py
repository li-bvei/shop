from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.db.models import Value
from django.db.models.functions import Concat
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User
from billing.models import CreditCustomer, Invoice, InvoiceLine
from branches.models import Branch
from dailyreports.models import DailyReport
from dashboard.models import MonthlyClosing, MonthlyExpense
from organizations.demo import DEMO_ORG_CODE
from organizations.demo_session import CLOSE_GRACE, IDLE_TIMEOUT, maybe_reset_demo_before_login
from organizations.management.commands.seed_customer_demo import reset_demo_tenant
from organizations.models import AuditLog, DemoSession, DemoState, Organization, OrganizationFeature
from organizations.throttling import RegistrationIpThrottle, RegistrationTotalThrottle
from paymentmethods.models import seed_default_payment_methods
from promotions.models import Campaign, CheckInRecord, Customer, Voucher
from purchasing.models import PurchaseRecord, Supplier, SupplierMonthlyPayment
from scheduling.models import SchedulePeriod
from staff.models import StaffMember
from wages.models import WageEmployeeResult, WageMonthlyClosing


def _auth_client(user: User) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _jwt_client(username: str, password: str) -> tuple[APIClient, dict]:
    client = APIClient()
    res = client.post('/api/token/', {'username': username, 'password': password}, format='json')
    assert res.status_code == 200, res.content
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {res.data["access"]}')
    return client, res.data


class ReviewFixesBackendTests(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(
            code='rev-org',
            name_zh='审查测试集团',
            name_ja='レビューテスト株式会社',
            hidden_features=[],
        )
        self.b1 = Branch.objects.create(id='rev-b1', organization=self.org, code='b1', name_zh='一店', name_ja='一号店')
        self.b2 = Branch.objects.create(id='rev-b2', organization=self.org, code='b2', name_zh='二店', name_ja='二号店')
        seed_default_payment_methods(self.b1)
        seed_default_payment_methods(self.b2)

        self.admin = User.objects.create_user(
            username='rev-admin', password='Password1234!', organization=self.org, role=User.Role.ADMIN,
        )
        self.branch_user = User.objects.create_user(
            username='rev-branch', password='Password1234!', organization=self.org,
            role=User.Role.BRANCH, branch=self.b1,
        )
        self.accountant = User.objects.create_user(
            username='rev-acct', password='Password1234!', organization=self.org, role=User.Role.ACCOUNTANT,
        )
        self.staff_member = StaffMember.objects.create(branch=self.b1, name='佐藤 花子', role='ホール')
        self.supplier = Supplier.objects.create(organization=self.org, name='大阪青果')
        self.customer = CreditCustomer.objects.create(organization=self.org, name='関西商事')

    # ---- B2: Month-end lock bypasses ---------------------------------------

    def test_b2_month_lock_blocks_date_move_payable_override_and_billing(self):
        MonthlyClosing.objects.create(branch=self.b1, month=date(2026, 11, 1), status=MonthlyClosing.Status.CLOSED)
        client = _auth_client(self.admin)

        # DailyReport in closed month cannot be moved to open month
        dr_closed = DailyReport.objects.create(branch=self.b1, date=date(2026, 11, 10), total_revenue=10000)
        res = client.patch(f'/api/daily-reports/{dr_closed.id}/', {'date': '2026-12-10'}, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

        # DailyReport in open month cannot be moved into closed month
        dr_open = DailyReport.objects.create(branch=self.b1, date=date(2026, 12, 10), total_revenue=10000)
        res = client.patch(f'/api/daily-reports/{dr_open.id}/', {'date': '2026-11-12'}, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

        # MonthlyExpense cannot move out of or into closed month
        fe_closed = MonthlyExpense.objects.create(
            branch=self.b1, month=date(2026, 11, 1), category='rent', name='家賃', amount=100000,
        )
        res = client.patch(f'/api/monthly-expenses/{fe_closed.id}/', {'month': '2026-12'}, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

        fe_open = MonthlyExpense.objects.create(
            branch=self.b1, month=date(2026, 12, 1), category='rent', name='家賃', amount=100000,
        )
        res = client.patch(f'/api/monthly-expenses/{fe_open.id}/', {'month': '2026-11'}, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

        # Supplier monthly payable override blocked in closed month
        res = client.patch(
            f'/api/suppliers/{self.supplier.id}/monthly-payable/?month=2026-11&branch={self.b1.id}',
            {'amount': 50000}, format='json',
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

        # Billing invoice create / mark_paid blocked in closed month
        res = client.post('/api/billing/invoices/', {
            'branch': self.b1.id,
            'customer': self.customer.id,
            'issue_date': '2026-11-20',
            'due_date': '2026-12-20',
            'lines': [{'description': '宴会', 'quantity': 1, 'unit_price': 10000, 'tax_rate': ''}],
        }, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

        # Create in open month, then try marking paid in closed month
        res = client.post('/api/billing/invoices/', {
            'branch': self.b1.id,
            'customer': self.customer.id,
            'issue_date': '2026-12-05',
            'due_date': '2026-12-31',
            'lines': [{'description': '宴会', 'quantity': 1, 'unit_price': 10000, 'tax_rate': ''}],
        }, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        inv_id = res.data['id']
        res = client.post(f'/api/billing/invoices/{inv_id}/mark_paid/', {'paid_date': '2026-11-28'}, format='json')
        self.assertEqual(res.status_code, 403)
        self.assertIn('month-closed', str(res.data))

    # ---- B3: Supplier payment status single source of truth ----------------

    def test_b3_supplier_payment_status_syncs_between_all_and_single_branch(self):
        PurchaseRecord.objects.create(
            branch=self.b1, supplier=self.supplier, date=date(2026, 12, 3),
            item_name='野菜', quantity=1, unit_price=10000,
        )
        PurchaseRecord.objects.create(
            branch=self.b2, supplier=self.supplier, date=date(2026, 12, 4),
            item_name='果物', quantity=1, unit_price=8000,
        )
        client = _auth_client(self.admin)

        # Mark paid in all-branches view -> both b1 and b2 see paid=True
        res = client.patch(
            f'/api/suppliers/{self.supplier.id}/payment-status/?month=2026-12',
            {'paid': True, 'paid_date': '2026-12-10'}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        b1_rows = client.get(f'/api/suppliers/?month=2026-12&branch={self.b1.id}').data
        b2_rows = client.get(f'/api/suppliers/?month=2026-12&branch={self.b2.id}').data
        self.assertTrue(b1_rows[0]['payment_status']['paid'])
        self.assertTrue(b2_rows[0]['payment_status']['paid'])

        # Unpay b2 only -> all-branches must immediately reflect paid=False
        client.patch(
            f'/api/suppliers/{self.supplier.id}/payment-status/?month=2026-12&branch={self.b2.id}',
            {'paid': False}, format='json',
        )
        all_rows = client.get('/api/suppliers/?month=2026-12').data
        self.assertFalse(all_rows[0]['payment_status']['paid'])
        checklist = client.get('/api/dashboard/monthly-checklist/?month=2026-12').data
        self.assertEqual(checklist['unpaidSuppliersCount'], 1)

        # Re-pay b2 -> all-branches derives paid=True
        client.patch(
            f'/api/suppliers/{self.supplier.id}/payment-status/?month=2026-12&branch={self.b2.id}',
            {'paid': True, 'paid_date': '2026-12-15'}, format='json',
        )
        all_rows = client.get('/api/suppliers/?month=2026-12').data
        self.assertTrue(all_rows[0]['payment_status']['paid'])

    # ---- A2: Optional module switches --------------------------------------

    def test_a2_default_wages_total_hidden_and_attendance_split(self):
        new_org = Organization.objects.create(code='fresh-org', name_zh='新店', name_ja='新店')
        self.assertIn('wages_total', new_org.hidden_features)

        # Hide wages_total and attendance on self.org (scheduling stays on)
        self.org.hidden_features = ['wages_total', 'attendance']
        self.org.save(update_fields=['hidden_features'])

        closing = WageMonthlyClosing.objects.create(
            branch=self.b1, month=date(2026, 12, 1), status=WageMonthlyClosing.Status.CONFIRMED,
        )
        WageEmployeeResult.objects.create(
            closing=closing, employee=self.staff_member, employment_type='hourly',
            attendance_days=10, total_minutes=4800, estimated_total=120000,
        )

        # Branch user requesting monthly analysis must not receive wagesTotal at all
        b_client = _auth_client(self.branch_user)
        m_res = b_client.get('/api/dashboard/monthly-analysis/?month=2026-12')
        self.assertEqual(m_res.status_code, 200)
        self.assertNotIn('wagesTotal', m_res.data)
        self.assertNotIn('estimatedOperatingProfitInclWages', m_res.data)

        # Accountant pack ZIP omits 04_wages_summary.csv when wages_total is hidden
        a_client = _auth_client(self.admin)
        z_res = a_client.get('/api/dashboard/accountant-pack/?month=2026-12')
        self.assertEqual(z_res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(z_res.content)) as zf:
            names = zf.namelist()
            self.assertFalse(any('wages' in n for n in names), names)

        # Disable attendance at platform layer while keeping scheduling enabled
        OrganizationFeature.objects.create(organization=self.org, feature='attendance', enabled=False)
        jwt_admin, _ = _jwt_client('rev-admin', 'Password1234!')
        self.assertEqual(jwt_admin.get('/api/shifts/').status_code, 200)
        att_res = jwt_admin.get('/api/actual-work-records/')
        self.assertEqual(att_res.status_code, 403)
        self.assertEqual(att_res.json().get('feature'), 'attendance')

    # ---- A3: Tax optional, blank default, never guessed, tax switch --------

    def test_a3_blank_tax_rates_and_company_tax_switch(self):
        client = _auth_client(self.admin)

        # Default blank tax rate on Supplier, PurchaseRecord, MonthlyExpense, InvoiceLine
        s_res = client.post('/api/suppliers/', {'name': '無税率仕入先'}, format='json')
        self.assertEqual(s_res.status_code, 201, s_res.content)
        self.assertEqual(s_res.data['default_tax_rate'], '')

        p_res = client.post('/api/purchases/', {
            'date': '2026-12-08', 'branch': self.b1.id, 'supplier': s_res.data['id'],
            'item_name': 'テスト食材', 'quantity': 2, 'unit_price': 1500,
        }, format='json')
        self.assertEqual(p_res.status_code, 201, p_res.content)
        self.assertEqual(p_res.data['tax_rate'], '')

        fe_res = client.post('/api/monthly-expenses/', {
            'branch': self.b1.id, 'month': '2026-12', 'category': 'rent',
            'name': '店舗家賃', 'amount': 50000,
        }, format='json')
        self.assertEqual(fe_res.status_code, 201, fe_res.content)
        self.assertEqual(fe_res.data['tax_rate'], '')

        inv_res = client.post('/api/billing/invoices/', {
            'branch': self.b1.id, 'customer': self.customer.id,
            'issue_date': '2026-12-08', 'due_date': '2026-12-31',
            'lines': [{'description': 'ケータリング', 'quantity': 1, 'unit_price': 20000, 'tax_rate': ''}],
        }, format='json')
        self.assertEqual(inv_res.status_code, 201, inv_res.content)
        self.assertEqual(inv_res.data['subtotal_10'], '0')
        self.assertEqual(inv_res.data['total_amount'], '20000')

        # Monthly analysis groups blank rates under 'unspecified', never guessing 8% or 10%
        ma = client.get('/api/dashboard/monthly-analysis/?month=2026-12').data
        by_rate = {row['taxRate']: row for row in ma['taxBreakdown']}
        self.assertIn('unspecified', by_rate)
        self.assertEqual(by_rate['unspecified']['purchasing'], '3000')
        self.assertEqual(by_rate['unspecified']['fixedExpenses'], '50000')
        self.assertEqual(by_rate['8']['purchasing'], '0')
        self.assertEqual(by_rate['10']['fixedExpenses'], '0')

        # Accounting CSV leaves tax column blank for blank-rate rows
        csv_res = client.get('/api/dashboard/accounting-export/?month=2026-12&software=freee&encoding=utf8')
        self.assertEqual(csv_res.status_code, 200)
        csv_text = csv_res.content.decode('utf-8-sig')
        self.assertIn('テスト食材', csv_text)
        for line in csv_text.splitlines():
            if 'テスト食材' in line or '店舗家賃' in line:
                cols = line.split(',')
                self.assertEqual(cols[6], '', f'Blank tax rate must not be guessed: {line}')

        # Turning company `tax` switch OFF hides taxBreakdown & missing-invoice checklist
        self.org.hidden_features = ['tax']
        self.org.save(update_fields=['hidden_features'])
        ma_off = client.get('/api/dashboard/monthly-analysis/?month=2026-12').data
        self.assertEqual(ma_off['taxBreakdown'], [])
        chk_off = client.get('/api/dashboard/monthly-checklist/?month=2026-12').data
        self.assertEqual(chk_off['suppliersMissingInvoiceCount'], 0)

    # ---- C2: CP932 lossy encoding header -----------------------------------

    def test_c2_cp932_lossy_header_detected(self):
        Supplier.objects.create(organization=self.org, name='简体中文测试供应商')
        PurchaseRecord.objects.create(
            branch=self.b1, supplier=Supplier.objects.get(name='简体中文测试供应商'),
            date=date(2026, 12, 9), item_name='葱姜蒜', quantity=1, unit_price=5000,
        )
        client = _auth_client(self.admin)
        res = client.get('/api/suppliers/zenginkyo/?month=2026-12&encoding=sjis')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get('X-Encoding-Lossy'), '1')

        res_utf8 = client.get('/api/suppliers/zenginkyo/?month=2026-12&encoding=utf8')
        self.assertEqual(res_utf8.status_code, 200)
        self.assertNotIn('X-Encoding-Lossy', res_utf8.headers)

    # ---- C3 & C4: Billing immutability, AuditLog & DB error translation ----

    def test_c3_c4_billing_guards_and_errors(self):
        client = _auth_client(self.admin)
        payload = {
            'branch': self.b1.id, 'customer': self.customer.id, 'invoice_number': 'INV-TEST-001',
            'issue_date': '2026-12-01', 'due_date': '2026-12-31',
            'lines': [{'description': '飲食代', 'quantity': 1, 'unit_price': 12000, 'tax_rate': '10'}],
        }
        r1 = client.post('/api/billing/invoices/', payload, format='json')
        self.assertEqual(r1.status_code, 201)
        inv_id = r1.data['id']
        self.assertTrue(AuditLog.objects.filter(organization=self.org, action='invoice.create').exists())

        # Duplicate invoice number -> 400 duplicate-invoice-number
        r_dup = client.post('/api/billing/invoices/', payload, format='json')
        self.assertEqual(r_dup.status_code, 400)
        self.assertIn('duplicate-invoice-number', str(r_dup.data))

        # Deleting customer referenced by invoice -> 400 customer-has-invoices
        r_del_cust = client.delete(f'/api/billing/customers/{self.customer.id}/')
        self.assertEqual(r_del_cust.status_code, 400)
        self.assertIn('customer-has-invoices', str(r_del_cust.data))

        # Issued/Paid invoice cannot be deleted; Paid invoice cannot be edited
        client.post(f'/api/billing/invoices/{inv_id}/mark_issued/')
        r_del_issued = client.delete(f'/api/billing/invoices/{inv_id}/')
        self.assertEqual(r_del_issued.status_code, 400)
        self.assertIn('only-draft-invoice-deletable', str(r_del_issued.data))

        client.post(f'/api/billing/invoices/{inv_id}/mark_paid/', {'paid_date': '2026-12-10'}, format='json')
        r_edit_paid = client.patch(f'/api/billing/invoices/{inv_id}/', {'subject': 'tampered'}, format='json')
        self.assertEqual(r_edit_paid.status_code, 400)
        self.assertIn('paid-invoice-immutable', str(r_edit_paid.data))

    # ---- C5 & C6: Read-only guard on custom views + accountant wages -------

    def test_c5_c6_readonly_guard_and_accountant_wages(self):
        closing = WageMonthlyClosing.objects.create(
            branch=self.b1, month=date(2026, 12, 1), status=WageMonthlyClosing.Status.CONFIRMED,
        )
        res_row = WageEmployeeResult.objects.create(
            closing=closing, employee=self.staff_member, employment_type='hourly',
            attendance_days=5, total_minutes=2400, estimated_total=60000,
        )

        # Accountant can read wages across org branches, cannot write anywhere
        acct_client = _auth_client(self.accountant)
        w_get = acct_client.get('/api/wage-monthly-closings/')
        self.assertEqual(w_get.status_code, 200)
        self.assertEqual(len(w_get.data), 1)
        w_res_get = acct_client.get('/api/wage-employee-results/')
        self.assertEqual(w_res_get.status_code, 200)
        self.assertEqual(len(w_res_get.data), 1)

        self.assertEqual(acct_client.patch(f'/api/wage-employee-results/{res_row.id}/', {'bonus_amount': 5000}, format='json').status_code, 403)
        self.assertEqual(acct_client.post('/api/schedule-periods/', {'branch': self.b1.id, 'month': '2026-12-01'}, format='json').status_code, 403)

        # Expired org admin cannot mutate organization, users, shifts, or wage lock
        self.org.subscription_status = Organization.SubscriptionStatus.READONLY_EXPIRED
        self.org.save(update_fields=['subscription_status'])
        exp_client = _auth_client(self.admin)
        self.assertEqual(exp_client.patch('/api/organization/', {'name_zh': '改名'}, format='json').status_code, 403)
        self.assertEqual(exp_client.post(f'/api/wage-monthly-closings/{closing.id}/lock/').status_code, 403)
        self.assertEqual(exp_client.post('/api/schedule-periods/', {'branch': self.b1.id, 'month': '2026-12-01'}, format='json').status_code, 403)
        # Self-service preference still allowed when expired
        self.assertEqual(exp_client.patch('/api/auth/preference/', {'locale': 'ja'}, format='json').status_code, 200)

    # ---- C10 & D6: Registration throttle & non-string input ----------------

    def test_c10_d6_registration_input_types_and_ip_throttle_isolation(self):
        client = APIClient()
        # Non-string values return clean 400, never 500
        res = client.post('/api/public/register/', {
            'store_name_zh': 12345,
            'contact_name': '测试',
            'contact_phone': '090-1234-5678',
            'requested_account': 'non_str_shop',
            'password': 'StrongPassword123!',
        }, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('must-be-string', str(res.data))

        # Exhaust IP throttle from IP A -> IP B must still be allowed (total quota untouched by blocked IP A)
        with patch.object(RegistrationIpThrottle, 'get_rate', return_value='1/hour'), \
             patch.object(RegistrationTotalThrottle, 'get_rate', return_value='2/hour'):
            cache.clear()
            base = {
                'store_name_ja': 'テスト店',
                'contact_name': '田中',
                'contact_phone': '090-0000-0001',
                'password': 'StrongPassword123!',
            }
            r1 = client.post('/api/public/register/', {**base, 'requested_account': 'ip_a_1'}, format='json', REMOTE_ADDR='10.0.0.1')
            self.assertEqual(r1.status_code, 201)
            # Spam 5 blocked requests from IP A
            for i in range(5):
                rb = client.post('/api/public/register/', {**base, 'requested_account': f'ip_a_spam_{i}'}, format='json', REMOTE_ADDR='10.0.0.1')
                self.assertEqual(rb.status_code, 429)
            # IP B must still succeed because IP A's blocked attempts did not burn global quota
            r2 = client.post('/api/public/register/', {**base, 'requested_account': 'ip_b_1'}, format='json', REMOTE_ADDR='10.0.0.2')
            self.assertEqual(r2.status_code, 201, r2.content)

    # ---- C11 & D5: Legacy token revocation, refresh guard & self pw change --

    def test_c11_d5_token_version_refresh_and_change_password(self):
        client, tokens = _jwt_client('rev-admin', 'Password1234!')

        # Craft a legacy token without `tv` claim (simulating pre-tv token)
        legacy_refresh = RefreshToken.for_user(self.admin)
        legacy_access = legacy_refresh.access_token
        self.assertNotIn('tv', legacy_access)
        legacy_client = APIClient()
        legacy_client.credentials(HTTP_AUTHORIZATION=f'Bearer {str(legacy_access)}')
        self.assertEqual(legacy_client.get('/api/auth/me/').status_code, 200)

        # Change password -> returns fresh access & refresh tokens
        ch = client.post('/api/auth/change-password/', {
            'old_password': 'Password1234!',
            'new_password': 'NewStrongPassword99!',
        }, format='json')
        self.assertEqual(ch.status_code, 200, ch.content)
        self.assertIn('access', ch.data)
        self.assertIn('refresh', ch.data)

        # Fresh token works immediately
        fresh_client = APIClient()
        fresh_client.credentials(HTTP_AUTHORIZATION=f'Bearer {ch.data["access"]}')
        self.assertEqual(fresh_client.get('/api/auth/me/').status_code, 200)

        # Legacy token (without tv) and old refresh token are BOTH rejected with 401
        self.assertEqual(legacy_client.get('/api/auth/me/').status_code, 401)
        ref_old = APIClient().post('/api/token/refresh/', {'refresh': tokens['refresh']}, format='json')
        self.assertEqual(ref_old.status_code, 401)
        ref_legacy = APIClient().post('/api/token/refresh/', {'refresh': str(legacy_refresh)}, format='json')
        self.assertEqual(ref_legacy.status_code, 401)


@override_settings(DEBUG=True)
class DemoAutoResetAndPurgeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.real_org = Organization.objects.create(code='real-shop', name_zh='真实门店', name_ja='実店舗')
        self.real_branch = Branch.objects.create(
            id='real-b1', organization=self.real_org, code='b1', name_zh='真实一店', name_ja='実店舗1',
        )
        reset_demo_tenant(months=1, quiet=True)
        DemoState.objects.update_or_create(
            key='default',
            defaults={'last_reset_at': timezone.now(), 'last_reset_date': timezone.localdate()},
        )
        DemoSession.objects.all().delete()

    def test_a1_purge_with_promotions_data_never_raises_protected_error(self):
        demo_org = Organization.objects.get(code=DEMO_ORG_CODE)
        demo_branch = demo_org.branches.first()
        campaign = Campaign.objects.create(branch=demo_branch, name='デモキャンペーン', status=Campaign.Status.ACTIVE)
        cust = Customer.objects.create(
            organization=demo_org, registered_campaign=campaign,
            phone='09011112222', name='テスト顧客', card_token='demo-card-token-12345',
        )
        CheckInRecord.objects.create(
            customer=cust, branch=demo_branch, campaign=campaign,
            checked_in_at=timezone.now(), local_date=timezone.localdate(),
        )
        Voucher.objects.create(
            customer=cust, campaign=campaign, branch=demo_branch,
            source=Voucher.Source.CHECKIN, reward_type='drink',
            redemption_code='DEMO1234', expires_at=timezone.now() + timedelta(days=7),
        )
        # Full reset must succeed without ProtectedError and keep real_org untouched
        reset_demo_tenant(months=1, quiet=True)
        self.assertTrue(Organization.objects.filter(code=DEMO_ORG_CODE).exists())
        self.assertTrue(Organization.objects.filter(code='real-shop').exists())
        self.assertFalse(Customer.objects.filter(card_token='demo-card-token-12345').exists())

    def test_a1_auto_reset_on_logout_and_concurrent_session_protection(self):
        anon = APIClient()
        # Visitor A enters demo
        r_a = anon.post('/api/public/demo-login/', {'role': 'admin'}, format='json')
        self.assertEqual(r_a.status_code, 200, r_a.content)
        client_a = APIClient()
        client_a.credentials(HTTP_AUTHORIZATION=f'Bearer {r_a.data["access"]}')

        # Visitor A adds a custom supplier in demo
        add_sup = client_a.post('/api/suppliers/', {'name': 'VISITOR_A_TMP_SUPPLIER'}, format='json')
        self.assertEqual(add_sup.status_code, 201, add_sup.content)

        # Visitor B enters while Visitor A is still active -> must NOT reset
        r_b = anon.post('/api/public/demo-login/', {'role': 'branch'}, format='json')
        self.assertEqual(r_b.status_code, 200)
        self.assertTrue(Supplier.objects.filter(name='VISITOR_A_TMP_SUPPLIER').exists())
        self.assertEqual(client_a.get('/api/auth/me/').status_code, 200)

        # Both Visitor A and Visitor B explicitly log out
        anon.post('/api/public/demo-leave/', {'explicit': True}, format='json', HTTP_AUTHORIZATION=f'Bearer {r_a.data["access"]}')
        anon.post('/api/public/demo-leave/', {'explicit': True}, format='json', HTTP_AUTHORIZATION=f'Bearer {r_b.data["access"]}')

        # Visitor A's token is immediately rejected with demo-session-expired
        me_after = client_a.get('/api/auth/me/')
        self.assertEqual(me_after.status_code, 401)
        self.assertIn('demo-session-expired', str(me_after.data))

        # Visitor C enters -> triggers auto-reset and wipes VISITOR_A_TMP_SUPPLIER
        r_c = anon.post('/api/public/demo-login/', {'role': 'admin'}, format='json')
        self.assertEqual(r_c.status_code, 200)
        self.assertFalse(Supplier.objects.filter(name='VISITOR_A_TMP_SUPPLIER').exists())

    def test_a1_pagehide_grace_window_and_date_rollover(self):
        anon = APIClient()
        r_a = anon.post('/api/public/demo-login/', {'role': 'admin'}, format='json')
        self.assertEqual(r_a.status_code, 200)
        client_a = APIClient()
        client_a.credentials(HTTP_AUTHORIZATION=f'Bearer {r_a.data["access"]}')

        # Simulate pagehide (reload): explicit=False sets closed_at=now
        anon.post('/api/public/demo-leave/', {'explicit': False}, format='json', HTTP_AUTHORIZATION=f'Bearer {r_a.data["access"]}')
        # Immediate reload request within 60s grace succeeds and clears closed_at
        self.assertEqual(client_a.get('/api/auth/me/').status_code, 200)
        self.assertIsNone(DemoSession.objects.first().closed_at)

        # Expire session past idle timeout + simulate date rollover
        past = timezone.now() - IDLE_TIMEOUT - timedelta(minutes=1)
        DemoSession.objects.all().update(last_active_at=past)
        DemoState.objects.filter(key='default').update(last_reset_date=timezone.localdate() - timedelta(days=1))
        self.assertTrue(maybe_reset_demo_before_login(months=1))
        self.assertEqual(DemoState.objects.get(key='default').last_reset_date, timezone.localdate())
        # Old idle session fails with 401 demo-session-expired
        self.assertEqual(client_a.get('/api/auth/me/').status_code, 401)


class ReviewFollowUpTests(TestCase):
    """Gaps found when the 2026-12-29 fixes were re-checked against real requests."""

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(code='rev2-org', name_zh='复核', name_ja='再確認', hidden_features=[])
        self.b1 = Branch.objects.create(id='rev2-b1', organization=self.org, code='b1', name_zh='一店', name_ja='一号店')
        self.b2 = Branch.objects.create(id='rev2-b2', organization=self.org, code='b2', name_zh='二店', name_ja='二号店')
        self.admin = User.objects.create_user(
            username='rev2-admin', password='Password1234!', organization=self.org, role=User.Role.ADMIN,
        )
        self.supplier = Supplier.objects.create(organization=self.org, name='大阪青果')
        self.customer = CreditCustomer.objects.create(organization=self.org, name='関西商事')
        self.client = _auth_client(self.admin)
        self.today = timezone.localdate()
        self.month = f'{self.today:%Y-%m}'
        self.last_month = self.today.replace(day=1) - timedelta(days=1)

    def _buy(self, branch, amount):
        PurchaseRecord.objects.create(
            branch=branch, supplier=self.supplier, date=self.today, item_name='野菜', quantity=1, unit_price=amount,
        )

    def _pay(self, paid, branch=None):
        suffix = f'&branch={branch.id}' if branch else ''
        res = self.client.patch(
            f'/api/suppliers/{self.supplier.id}/payment-status/?month={self.month}{suffix}', {'paid': paid}, format='json',
        )
        self.assertEqual(res.status_code, 200)

    def _transfer_rows(self, extra=''):
        res = self.client.get(f'/api/suppliers/zenginkyo/?month={self.month}&encoding=utf8{extra}')
        return [(r.split(',')[8], r.split(',')[-1]) for r in res.content.decode('utf-8-sig').strip().splitlines()[1:]]

    def test_transfer_csv_never_repeats_a_branch_that_already_paid(self):
        self._buy(self.b1, 10000)
        self._buy(self.b2, 8000)
        self.assertEqual(self._transfer_rows('&unpaid_only=1'), [('18000', '未払')])

        self._pay(True, self.b1)
        self.assertEqual(self._transfer_rows('&unpaid_only=1'), [('8000', '未払')])
        self.assertEqual(self._transfer_rows(), [('10000', '支払済'), ('8000', '未払')])
        checklist = self.client.get(f'/api/dashboard/monthly-checklist/?month={self.month}').data
        self.assertEqual(Decimal(checklist['unpaidSuppliersAmount']), 8000)
        radar = self.client.get('/api/dashboard/radar/').data
        self.assertEqual(Decimal(radar['unpaidSuppliersAmount']), 8000)
        row = self.client.get(f'/api/suppliers/?month={self.month}').data[0]
        self.assertFalse(row['payment_status']['paid'])
        self.assertEqual([bp['paid'] for bp in row['branch_payables']], [True, False])

        self._pay(True, self.b2)
        self.assertEqual(self._transfer_rows('&unpaid_only=1'), [])

    def test_paying_the_rest_keeps_the_date_of_a_branch_that_paid_earlier(self):
        self._buy(self.b1, 10000)
        self._buy(self.b2, 8000)
        url = f'/api/suppliers/{self.supplier.id}/payment-status/?month={self.month}'
        earlier = self.today - timedelta(days=3)
        self.client.patch(f'{url}&branch={self.b1.id}', {'paid': True, 'paid_date': str(earlier)}, format='json')
        self.client.patch(url, {'paid': True, 'paid_date': str(self.today)}, format='json')
        self.assertEqual(
            dict(SupplierMonthlyPayment.objects.filter(supplier=self.supplier, paid=True).values_list('branch_scope', 'paid_date')),
            {self.b1.id: earlier, self.b2.id: self.today},
        )
        # Undoing one branch leaves the other settled.
        self._pay(False, self.b2)
        row = self.client.get(f'/api/suppliers/?month={self.month}').data[0]
        self.assertFalse(row['payment_status']['paid'])
        self.assertEqual([bp['paid'] for bp in row['branch_payables']], [True, False])
        # Clearing the whole supplier clears every branch.
        self._pay(True)
        self._pay(False)
        self.assertFalse(SupplierMonthlyPayment.objects.filter(supplier=self.supplier, paid=True).exists())

    def test_unpaid_totals_use_the_manual_payable(self):
        self._buy(self.b1, 10000)
        self.client.patch(
            f'/api/suppliers/{self.supplier.id}/monthly-payable/?month={self.month}&branch={self.b1.id}',
            {'amount': 5000}, format='json',
        )
        checklist = self.client.get(f'/api/dashboard/monthly-checklist/?month={self.month}').data
        self.assertEqual(Decimal(checklist['unpaidSuppliersAmount']), 5000)
        self.assertEqual(self._transfer_rows('&unpaid_only=1'), [('5000', '未払')])

    def _invoice(self, **extra):
        res = self.client.post('/api/billing/invoices/', {
            'branch': self.b1.id, 'customer': self.customer.id,
            'issue_date': str(self.today), 'due_date': str(self.today + timedelta(days=30)),
            'lines': [{'description': '宴会', 'quantity': 1, 'unit_price': 1000}], **extra,
        }, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        return Invoice.objects.get(id=res.data['id'])

    def test_invoice_status_only_changes_through_its_own_actions(self):
        inv = self._invoice(status='paid', paid_date=str(self.today))
        self.assertEqual((inv.status, inv.paid_date), (Invoice.Status.DRAFT, None))
        url = f'/api/billing/invoices/{inv.id}/'
        self.client.patch(url, {'status': 'paid', 'paid_date': str(self.last_month)}, format='json')
        inv.refresh_from_db()
        self.assertEqual((inv.status, inv.paid_date), (Invoice.Status.DRAFT, None))

        # Issued -> draft -> delete used to free the number for reuse.
        self.client.post(f'{url}mark_issued/')
        self.client.patch(url, {'status': 'draft'}, format='json')
        self.assertEqual(self.client.delete(url).status_code, 400)
        self.assertTrue(Invoice.objects.filter(id=inv.id).exists())

        number = inv.invoice_number
        self.assertEqual(self.client.patch(url, {'invoice_number': ''}, format='json').status_code, 200)
        inv.refresh_from_db()
        self.assertEqual(inv.invoice_number, number)

    def test_closed_month_also_covers_invoice_branch_moves_and_recorded_payments(self):
        MonthlyClosing.objects.create(
            branch=self.b1, month=self.last_month.replace(day=1), status=MonthlyClosing.Status.CLOSED,
        )
        moved = self._invoice(branch=self.b2.id, issue_date=str(self.last_month))
        res = self.client.patch(f'/api/billing/invoices/{moved.id}/', {'branch': self.b1.id}, format='json')
        self.assertEqual(res.status_code, 403)

        paid = self._invoice()
        Invoice.objects.filter(id=paid.id).update(status=Invoice.Status.PAID, paid_date=self.last_month)
        for action, body in (('mark_issued', {}), ('mark_paid', {'paid_date': str(self.today)})):
            res = self.client.post(f'/api/billing/invoices/{paid.id}/{action}/', body, format='json')
            self.assertEqual(res.status_code, 403, action)

        # A payment received in an open month can be withdrawn, even when the
        # invoice itself was issued in a month closed since.
        ok = self._invoice()
        Invoice.objects.filter(id=ok.id).update(
            status=Invoice.Status.PAID, paid_date=self.today, issue_date=self.last_month,
        )
        res = self.client.post(f'/api/billing/invoices/{ok.id}/mark_issued/')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action='invoice.unpaid', target_id=str(ok.id)).exists())

    def test_failed_or_blocked_demo_reset_still_lets_the_visitor_in(self):
        reset_demo_tenant(months=1)
        Organization.objects.filter(code=DEMO_ORG_CODE).update(name_zh='访客改过')
        target = 'organizations.management.commands.seed_customer_demo.Command.seed_billing'
        with patch(target, side_effect=RuntimeError('boom')), self.assertLogs('organizations.demo_session', 'ERROR'):
            res = APIClient().post('/api/public/demo-login/', {'role': 'admin'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(Organization.objects.filter(code=DEMO_ORG_CODE, name_zh='访客改过').exists())

        DemoSession.objects.all().delete()
        with (
            patch('organizations.demo_session.demo_reset_lock') as lock,
            patch('organizations.management.commands.seed_customer_demo.reset_demo_tenant') as reset,
        ):
            lock.return_value.__enter__.return_value = False
            res = APIClient().post('/api/public/demo-login/', {'role': 'admin'}, format='json')
        self.assertEqual(res.status_code, 200)
        reset.assert_not_called()

    def test_seeding_over_demo_data_from_an_older_version_does_not_double_it(self):
        call_command('seed_customer_demo', months=1, confirm=True, stdout=io.StringIO())
        demo = Organization.objects.get(code=DEMO_ORG_CODE)
        suppliers = Supplier.objects.filter(organization=demo).count()
        staff = StaffMember.objects.filter(branch__organization=demo).count()
        # What production has today: demo rows under other names, and no DemoState.
        Supplier.objects.filter(organization=demo).update(name=Concat(Value('旧'), 'name'))
        StaffMember.objects.filter(branch__organization=demo).update(name=Concat(Value('旧'), 'name'))
        DemoState.objects.all().delete()

        call_command('seed_customer_demo', months=1, confirm=True, stdout=io.StringIO())
        demo = Organization.objects.get(code=DEMO_ORG_CODE)
        self.assertEqual(Supplier.objects.filter(organization=demo).count(), suppliers)
        self.assertEqual(StaffMember.objects.filter(branch__organization=demo).count(), staff)
