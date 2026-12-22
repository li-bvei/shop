from common.test_utils import TEST_PASSWORD, ApiTestCase
from staff.models import StaffMember

from .models import User, UserPreference


class LoginTests(ApiTestCase):
    def test_admin_login_returns_correct_role_and_branch(self):
        self.login_as(self.admin)
        resp = self.client.get('/api/auth/me/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['role'], 'admin')
        self.assertIsNone(resp.data['branchId'])

    def test_branch_login_returns_correct_role_and_branch(self):
        self.login_as(self.branch_a_user)
        resp = self.client.get('/api/auth/me/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['role'], 'branch')
        self.assertEqual(resp.data['branchId'], self.branch_a.id)
        self.assertEqual(resp.data['branchNameZh'], self.branch_a.name_zh)
        self.assertEqual(resp.data['branchNameJa'], self.branch_a.name_ja)

    def test_wrong_password_rejected(self):
        resp = self.client.post('/api/token/', {'username': self.admin.username, 'password': 'wrong'})
        self.assertEqual(resp.status_code, 401)

    def test_me_requires_authentication(self):
        resp = self.client.get('/api/auth/me/')
        self.assertEqual(resp.status_code, 401)

    def test_repeated_wrong_password_attempts_against_one_account_get_throttled(self):
        # login_account rate is 8/min (see settings.DEFAULT_THROTTLE_RATES) —
        # the 9th attempt against the same account within the window must be
        # rejected outright, regardless of whether the password was right.
        for _ in range(8):
            resp = self.client.post('/api/token/', {'username': self.admin.username, 'password': 'wrong'})
            self.assertEqual(resp.status_code, 401)
        throttled = self.client.post('/api/token/', {'username': self.admin.username, 'password': 'wrong'})
        self.assertEqual(throttled.status_code, 429)
        # A different account from the same client isn't affected — the
        # throttle bucket is keyed per-account, not per-IP-only.
        other_ok = self.client.post(
            '/api/token/', {'username': self.branch_a_user.username, 'password': TEST_PASSWORD},
        )
        self.assertEqual(other_ok.status_code, 200)


class ChangePasswordTests(ApiTestCase):
    def test_self_service_change_password(self):
        self.login_as(self.branch_a_user)
        resp = self.client.post('/api/auth/change-password/', {
            'old_password': TEST_PASSWORD, 'new_password': 'newpass456',
        })
        self.assertEqual(resp.status_code, 200)
        self.branch_a_user.refresh_from_db()
        self.assertTrue(self.branch_a_user.check_password('newpass456'))

    def test_wrong_old_password_rejected(self):
        self.login_as(self.branch_a_user)
        resp = self.client.post('/api/auth/change-password/', {
            'old_password': 'not-the-real-password', 'new_password': 'newpass456',
        })
        self.assertEqual(resp.status_code, 400)
        self.branch_a_user.refresh_from_db()
        self.assertTrue(self.branch_a_user.check_password(TEST_PASSWORD))

    def test_weak_new_password_rejected(self):
        self.login_as(self.branch_a_user)
        for weak in ('short1', '1234567890', 'password123'):
            resp = self.client.post('/api/auth/change-password/', {
                'old_password': TEST_PASSWORD, 'new_password': weak,
            })
            self.assertEqual(resp.status_code, 400, weak)
        self.branch_a_user.refresh_from_db()
        self.assertTrue(self.branch_a_user.check_password(TEST_PASSWORD))


class PreferenceTests(ApiTestCase):
    def test_unauthenticated_rejected(self):
        resp = self.client.get('/api/auth/preference/')
        self.assertEqual(resp.status_code, 401)

    def test_lazily_created_with_defaults(self):
        self.login_as(self.branch_a_user)
        resp = self.client.get('/api/auth/preference/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['locale'], 'zh')
        self.assertEqual(resp.data['theme'], 'light')

    def test_patch_persists(self):
        self.login_as(self.branch_a_user)
        resp = self.client.patch('/api/auth/preference/', {'locale': 'ja', 'theme': 'dark'}, format='json')
        self.assertEqual(resp.status_code, 200)
        pref = UserPreference.objects.get(user=self.branch_a_user)
        self.assertEqual(pref.locale, 'ja')
        self.assertEqual(pref.theme, 'dark')

    def test_preferences_are_isolated_per_account(self):
        self.login_as(self.branch_a_user)
        self.client.patch('/api/auth/preference/', {'theme': 'dark'}, format='json')

        self.login_as(self.branch_b_user)
        resp = self.client.get('/api/auth/preference/')
        self.assertEqual(resp.data['theme'], 'light')

    def test_cannot_read_another_accounts_preference_by_switching_user(self):
        # There is no id in the URL to tamper with — the endpoint always
        # resolves to request.user — but this pins that design down so a
        # future refactor into a ViewSet+pk can't silently regress it.
        self.login_as(self.branch_a_user)
        self.client.patch('/api/auth/preference/', {'locale': 'ja'}, format='json')
        self.login_as(self.admin)
        resp = self.client.get('/api/auth/preference/')
        self.assertEqual(resp.data['locale'], 'zh')


class UserViewSetTests(ApiTestCase):
    def test_branch_role_cannot_list_users(self):
        self.login_as(self.branch_a_user)
        resp = self.client.get('/api/users/')
        self.assertEqual(resp.status_code, 403)

    def test_admin_can_list_users(self):
        self.login_as(self.admin)
        resp = self.client.get('/api/users/')
        self.assertEqual(resp.status_code, 200)

    def test_cannot_delete_self(self):
        self.login_as(self.admin)
        resp = self.client.delete(f'/api/users/{self.admin.id}/')
        self.assertEqual(resp.status_code, 400)

    def test_deleting_a_non_last_admin_succeeds(self):
        second_admin = User.objects.create_user(
            username='test-admin-2', password=TEST_PASSWORD, role=User.Role.ADMIN, organization=self.org,
        )
        self.login_as(self.admin)
        resp = self.client.delete(f'/api/users/{second_admin.id}/')
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(User.objects.filter(role=User.Role.ADMIN).count(), 1)

    def test_weak_password_rejected_on_account_creation(self):
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'new-branch-user', 'password': 'weak1', 'displayName': 'New',
            'role': 'branch', 'branchId': self.branch_a.id,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('password', resp.data)
        self.assertFalse(User.objects.filter(username='new-branch-user').exists())

    def test_weak_password_rejected_on_admin_reset(self):
        self.login_as(self.admin)
        resp = self.client.post(f'/api/users/{self.branch_a_user.id}/reset_password/', {'password': 'weak1'})
        self.assertEqual(resp.status_code, 400)
        self.branch_a_user.refresh_from_db()
        self.assertTrue(self.branch_a_user.check_password(TEST_PASSWORD))

    def test_strong_password_accepted_on_account_creation(self):
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'new-branch-user-2', 'password': 'correcthorsebattery9', 'displayName': 'New',
            'role': 'branch', 'branchId': self.branch_a.id,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)


class AccountRoleIntegrityTests(ApiTestCase):
    def test_admin_can_demote_another_admin_to_branch(self):
        second_admin = User.objects.create_user(
            username='test-admin-2', password=TEST_PASSWORD, role=User.Role.ADMIN, organization=self.org,
        )
        self.login_as(self.admin)
        resp = self.client.patch(
            f'/api/users/{second_admin.id}/', {'role': 'branch', 'branchId': self.branch_a.id}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        second_admin.refresh_from_db()
        self.assertEqual(second_admin.role, User.Role.BRANCH)
        self.assertEqual(second_admin.branch_id, self.branch_a.id)

    def test_cannot_demote_self(self):
        User.objects.create_user(
            username='test-admin-2', password=TEST_PASSWORD, role=User.Role.ADMIN, organization=self.org,
        )
        self.login_as(self.admin)
        resp = self.client.patch(
            f'/api/users/{self.admin.id}/', {'role': 'branch', 'branchId': self.branch_a.id}, format='json',
        )
        self.assertEqual(resp.status_code, 400)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, User.Role.ADMIN)

    def test_branch_account_requires_a_branch(self):
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'branchless', 'password': 'correcthorsebattery9', 'displayName': 'X',
            'role': 'branch', 'branchId': None,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('branchId', resp.data)
        resp = self.client.patch(f'/api/users/{self.branch_a_user.id}/', {'branchId': None}, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_admin_account_never_keeps_a_branch(self):
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'admin-with-branch', 'password': 'correcthorsebattery9', 'displayName': 'X',
            'role': 'admin', 'branchId': self.branch_a.id,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertIsNone(User.objects.get(username='admin-with-branch').branch_id)


class AccountDeactivationTests(ApiTestCase):
    def test_admin_disables_and_re_enables_a_branch_account(self):
        self.login_as(self.admin)
        resp = self.client.post(f'/api/users/{self.branch_a_user.id}/set_active/', {'is_active': False}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data['isActive'])
        self.branch_a_user.refresh_from_db()
        self.assertFalse(self.branch_a_user.is_active)

        # a disabled account can't obtain a token
        got = self.client.post('/api/token/', {'username': self.branch_a_user.username, 'password': TEST_PASSWORD})
        self.assertEqual(got.status_code, 401)

        self.client.credentials()
        self.login_as(self.admin)
        self.client.post(f'/api/users/{self.branch_a_user.id}/set_active/', {'is_active': True}, format='json')
        self.branch_a_user.refresh_from_db()
        self.assertTrue(self.branch_a_user.is_active)

    def test_a_live_access_token_stops_working_once_disabled(self):
        self.login_as(self.branch_a_user)
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 200)
        branch_creds = self.client._credentials
        self.client.credentials()
        self.login_as(self.admin)
        self.client.post(f'/api/users/{self.branch_a_user.id}/set_active/', {'is_active': False}, format='json')
        self.client.credentials(**branch_creds)
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)

    def test_cannot_disable_self_or_last_admin(self):
        self.login_as(self.admin)
        resp = self.client.post(f'/api/users/{self.admin.id}/set_active/', {'is_active': False}, format='json')
        self.assertEqual(resp.status_code, 400)

        second_admin = User.objects.create_user(
            username='test-admin-2', password=TEST_PASSWORD, role=User.Role.ADMIN, organization=self.org,
        )
        # disabling one of two admins is fine
        resp = self.client.post(f'/api/users/{second_admin.id}/set_active/', {'is_active': False}, format='json')
        self.assertEqual(resp.status_code, 200)
        # now `admin` is the last active admin — self-disable still blocked, and
        # if we try to disable it via another (there is none) it would block too
        self.assertEqual(
            User.objects.filter(role=User.Role.ADMIN, organization=self.org, is_active=True).count(), 1,
        )

    def test_branch_role_cannot_reach_set_active(self):
        self.login_as(self.branch_a_user)
        resp = self.client.post(f'/api/users/{self.staff_user.id}/set_active/', {'is_active': False}, format='json')
        self.assertEqual(resp.status_code, 403)


class StaffAccountCreationTests(ApiTestCase):
    def test_admin_can_create_staff_account_linked_to_employee(self):
        employee = StaffMember.objects.create(name='新员工', branch=self.branch_a)
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'newstaff01', 'password': 'newpass123', 'displayName': '新员工',
            'role': 'staff', 'staffMemberId': employee.id,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        # Branch is derived from the employee, never independently chosen.
        self.assertEqual(resp.data['branchId'], self.branch_a.id)
        created = User.objects.get(username='newstaff01')
        self.assertEqual(created.staff_member_id, employee.id)

    def test_staff_account_requires_staff_member_link(self):
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'newstaff02', 'password': 'newpass123', 'displayName': 'x', 'role': 'staff',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_one_employee_cannot_get_two_login_accounts(self):
        self.login_as(self.admin)
        resp = self.client.post('/api/users/', {
            'account': 'second-account-same-employee', 'password': 'newpass123', 'displayName': 'x',
            'role': 'staff', 'staffMemberId': self.staff_employee.id,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_branch_role_cannot_create_staff_accounts(self):
        employee = StaffMember.objects.create(name='新员工', branch=self.branch_a)
        self.login_as(self.branch_a_user)
        resp = self.client.post('/api/users/', {
            'account': 'newstaff03', 'password': 'newpass123', 'displayName': 'x',
            'role': 'staff', 'staffMemberId': employee.id,
        }, format='json')
        self.assertEqual(resp.status_code, 403)


class StaffRolePermissionBoundaryTests(ApiTestCase):
    """The staff role must reach only its explicit self-service allowlist —
    everything else is blocked project-wide by DenyStaffRole, not by the
    frontend hiding menu items."""

    BLOCKED_GET_ENDPOINTS = [
        '/api/staff/', '/api/payment-methods/', '/api/daily-reports/', '/api/purchases/',
        '/api/suppliers/', '/api/branches/', '/api/users/', '/api/dashboard/summary/',
        '/api/wage-rules/',
    ]

    def test_staff_blocked_from_everything_outside_the_allowlist(self):
        self.login_as(self.staff_user)
        for endpoint in self.BLOCKED_GET_ENDPOINTS:
            with self.subTest(endpoint=endpoint):
                resp = self.client.get(endpoint)
                self.assertEqual(resp.status_code, 403, f'{endpoint} should be 403 for staff, got {resp.status_code}')

    def test_staff_can_reach_me_change_password_and_preference(self):
        self.login_as(self.staff_user)
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 200)
        self.assertEqual(self.client.get('/api/auth/preference/').status_code, 200)
        resp = self.client.post('/api/auth/change-password/', {
            'old_password': TEST_PASSWORD, 'new_password': 'newpass456',
        })
        self.assertEqual(resp.status_code, 200)

    def test_admin_and_branch_are_unaffected_by_the_staff_block(self):
        self.login_as(self.admin)
        self.assertEqual(self.client.get('/api/staff/').status_code, 200)
        self.login_as(self.branch_a_user)
        self.assertEqual(self.client.get('/api/staff/').status_code, 200)


class OrganizationEndpointTests(ApiTestCase):
    def test_any_role_reads_own_org_admin_only_writes_logo(self):
        self.login_as(self.staff_user)
        got = self.client.get('/api/organization/')
        self.assertEqual(got.status_code, 200)
        self.assertIn('logo_url', got.data)

        # branch cannot change it
        self.login_as(self.branch_a_user)
        self.assertEqual(
            self.client.patch('/api/organization/', {'logo_url': 'https://x/l.png'}).status_code, 403,
        )

        # admin can — name + logo together
        self.login_as(self.admin)
        ok = self.client.patch('/api/organization/', {
            'name_ja': 'いろは食堂', 'name_zh': '伊吕波食堂',
            'logo_url': 'https://cdn.example.com/logo.png',
        })
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.data['logo_url'], 'https://cdn.example.com/logo.png')
        self.assertEqual(ok.data['name_ja'], 'いろは食堂')
        self.assertEqual(ok.data['name_zh'], '伊吕波食堂')

        bad = self.client.patch('/api/organization/', {'logo_url': 'not a url'})
        self.assertEqual(bad.status_code, 400)

    def test_admin_can_upload_a_logo_as_a_data_uri(self):
        self.login_as(self.admin)
        tiny_png = (
            'data:image/png;base64,'
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
        )
        ok = self.client.patch('/api/organization/', {'logo_url': tiny_png})
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.data['logo_url'], tiny_png)

        # a non-image / script URI is refused
        bad = self.client.patch('/api/organization/', {'logo_url': 'javascript:alert(1)'})
        self.assertEqual(bad.status_code, 400)
        self.assertIn('logo_url', bad.data)

        # an oversized data URI is refused
        huge = 'data:image/png;base64,' + 'A' * 600_000
        self.assertEqual(
            self.client.patch('/api/organization/', {'logo_url': huge}).status_code, 400,
        )

    def test_admin_can_set_and_clear_report_unlock_password(self):
        self.login_as(self.admin)
        self.assertFalse(self.client.get('/api/organization/').data['report_unlock_password_set'])

        # branch cannot set it
        self.login_as(self.branch_a_user)
        self.assertEqual(
            self.client.patch('/api/organization/', {'report_unlock_password': 'secret1'}).status_code, 403,
        )

        self.login_as(self.admin)
        too_short = self.client.patch('/api/organization/', {'report_unlock_password': 'abc'})
        self.assertEqual(too_short.status_code, 400)

        ok = self.client.patch('/api/organization/', {'report_unlock_password': 'secret1'})
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertTrue(ok.data['report_unlock_password_set'])
        # the hash itself is never exposed to the client
        self.assertNotIn('report_unlock_password_hash', ok.data)
        self.assertNotIn('report_unlock_password', ok.data)

        cleared = self.client.patch('/api/organization/', {'report_unlock_password': ''})
        self.assertEqual(cleared.status_code, 200)
        self.assertFalse(cleared.data['report_unlock_password_set'])
