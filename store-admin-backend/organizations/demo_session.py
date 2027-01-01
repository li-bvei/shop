from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
import logging
import threading
import time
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
# A demo somebody used is restored at most this often, and only while empty.
RESTORE_INTERVAL = timedelta(hours=1)
RETRY_AFTER_FAILURE = timedelta(hours=1)
CHECK_EVERY = timedelta(minutes=5)
_LOCK_NAME = 'demo_showcase_reset'
# Well under gunicorn's worker timeout, so a visitor who waits for somebody
# else's reset is never cut off by the worker being killed.
_LOCK_TIMEOUT_SECONDS = 15


@contextmanager
def demo_reset_lock(*, timeout=_LOCK_TIMEOUT_SECONDS):
    """Serializes demo resets across gunicorn workers on MySQL using an
    advisory lock. Falls back to a no-op context on non-MySQL backends."""
    if connection.vendor != 'mysql':
        yield True
        return
    # MySQL's advisory locks are shared by the whole server, not per database.
    name = f"{_LOCK_NAME}:{connection.settings_dict['NAME']}"[:64]
    acquired = False
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT GET_LOCK(%s, %s)', [name, timeout])
            row = cursor.fetchone()
            acquired = bool(row and row[0] == 1)
        yield acquired
    finally:
        if acquired:
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT RELEASE_LOCK(%s)', [name])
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


class _VisitorArrived(Exception):
    """Somebody entered the demo while it was being restored."""


def _give_way_to_visitors():
    """Query wrapper: once a second, stops the rebuild if somebody came in.
    Otherwise the first thing they save would wait for the whole of it."""
    next_look = time.monotonic() + 1

    def wrapper(execute, sql, params, many, context):
        nonlocal next_look
        if time.monotonic() >= next_look:
            next_look = float('inf')  # not for the query below, nor the rollback
            if has_active_demo_session():
                raise _VisitorArrived
            next_look = time.monotonic() + 1
        return execute(sql, params, many, context)

    return wrapper


def _rebuild(*, months: int) -> None:
    """Purge, rebuild and bookkeeping in one transaction: visitors see the old
    data until the moment it commits. Call it holding the lock.

    A visitor who comes in meanwhile holds a login to accounts this is about
    to replace, so the work is thrown away for them (Django runs MySQL at
    READ COMMITTED, which is why their session is visible from in here)."""
    from organizations.management.commands.seed_customer_demo import reset_demo_tenant

    today = timezone.localdate()
    with transaction.atomic():
        with connection.execute_wrapper(_give_way_to_visitors()):
            reset_demo_tenant(months=months, quiet=True, use_lock=False)
        finished_at = timezone.now()
        if has_active_demo_session(now=finished_at):
            raise _VisitorArrived
        DemoSession.objects.filter(created_at__lte=finished_at).delete()
        DemoState.objects.update_or_create(
            key='default', defaults={'last_reset_at': finished_at, 'last_reset_date': today},
        )


def _restore_is_due(now) -> bool:
    """Used since the last restore and that was RESTORE_INTERVAL ago, or not
    built for today yet (the demo's figures run up to "today") — and nobody
    is in it."""
    if not Organization.objects.filter(code=DEMO_ORG_CODE).exists():
        return False  # no demo here, or removed on purpose with --purge
    state = DemoState.objects.filter(key='default').first()
    if state and state.last_reset_at and state.last_reset_date == timezone.localdate(now):
        if now - state.last_reset_at < RESTORE_INTERVAL:
            return False
        if not DemoSession.objects.filter(created_at__gte=state.last_reset_at).exists():
            return False
    return not has_active_demo_session(now=now)


def restore_demo_if_idle(*, months: int = 3) -> bool:
    """Puts the public demo back to its original data once nobody is using it.
    Runs in the background (see `start_demo_restorer`), never while a visitor
    waits. Returns True if it was restored."""
    if not _restore_is_due(timezone.now()):
        return False
    with demo_reset_lock(timeout=0) as acquired:
        # Asked again under the lock: another worker may just have done it.
        if not acquired or not _restore_is_due(timezone.now()):
            return False
        try:
            _rebuild(months=months)
        except _VisitorArrived:
            logger.info('demo restore put off: a visitor came in')
            return False
        return True


def repair_demo(*, months: int = 3) -> bool:
    """For a visitor the demo has no usable account for: the tenant was never
    built, or an earlier visitor changed the account itself. The one case
    worth waiting for. Never raises; returns True if it was rebuilt."""
    with demo_reset_lock() as acquired:
        if not acquired or has_active_demo_session():
            return False
        try:
            _rebuild(months=months)
        except _VisitorArrived:
            return False
        except Exception:
            logger.exception('demo repair failed; keeping the previous demo data')
            return False
        return True


def start_demo_restorer() -> threading.Thread:
    """One quiet background thread per gunicorn worker (see gunicorn.conf.py).

    It only looks every few minutes; whether a restore is due is decided from
    the database, so neither several workers nor a worker being recycled
    changes how often it happens."""
    def run():
        wait = CHECK_EVERY
        while True:
            time.sleep(wait.total_seconds())
            wait = CHECK_EVERY
            try:
                if restore_demo_if_idle():
                    logger.info('demo restored')
            except Exception:
                logger.exception('demo restore failed; keeping the previous demo data')
                wait = RETRY_AFTER_FAILURE
            finally:
                # No request ends here, so nothing else would close it.
                connection.close()

    thread = threading.Thread(target=run, name='demo-restorer', daemon=True)
    thread.start()
    return thread
