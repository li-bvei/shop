from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
import logging
import uuid

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from organizations.demo import DEMO_ORG_CODE
from organizations.models import DemoSession, DemoState, Organization

logger = logging.getLogger(__name__)

IDLE_TIMEOUT = timedelta(minutes=30)
CLOSE_GRACE = timedelta(seconds=60)
TOUCH_INTERVAL = timedelta(seconds=60)
_LOCK_NAME = 'demo_showcase_reset'
# Well under gunicorn's worker timeout, so a visitor who waits for somebody
# else's reset is never cut off by the worker being killed.
_LOCK_TIMEOUT_SECONDS = 15


@contextmanager
def demo_reset_lock():
    """Serializes demo resets across gunicorn workers on MySQL using an
    advisory lock. Falls back to a no-op context on non-MySQL backends."""
    if connection.vendor != 'mysql':
        yield True
        return
    acquired = False
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT GET_LOCK(%s, %s)', [_LOCK_NAME, _LOCK_TIMEOUT_SECONDS])
            row = cursor.fetchone()
            acquired = bool(row and row[0] == 1)
        yield acquired
    finally:
        if acquired:
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT RELEASE_LOCK(%s)', [_LOCK_NAME])
            except Exception:
                pass


def has_active_demo_session(*, now=None, exclude_sid: str | None = None) -> bool:
    """Returns True if at least one demo visitor is still active (activity
    within 30m and either not closed or within the 60s reload grace window)."""
    now = now or timezone.now()
    idle_cutoff = now - IDLE_TIMEOUT
    grace_cutoff = now - CLOSE_GRACE
    qs = DemoSession.objects.filter(last_active_at__gte=idle_cutoff).filter(
        Q(closed_at__isnull=True) | Q(closed_at__gte=grace_cutoff),
    )
    if exclude_sid:
        try:
            qs = qs.exclude(session_id=uuid.UUID(str(exclude_sid)))
        except (ValueError, TypeError):
            pass
    return qs.exists()


def create_demo_session(*, now=None) -> str:
    now = now or timezone.now()
    session = DemoSession.objects.create(last_active_at=now)
    return str(session.session_id)


def close_demo_session(sid: str | None, *, explicit: bool = True, now=None) -> None:
    """Marks a demo session as closed.
    - `explicit=True` (logout button): closes immediately past the grace window
      so the very next visitor gets a clean reset right away.
    - `explicit=False` (`pagehide` / tab close): sets `closed_at=now` so a
      normal browser reload within 60s resumes seamlessly, while a genuine tab
      close becomes eligible for reset after 60s."""
    if not sid:
        return
    try:
        uid = uuid.UUID(str(sid))
    except (ValueError, TypeError):
        return
    now = now or timezone.now()
    closed_at = (now - CLOSE_GRACE - timedelta(seconds=1)) if explicit else now
    DemoSession.objects.filter(session_id=uid).update(closed_at=closed_at)


def validate_and_touch_demo_session(sid: str | None, *, now=None) -> DemoSession:
    """Validates a demo JWT's `demo_sid` claim on every API request / refresh.
    Raises AuthenticationFailed('demo-session-expired') when the session is
    missing, was wiped by a reset, has been idle > 30m, or has been closed
    past the 60s reload grace window."""
    if not sid:
        raise AuthenticationFailed('demo-session-expired', code='demo_session_expired')
    try:
        uid = uuid.UUID(str(sid))
    except (ValueError, TypeError):
        raise AuthenticationFailed('demo-session-expired', code='demo_session_expired')

    now = now or timezone.now()
    session = DemoSession.objects.filter(session_id=uid).first()
    if not session:
        raise AuthenticationFailed('demo-session-expired', code='demo_session_expired')

    state = DemoState.objects.filter(key='default').first()
    if state and state.last_reset_at and session.created_at < state.last_reset_at:
        raise AuthenticationFailed('demo-session-expired', code='demo_session_expired')

    if session.last_active_at < now - IDLE_TIMEOUT:
        raise AuthenticationFailed('demo-session-expired', code='demo_session_expired')

    if session.closed_at is not None:
        if session.closed_at < now - CLOSE_GRACE:
            raise AuthenticationFailed('demo-session-expired', code='demo_session_expired')
        # Within reload grace window: clear closed_at and touch last_active_at.
        DemoSession.objects.filter(session_id=uid).update(closed_at=None, last_active_at=now)
        session.closed_at = None
        session.last_active_at = now
        return session

    if now - session.last_active_at >= TOUCH_INTERVAL:
        DemoSession.objects.filter(session_id=uid).update(last_active_at=now)
        session.last_active_at = now
    return session


def maybe_reset_demo_before_login(*, months: int = 3) -> bool:
    """Auto-resets the public demo tenant before a new visitor enters whenever:
      1. No other visitor is currently active, AND
      2. Either the demo tenant is missing, the local JST date has rolled over
         since `last_reset_date`, OR at least one session has used the demo
         since `last_reset_at`.
    Returns True if a reset was performed.

    Never raises: a reset that fails rolls back to the data that was there
    before, and the visitor is let in to that instead of an error page."""
    from organizations.management.commands.seed_customer_demo import reset_demo_tenant

    with demo_reset_lock() as acquired:
        if not acquired:
            logger.warning('demo reset skipped: another reset still holds the lock')
            return False
        now = timezone.now()
        today = timezone.localdate()

        if has_active_demo_session(now=now):
            return False

        org_exists = Organization.objects.filter(code=DEMO_ORG_CODE, active=True).exists()
        state, _ = DemoState.objects.get_or_create(key='default')

        had_session_since_reset = (
            DemoSession.objects.filter(created_at__gte=state.last_reset_at).exists()
            if state.last_reset_at
            else DemoSession.objects.exists()
        )
        date_rolled_over = state.last_reset_date != today

        if org_exists and not had_session_since_reset and not date_rolled_over:
            return False

        try:
            reset_demo_tenant(months=months, quiet=True, use_lock=False)
        except Exception:
            logger.exception('demo reset failed; keeping the previous demo data')
            return False
        finished_at = timezone.now()
        with transaction.atomic():
            DemoSession.objects.filter(created_at__lte=finished_at).delete()
            DemoState.objects.update_or_create(
                key='default',
                defaults={'last_reset_at': finished_at, 'last_reset_date': today},
            )
        return True
