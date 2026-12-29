"""Monthly book closing lock (月次締め) enforcement helper."""
from datetime import date

from rest_framework.exceptions import PermissionDenied


def assert_month_open(branch_id: str, target_date: date):
    """Raises 403 `month-closed` if the target branch + calendar month has
    been formally closed for accounting/tax handoff."""
    if not branch_id or not target_date:
        return
    from dashboard.models import MonthlyClosing

    month_start = target_date.replace(day=1)
    if MonthlyClosing.objects.filter(
        branch_id=branch_id, month=month_start, status=MonthlyClosing.Status.CLOSED,
    ).exists():
        raise PermissionDenied('month-closed')


def closed_branch_months(branch_ids, dates):
    """Batch check returning the set of (branch_id, month_first_day) pairs
    that are currently closed — used by bulk operations like purchase bulk_replace."""
    from dashboard.models import MonthlyClosing

    months = {d.replace(day=1) for d in dates if d}
    if not branch_ids or not months:
        return set()
    return set(
        MonthlyClosing.objects.filter(
            branch_id__in=branch_ids,
            month__in=months,
            status=MonthlyClosing.Status.CLOSED,
        ).values_list('branch_id', 'month')
    )
