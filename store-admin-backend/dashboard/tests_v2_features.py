import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from common.features import invalidate_org_features_cache
from common.test_utils import ApiTestCase, TEST_PASSWORD
from dailyreports.models import DailyReport, DailyReportHistory
from dashboard.models import MonthlyExpense
from organizations.models import AuditLog, Organization
from purchasing.models import PurchaseRecord, Supplier


class V2BookkeepingAndAccountantTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        invalidate_org_features_cache()
        self.accountant = User.objects.create_user(
            username='zeirishi_tanaka',
            password=TEST_PASSWORD,
            role=User.Role.ACCOUNTANT,
            organization=self.org,
            branch=None,
        )
        self.supplier_no_inv = Supplier.objects.create(
            organization=self.org, name='無番号卸売', invoice_number='',
        )
        self.supplier_with_inv = Supplier.objects.create(
            organization=self.org, name='適格青果', invoice_number='T1111222233334',
            bank_name='みずほ銀行', branch_name='渋谷支店', account_type='普通',
            account_number='1234567', account_holder_furigana='テキカクセイカ',
        )

    def test_health_endpoint(self):
        resp = APIClient().get('/api/health/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['status'], 'ok')

    def test_accountant_role_can_read_and_export_but_cannot_mutate(self):
        DailyReport.objects.create(
            branch=self.branch_a, date=date(2026, 5, 10), total_revenue=80000, total_customers=30,
            note='晴れ・連休最終日',
            expenses=[{'itemName': '雑費テスト', 'amount': 1500, 'purpose': ''}],
        )
        PurchaseRecord.objects.create(
            branch=self.branch_a, date=date(2026, 5, 11), supplier=self.supplier_no_inv,
            item_name='キャベツ', quantity=5, unit_price=400,
        )

        self.login_as(self.accountant)
        # Can read all org data & download exports
        self.assertEqual(self.client.get('/api/dashboard/summary/').status_code, 200)
        self.assertEqual(self.client.get('/api/dashboard/monthly-analysis/?month=2026-05').status_code, 200)
        self.assertEqual(self.client.get('/api/dashboard/monthly-checklist/?month=2026-05').status_code, 200)
        self.assertEqual(self.client.get('/api/dashboard/accounting-export/?month=2026-05&software=freee').status_code, 200)

        pack = self.client.get('/api/dashboard/accountant-pack/?month=2026-05&software=freee')
        self.assertEqual(pack.status_code, 200)
        zf = zipfile.ZipFile(io.BytesIO(pack.content))
        names = set(zf.namelist())
        self.assertIn('01_journal_freee_2026-05.csv', names)
        self.assertIn('02_pnl_summary_2026-05.csv', names)
        self.assertIn('03_suppliers_payables_2026-05.csv', names)

        # Blocked on ALL business writes
        for url, payload in (
            ('/api/daily-reports/', {'branch': self.branch_a.id, 'date': '2026-05-12', 'total_revenue': 1000}),
            ('/api/monthly-expenses/', {'branch': self.branch_a.id, 'month': '2026-05', 'category': 'rent', 'name': '家賃', 'amount': 100000}),
            ('/api/suppliers/', {'name': '不正追加'}),
        ):
            r = self.client.post(url, payload, format='json')
            self.assertEqual(r.status_code, 403, f'{url} -> {r.status_code} {r.data}')
            self.assertIn('accountant-read-only', str(r.data))

        # Allowed to update own UI preference
        pref = self.client.patch('/api/auth/preference/', {'locale': 'ja'}, format='json')
        self.assertEqual(pref.status_code, 200)

    def test_monthly_closing_locks_writes_and_records_audit_log(self):
        self.login_as(self.admin)

        # Close 2026-06 for branch_a
        close_resp = self.client.post('/api/dashboard/monthly-closing/', {
            'month': '2026-06',
            'branch': self.branch_a.id,
            'action': 'close',
            'accountant_note': '6月分確認済み。冷蔵庫修理は修繕費計上。',
        }, format='json')
        self.assertEqual(close_resp.status_code, 200, close_resp.data)
        self.assertTrue(close_resp.data['allClosed'])

        # DailyReport / PurchaseRecord / MonthlyExpense writes in 2026-06 are blocked
        r_dr = self.client.post('/api/daily-reports/', {
            'branch': self.branch_a.id, 'date': '2026-06-15', 'total_revenue': 50000,
        }, format='json')
        self.assertEqual(r_dr.status_code, 403)
        self.assertIn('month-closed', str(r_dr.data))

        r_pur = self.client.post('/api/purchases/', {
            'branch': self.branch_a.id, 'date': '2026-06-15', 'supplier': self.supplier_with_inv.id,
            'item_name': '人参', 'quantity': 2, 'unit_price': 300,
        }, format='json')
        self.assertEqual(r_pur.status_code, 403)
        self.assertIn('month-closed', str(r_pur.data))

        r_fe = self.client.post('/api/monthly-expenses/', {
            'branch': self.branch_a.id, 'month': '2026-06', 'category': 'rent', 'name': '家賃', 'amount': 200000,
        }, format='json')
        self.assertEqual(r_fe.status_code, 403)
        self.assertIn('month-closed', str(r_fe.data))

        # Reopening without reason fails
        bad_reopen = self.client.post('/api/dashboard/monthly-closing/', {
            'month': '2026-06', 'branch': self.branch_a.id, 'action': 'reopen', 'reason': '',
        }, format='json')
        self.assertEqual(bad_reopen.status_code, 400)

        # Reopening with reason unlocks writes and writes audit log
        ok_reopen = self.client.post('/api/dashboard/monthly-closing/', {
            'month': '2026-06', 'branch': self.branch_a.id, 'action': 'reopen', 'reason': '領収書1件追加',
        }, format='json')
        self.assertEqual(ok_reopen.status_code, 200)
        self.assertFalse(ok_reopen.data['anyClosed'])

        r_dr2 = self.client.post('/api/daily-reports/', {
            'branch': self.branch_a.id, 'date': '2026-06-15', 'total_revenue': 50000, 'note': '追記',
        }, format='json')
        self.assertEqual(r_dr2.status_code, 201)
        # Atomic server-side history snapshot created automatically
        self.assertEqual(DailyReportHistory.objects.filter(branch=self.branch_a, date=date(2026, 6, 15)).count(), 1)

        logs = self.client.get('/api/audit-logs/')
        self.assertEqual(logs.status_code, 200)
        actions = [entry['action'] for entry in logs.data]
        self.assertIn('month.close', actions)
        self.assertIn('month.reopen', actions)

    def test_two_layer_modular_selection_and_subscription_readonly_expiry(self):
        # Hide `promotions` from tenant's own Settings while platform still entitles it
        self.login_as(self.admin)
        patch_org = self.client.patch('/api/organization/', {'hidden_features': ['promotions']}, format='json')
        self.assertEqual(patch_org.status_code, 200)

        me = self.client.get('/api/auth/me/')
        self.assertNotIn('promotions', me.data['enabledFeatures'])
        self.assertIn('promotions', me.data['entitledFeatures'])

        # Expire subscription -> reads & exports still work, writes return 403 subscription-readonly
        self.org.subscription_status = Organization.SubscriptionStatus.TRIAL
        self.org.expires_at = timezone.localdate() - timedelta(days=1)
        self.org.save(update_fields=['subscription_status', 'expires_at'])

        self.assertEqual(self.client.get('/api/dashboard/summary/').status_code, 200)
        full_zip = self.client.get('/api/dashboard/tenant-export/')
        self.assertEqual(full_zip.status_code, 200)
        self.assertIn('daily_reports.csv', zipfile.ZipFile(io.BytesIO(full_zip.content)).namelist())

        blocked_write = self.client.post('/api/suppliers/', {'name': '期限切れ後'}, format='json')
        self.assertEqual(blocked_write.status_code, 403)
        self.assertIn('subscription-readonly', str(blocked_write.data))

    def test_password_change_revokes_existing_jwt_token(self):
        client = APIClient()
        tok = client.post('/api/token/', {'username': self.admin.username, 'password': TEST_PASSWORD}, format='json')
        self.assertEqual(tok.status_code, 200)
        old_access = tok.data['access']

        client.credentials(HTTP_AUTHORIZATION=f'Bearer {old_access}')
        self.assertEqual(client.get('/api/auth/me/').status_code, 200)

        chg = client.post('/api/auth/change-password/', {
            'old_password': TEST_PASSWORD, 'new_password': 'BrandNewStrongPassword!99',
        }, format='json')
        self.assertEqual(chg.status_code, 200)

        # Old token must be rejected immediately
        self.assertEqual(client.get('/api/auth/me/').status_code, 401)

    def test_radar_zenginkyo_and_bulk_imports(self):
        today = timezone.localdate()
        self.branch_a.monthly_revenue_target = Decimal('1000000')
        self.branch_a.purchasing_ratio_alert_pct = Decimal('30.0')
        self.branch_a.save()

        PurchaseRecord.objects.create(
            branch=self.branch_a, date=today, supplier=self.supplier_with_inv,
            item_name='鶏肉', quantity=10, unit_price=1000,
        )

        self.login_as(self.admin)
        radar = self.client.get(f'/api/dashboard/radar/?branch={self.branch_a.id}')
        self.assertEqual(radar.status_code, 200)
        self.assertEqual(radar.data['unpaidSuppliersCount'], 1)
        self.assertEqual(radar.data['monthlyRevenueTarget'], '1000000')

        zen = self.client.get(f'/api/suppliers/zenginkyo/?month={today:%Y-%m}&branch={self.branch_a.id}&unpaid_only=1')
        self.assertEqual(zen.status_code, 200)
        decoded = zen.content.decode('cp932')
        self.assertIn('適格青果', decoded)
        self.assertIn('10000', decoded)

        # Bulk supplier import preview + commit
        imp_prev = self.client.post('/api/suppliers/bulk_import/', {
            'rows': [{'name': '一括業者A', 'invoice_number': 'T2222333344445'}],
            'confirm': False,
        }, format='json')
        self.assertEqual(imp_prev.status_code, 200)
        self.assertEqual(imp_prev.data['readyCount'], 1)

        imp_ok = self.client.post('/api/suppliers/bulk_import/', {
            'rows': [{'name': '一括業者A', 'invoice_number': 'T2222333344445'}],
            'confirm': True,
        }, format='json')
        self.assertEqual(imp_ok.status_code, 200)
        self.assertEqual(imp_ok.data['importedCount'], 1)

        # Bulk product import preview + commit
        prod_ok = self.client.post('/api/products/bulk_import/', {
            'rows': [{'name': '一括商品A', 'jan_code': '4900000000001', 'selling_price': 500}],
            'confirm': True,
        }, format='json')
        self.assertEqual(prod_ok.status_code, 200)
        self.assertEqual(prod_ok.data['importedCount'], 1)
