from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User, UserPreference
from branches.models import Branch
from common.features import enabled_features_for_org
from dailyreports.models import CashRegisterDefaults
from organizations.models import Organization, RegistrationRequest
from paymentmethods.models import PaymentMethodDef


class SelfRegistrationAndApprovalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.default_org = Organization.objects.create(
            code='existing', name_zh='旧企业', name_ja='既存企業',
        )
        self.superuser = User.objects.create_superuser(
            username='platform_op', password='SuperPassword!2026',
            organization=self.default_org, role=User.Role.ADMIN,
        )
        self.org_admin = User.objects.create_user(
            username='existing_admin', password='AdminPassword!2026',
            organization=self.default_org, role=User.Role.ADMIN,
        )
        self.public_client = APIClient()
        self.super_client = APIClient()
        self.super_client.force_authenticate(user=self.superuser)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.org_admin)

    def _valid_payload(self, **overrides):
        base = {
            'store_name_ja': 'カフェ桜',
            'store_name_zh': '',
            'branch_name_ja': '渋谷本店',
            'business_type': 'restaurant',
            'contact_name': '山田 太郎',
            'contact_phone': '090-1234-5678',
            'contact_email': 'taro@example.com',
            'requested_account': 'sakura_owner',
            'password': 'StrongPassword!2026',
            'locale': 'ja',
            'note': 'ランチとディナー営業のカフェです',
        }
        base.update(overrides)
        return base

    def test_public_registration_mirrors_single_language_and_hashes_password(self):
        res = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['status'], 'pending')
        self.assertEqual(res.data['store_name_ja'], 'カフェ桜')
        self.assertEqual(res.data['store_name_zh'], 'カフェ桜')
        self.assertNotIn('password_hash', res.data)

        req = RegistrationRequest.objects.get(id=res.data['id'])
        self.assertEqual(req.branch_name_zh, '渋谷本店')
        self.assertNotEqual(req.password_hash, 'StrongPassword!2026')
        self.assertTrue(req.password_hash.startswith('pbkdf2_'))

    def test_public_registration_validation_errors(self):
        # Missing store name
        res = self.public_client.post(
            '/api/public/register/',
            self._valid_payload(store_name_ja='', store_name_zh=''),
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('store-name-required', str(res.data))

        # Missing both phone and email
        res = self.public_client.post(
            '/api/public/register/',
            self._valid_payload(contact_phone='', contact_email=''),
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('contact-required', str(res.data))

        # Invalid email
        res = self.public_client.post(
            '/api/public/register/',
            self._valid_payload(contact_email='not-an-email'),
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('invalid-email', str(res.data))

        # Weak password rejected by Django AUTH_PASSWORD_VALIDATORS
        res = self.public_client.post(
            '/api/public/register/',
            self._valid_payload(password='12345'),
            format='json',
        )
        self.assertEqual(res.status_code, 400)

        # Existing user account rejected
        res = self.public_client.post(
            '/api/public/register/',
            self._valid_payload(requested_account='existing_admin'),
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn('account-exists', str(res.data))

    def test_duplicate_pending_account_rejected_but_rejected_can_reapply(self):
        first = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        self.assertEqual(first.status_code, 201)

        dup = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        self.assertEqual(dup.status_code, 400)
        self.assertIn('account-pending', str(dup.data))

        # Superuser rejects it
        rej = self.super_client.post(
            f"/api/platform/registrations/{first.data['id']}/reject/",
            {'review_note': '情報不足'},
            format='json',
        )
        self.assertEqual(rej.status_code, 200)
        self.assertEqual(rej.data['status'], 'rejected')

        # Re-submitting with the same account is now allowed
        reapply = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        self.assertEqual(reapply.status_code, 201)

    def test_login_reports_pending_or_rejected_only_when_password_matches(self):
        created = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        self.assertEqual(created.status_code, 201)

        # Wrong password must NOT reveal pending status
        wrong_pw = self.public_client.post(
            '/api/token/', {'username': 'sakura_owner', 'password': 'WrongPassword!999'}, format='json',
        )
        self.assertEqual(wrong_pw.status_code, 401)
        self.assertNotIn('registration-pending', str(wrong_pw.data))

        # Matching password tells the applicant their request is still pending
        right_pw = self.public_client.post(
            '/api/token/', {'username': 'sakura_owner', 'password': 'StrongPassword!2026'}, format='json',
        )
        self.assertEqual(right_pw.status_code, 401)
        self.assertIn('registration-pending', str(right_pw.data))

        # After rejection, matching password reports registration-rejected
        self.super_client.post(f"/api/platform/registrations/{created.data['id']}/reject/", {}, format='json')
        after_rej = self.public_client.post(
            '/api/token/', {'username': 'sakura_owner', 'password': 'StrongPassword!2026'}, format='json',
        )
        self.assertEqual(after_rej.status_code, 401)
        self.assertIn('registration-rejected', str(after_rej.data))

    def test_non_superuser_cannot_access_platform_registrations(self):
        created = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        reg_id = created.data['id']

        self.assertEqual(self.admin_client.get('/api/platform/registrations/').status_code, 403)
        self.assertEqual(self.admin_client.post(f'/api/platform/registrations/{reg_id}/approve/').status_code, 403)
        self.assertEqual(self.admin_client.post(f'/api/platform/registrations/{reg_id}/reject/').status_code, 403)

    def test_approve_provisions_clean_external_tenant_and_allows_immediate_login(self):
        created = self.public_client.post('/api/public/register/', self._valid_payload(), format='json')
        reg_id = created.data['id']

        overview = self.super_client.get('/api/platform/overview/')
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.data['totals']['pending_registrations'], 1)

        approve = self.super_client.post(
            f'/api/platform/registrations/{reg_id}/approve/',
            {
                'features': {'promotions': False, 'inventory': False},
                'review_note': 'OK',
            },
            format='json',
        )
        self.assertEqual(approve.status_code, 200, approve.data)
        self.assertEqual(approve.data['registration']['status'], 'approved')
        org_id = approve.data['organization']['id']
        org = Organization.objects.get(id=org_id)
        self.assertEqual(org.business_type, Organization.BusinessType.RESTAURANT)

        # Double approval is blocked
        again = self.super_client.post(f'/api/platform/registrations/{reg_id}/approve/', {}, format='json')
        self.assertEqual(again.status_code, 400)
        self.assertIn('registration-already-reviewed', str(again.data))

        # Clean universal payment methods (no osakaCoupon / wechat) & 0 default float target
        branch = Branch.objects.get(organization=org)
        method_codes = set(PaymentMethodDef.objects.filter(branch=branch).values_list('code', flat=True))
        self.assertIn('cash', method_codes)
        self.assertIn('creditCard', method_codes)
        self.assertIn('paypay', method_codes)
        self.assertNotIn('osakaCoupon', method_codes)
        self.assertNotIn('wechat', method_codes)

        reg_defaults = CashRegisterDefaults.objects.get(branch=branch)
        self.assertEqual(reg_defaults.expected_total, 0)

        # Feature gates applied
        enabled = enabled_features_for_org(org.id)
        self.assertNotIn('promotions', enabled)
        self.assertNotIn('inventory', enabled)
        self.assertIn('purchasing', enabled)

        # Newly approved owner can immediately log in with their registered password
        login_res = self.public_client.post(
            '/api/token/', {'username': 'sakura_owner', 'password': 'StrongPassword!2026'}, format='json',
        )
        self.assertEqual(login_res.status_code, 200, login_res.data)
        token = login_res.data['access']

        owner_client = APIClient()
        owner_client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        me = owner_client.get('/api/auth/me/')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data['role'], 'admin')
        self.assertNotIn('promotions', me.data['enabledFeatures'])

        # Locale preference initialized from registration
        owner_user = User.objects.get(username='sakura_owner')
        self.assertEqual(UserPreference.objects.get(user=owner_user).locale, 'ja')

        # Adding a second branch under this tenant also gets clean defaults
        second_branch_res = owner_client.post(
            '/api/branches/',
            {'id': f'{org.code}-b2', 'name_zh': '新宿店', 'name_ja': '新宿店'},
            format='json',
        )
        self.assertEqual(second_branch_res.status_code, 201, second_branch_res.data)
        second_branch = Branch.objects.get(id=second_branch_res.data['id'])
        second_codes = set(PaymentMethodDef.objects.filter(branch=second_branch).values_list('code', flat=True))
        self.assertNotIn('osakaCoupon', second_codes)
        self.assertEqual(CashRegisterDefaults.objects.get(branch=second_branch).expected_total, 0)
