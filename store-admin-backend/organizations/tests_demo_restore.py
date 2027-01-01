"""The public demo puts itself back while nobody is using it, and nobody has
to wait for that at the door (organizations/demo_session.py)."""
import itertools
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from organizations.demo import DEMO_ORG_CODE
from organizations.demo_session import (
    IDLE_TIMEOUT, RESTORE_INTERVAL, close_demo_session, create_demo_session, restore_demo_if_idle,
)
from organizations.management.commands.seed_customer_demo import Command, reset_demo_tenant
from organizations.models import DemoSession, DemoState, Organization

RESET = 'organizations.management.commands.seed_customer_demo.reset_demo_tenant'


class DemoRestoreTests(TestCase):
    def setUp(self):
        cache.clear()
        reset_demo_tenant(months=1)
        self.restored_at(timezone.now() - RESTORE_INTERVAL - timedelta(minutes=1))

    def restored_at(self, when, on=None):
        DemoState.objects.update_or_create(
            key='default', defaults={'last_reset_at': when, 'last_reset_date': on or timezone.localdate()},
        )

    def enter(self, role='admin'):
        return APIClient().post('/api/public/demo-login/', {'role': role}, format='json')

    def visit_and_change(self):
        sid = create_demo_session()
        Organization.objects.filter(code=DEMO_ORG_CODE).update(name_zh='访客改过')
        return sid

    def changed(self):
        return Organization.objects.filter(code=DEMO_ORG_CODE, name_zh='访客改过').exists()

    def test_restored_after_the_last_visitor_has_left(self):
        sid = self.visit_and_change()
        self.assertFalse(restore_demo_if_idle(months=1))
        self.assertTrue(self.changed())

        close_demo_session(sid)
        self.assertTrue(restore_demo_if_idle(months=1))
        self.assertFalse(self.changed())
        self.assertFalse(DemoSession.objects.exists())
        # Nothing to do again until somebody has used it.
        self.assertFalse(restore_demo_if_idle(months=1))

    def test_a_visitor_who_just_walked_away_counts_as_gone_after_the_idle_time(self):
        self.visit_and_change()
        DemoSession.objects.update(last_active_at=timezone.now() - IDLE_TIMEOUT - timedelta(minutes=1))
        self.assertTrue(restore_demo_if_idle(months=1))
        self.assertFalse(self.changed())

    def test_not_more_often_than_the_interval(self):
        self.restored_at(timezone.now() - RESTORE_INTERVAL + timedelta(minutes=5))
        close_demo_session(self.visit_and_change())
        with patch(RESET) as reset:
            self.assertFalse(restore_demo_if_idle())
        reset.assert_not_called()

    def test_untouched_demo_is_left_alone_until_the_date_changes(self):
        with patch(RESET) as reset:
            self.assertFalse(restore_demo_if_idle())
        reset.assert_not_called()

        self.restored_at(timezone.now(), on=timezone.localdate() - timedelta(days=1))
        self.assertTrue(restore_demo_if_idle(months=1))
        self.assertEqual(DemoState.objects.get(key='default').last_reset_date, timezone.localdate())

    def test_visitor_coming_in_during_a_restore_keeps_their_session(self):
        close_demo_session(self.visit_and_change())
        entered = []
        build_last_part = Command.seed_attendance_and_wages

        def someone_enters(command, *args):
            entered.append(create_demo_session())
            return build_last_part(command, *args)

        admin_id = User.objects.get(username='demo-admin').id
        with patch.object(Command, 'seed_attendance_and_wages', someone_enters):
            self.assertFalse(restore_demo_if_idle(months=1))
        # Same accounts and data as before: the restore was thrown away …
        self.assertEqual(User.objects.get(username='demo-admin').id, admin_id)
        self.assertTrue(self.changed())
        # … and happens once they have left, too. (Their session went with the
        # rollback here only because this test shares one database connection.)
        self.assertEqual(len(entered), 1)
        self.assertTrue(restore_demo_if_idle(months=1))

    def test_restore_stops_early_when_somebody_comes_in(self):
        close_demo_session(self.visit_and_change())
        build_suppliers = Command.seed_suppliers

        def someone_enters(command, *args):
            create_demo_session()
            return build_suppliers(command, *args)

        # A clock that moves on a second with every look at it.
        clock = patch('organizations.demo_session.time.monotonic', side_effect=itertools.count())
        with (
            clock, patch.object(Command, 'seed_suppliers', someone_enters),
            patch.object(Command, 'seed_operations') as the_long_part,
        ):
            self.assertFalse(restore_demo_if_idle(months=1))
        the_long_part.assert_not_called()
        self.assertTrue(self.changed())

    def test_failed_restore_keeps_the_previous_data(self):
        close_demo_session(self.visit_and_change())
        with patch.object(Command, 'seed_billing', side_effect=RuntimeError('boom')), self.assertRaises(RuntimeError):
            restore_demo_if_idle(months=1)
        self.assertTrue(self.changed())
        self.assertEqual(self.enter().status_code, 200)

    def test_a_removed_demo_is_not_brought_back_by_itself(self):
        Command().purge()
        with patch(RESET) as reset:
            self.assertFalse(restore_demo_if_idle())
        reset.assert_not_called()

    def test_entering_does_not_rebuild_even_when_a_restore_is_due(self):
        close_demo_session(self.visit_and_change())
        self.restored_at(timezone.now() - timedelta(days=2), on=timezone.localdate() - timedelta(days=2))
        with patch(RESET) as reset:
            for role in ('admin', 'branch', 'staff', 'accountant'):
                self.assertEqual(self.enter(role).status_code, 200)
        reset.assert_not_called()

    def test_account_an_earlier_visitor_broke_is_repaired_on_entering(self):
        User.objects.filter(username='demo-branch').update(is_active=False)
        with patch('organizations.demo_session._rebuild', lambda **_: reset_demo_tenant(months=1)):
            self.assertEqual(self.enter('branch').status_code, 200)
        self.assertTrue(User.objects.get(username='demo-branch').is_active)

    def test_failed_or_blocked_repair_is_no_error_page(self):
        User.objects.filter(username='demo-branch').update(role=User.Role.STAFF)
        with patch(RESET, side_effect=RuntimeError('boom')), self.assertLogs('organizations.demo_session', 'ERROR'):
            self.assertEqual(self.enter('branch').status_code, 200)
        with patch('organizations.demo_session.demo_reset_lock') as lock, patch(RESET) as reset:
            lock.return_value.__enter__.return_value = False
            self.assertEqual(self.enter('branch').status_code, 200)
        reset.assert_not_called()
