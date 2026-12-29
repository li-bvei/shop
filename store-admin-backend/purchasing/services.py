from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Avg, Q, Sum

from branches.models import Branch
from .models import PurchaseRecord, SupplierMonthlyPayableOverride, SupplierMonthlyPayment
from .utils import prior_month


def compute_price_comparisons(records):
    """For each record, compares its unit_price against the average
    unit_price of the *same* (branch, supplier, item_name_normalized) in the
    calendar month immediately before the record's own month.

    Deliberately scoped this way, not "the last time it was bought
    whenever that was" — comparing against a stale, possibly year-old
    price would be misleading, and comparing against a different
    supplier's price for a similarly-named item would be meaningless.

    Returns {record.id: {'direction': 'up'|'down'|'same', 'prior_avg': Decimal}}.
    Records with no prior-month data are simply absent from the result —
    callers must treat "absent" as "no comparison available", never as a
    flag in either direction.
    """
    records = list(records)
    if not records:
        return {}

    lookup_keys = {
        (r.branch_id, r.supplier_id, r.item_name_normalized, *prior_month(r.date.year, r.date.month))
        for r in records
    }

    query = Q()
    for branch_id, supplier_id, item_name_normalized, py, pm in lookup_keys:
        query |= Q(
            branch_id=branch_id, supplier_id=supplier_id, item_name_normalized=item_name_normalized,
            date__year=py, date__month=pm,
        )

    prior_averages = {}
    if query:
        rows = (
            PurchaseRecord.objects.filter(query)
            .values('branch_id', 'supplier_id', 'item_name_normalized', 'date__year', 'date__month')
            .annotate(avg_price=Avg('unit_price'))
        )
        for row in rows:
            key = (
                row['branch_id'], row['supplier_id'], row['item_name_normalized'],
                row['date__year'], row['date__month'],
            )
            prior_averages[key] = row['avg_price']

    result = {}
    for r in records:
        py, pm = prior_month(r.date.year, r.date.month)
        key = (r.branch_id, r.supplier_id, r.item_name_normalized, py, pm)
        avg = prior_averages.get(key)
        if avg is None:
            continue
        if r.unit_price > avg:
            direction = 'up'
        elif r.unit_price < avg:
            direction = 'down'
        else:
            direction = 'same'
        delta = r.unit_price - avg
        percent = None if avg == 0 else (delta / avg * Decimal('100')).quantize(
            Decimal('0.1'), rounding=ROUND_HALF_UP,
        )
        result[r.id] = {
            'direction': direction, 'prior_avg': avg,
            'delta_amount': delta, 'delta_percent': percent,
        }
    return result


def compute_prior_purchase_deltas(records):
    """For each record, compares its unit_price against the immediately
    preceding purchase of the *same* (branch, supplier, item_name_normalized)
    — i.e. "vs last time we bought this", not a monthly average. This is a
    separate, deliberately simpler comparison from compute_price_comparisons
    above (which stays month-average-based for the price_change filter,
    since a straight last-purchase diff can look wildly misleading when two
    deliveries of the same item are months apart) — this one is only for the
    at-a-glance row hint the user actually watches day to day.

    One bulk query bounded to the groups actually present in `records`
    (never one query per record — see compute_price_comparisons for why
    that matters at this table's size), then the "previous" row within each
    group is found by walking the group in (date, id) order in Python.

    Returns {record.id: {'prior_unit_price', 'direction', 'delta_amount',
    'delta_percent'}}. A record with no prior purchase, or whose price is
    unchanged from it, is simply absent — same "absent means no comparison"
    convention as compute_price_comparisons.
    """
    records = list(records)
    if not records:
        return {}

    keys = {(r.branch_id, r.supplier_id, r.item_name_normalized) for r in records}
    query = Q()
    for branch_id, supplier_id, item_name_normalized in keys:
        query |= Q(branch_id=branch_id, supplier_id=supplier_id, item_name_normalized=item_name_normalized)

    groups = defaultdict(list)
    for row in PurchaseRecord.objects.filter(query).values(
        'id', 'branch_id', 'supplier_id', 'item_name_normalized', 'date', 'unit_price',
    ).order_by('date', 'id'):
        key = (row['branch_id'], row['supplier_id'], row['item_name_normalized'])
        groups[key].append(row)

    result = {}
    for r in records:
        group = groups.get((r.branch_id, r.supplier_id, r.item_name_normalized), [])
        prior = None
        for row in group:
            if (row['date'], row['id']) >= (r.date, r.id):
                break
            prior = row
        if prior is None or prior['unit_price'] == r.unit_price:
            continue
        prior_price = prior['unit_price']
        delta = r.unit_price - prior_price
        percent = None if prior_price == 0 else (delta / prior_price * Decimal('100')).quantize(
            Decimal('0.1'), rounding=ROUND_HALF_UP,
        )
        result[r.id] = {
            'prior_unit_price': prior_price,
            'direction': 'up' if delta > 0 else 'down',
            'delta_amount': delta,
            'delta_percent': percent,
        }
    return result


def supplier_branch_payables(organization_id, month, branch_ids):
    """Returns {supplier_id: {branch_id: amount}} for `month`: each branch's
    purchase total, replaced by its manual payable override where one exists.
    Branches with nothing owed are left out."""
    branch_ids = list(branch_ids)
    totals = defaultdict(dict)
    for row in (
        PurchaseRecord.objects
        .filter(
            supplier__organization_id=organization_id,
            branch_id__in=branch_ids,
            date__year=month.year,
            date__month=month.month,
        )
        .values('supplier_id', 'branch_id')
        .annotate(total=Sum('amount'))
    ):
        totals[row['supplier_id']][row['branch_id']] = row['total'] or Decimal('0')
    for row in SupplierMonthlyPayableOverride.objects.filter(
        supplier__organization_id=organization_id,
        branch_id__in=branch_ids,
        month=month,
    ).values('supplier_id', 'branch_id', 'amount'):
        totals[row['supplier_id']][row['branch_id']] = row['amount']
    return {
        sid: {bid: amt for bid, amt in by_b.items() if amt}
        for sid, by_b in totals.items()
    }


def supplier_payable_branches_by_supplier(organization_id, month, branch_ids):
    """Returns {supplier_id: set(branch_ids)} for every branch in `branch_ids`
    that has a non-zero payable (purchases or manual override) for that supplier
    in `month`. Used as the single source of truth for per-branch payment status."""
    return {
        sid: set(by_b)
        for sid, by_b in supplier_branch_payables(organization_id, month, branch_ids).items()
    }


def paid_supplier_branches(organization_id, month, branch_ids):
    """Set of (supplier_id, branch_id) already marked paid for `month`."""
    return set(
        SupplierMonthlyPayment.objects.filter(
            supplier__organization_id=organization_id,
            branch_scope__in=list(branch_ids),
            month=month,
            paid=True,
        ).values_list('supplier_id', 'branch_scope')
    )


def supplier_payable_split(organization_id, month, branch_ids):
    """Returns {supplier_id: {'paid': amount, 'unpaid': amount}}.

    Payment is recorded per branch, so one supplier can be half settled across
    the chain. Anything that totals or transfers what is still owed must use
    `unpaid` here, never the supplier's whole payable — otherwise the branch
    that already paid gets paid again."""
    branch_ids = list(branch_ids)
    paid = paid_supplier_branches(organization_id, month, branch_ids)
    result = {}
    for sid, by_b in supplier_branch_payables(organization_id, month, branch_ids).items():
        split = {'paid': Decimal('0'), 'unpaid': Decimal('0')}
        for bid, amt in by_b.items():
            split['paid' if (sid, bid) in paid else 'unpaid'] += amt
        result[sid] = split
    return result


def resolve_supplier_payment_statuses(organization_id, month, branch_ids, supplier_ids=None):
    """Single source of truth for SupplierMonthlyPayment status across both
    single-branch and all-branches views.

    Payment records are stored strictly per branch (`branch_scope = branch.id`).
    When `branch_ids` has 1 branch, returns that branch's row directly.
    When `branch_ids` spans multiple branches (all-branches view), a supplier is
    marked `paid=True` iff EVERY branch with a non-zero payable for that supplier
    in `month` is marked paid (falling back to all `branch_ids` if zero payable).

    Returns {supplier_id: {'paid': bool, 'paid_date': date|None, 'note': str}}.
    """
    branch_ids = list(branch_ids)
    if not branch_ids:
        return {}

    qs = SupplierMonthlyPayment.objects.filter(
        supplier__organization_id=organization_id,
        branch_scope__in=branch_ids,
        month=month,
    )
    if supplier_ids is not None:
        qs = qs.filter(supplier_id__in=supplier_ids)

    by_sup_branch = defaultdict(dict)
    for row in qs:
        by_sup_branch[row.supplier_id][row.branch_scope] = row

    if len(branch_ids) == 1:
        bid = branch_ids[0]
        return {
            sid: {
                'paid': row.paid,
                'paid_date': row.paid_date,
                'note': row.note,
            }
            for sid, bmap in by_sup_branch.items()
            for b, row in bmap.items()
            if b == bid
        }

    payable_branches = supplier_payable_branches_by_supplier(organization_id, month, branch_ids)
    all_sids = set(by_sup_branch.keys()) | set(payable_branches.keys())
    if supplier_ids is not None:
        all_sids |= set(supplier_ids)

    result = {}
    for sid in all_sids:
        bmap = by_sup_branch.get(sid, {})
        required = payable_branches.get(sid) or set(branch_ids)
        if not required:
            continue
        paid_rows = [bmap[bid] for bid in required if bid in bmap and bmap[bid].paid]
        is_paid = len(paid_rows) == len(required)
        dates = [r.paid_date for r in paid_rows if r.paid_date]
        notes = [r.note for r in bmap.values() if r.note]
        result[sid] = {
            'paid': is_paid,
            'paid_date': max(dates) if (is_paid and dates) else None,
            'note': notes[0] if notes else '',
        }
    return result


def target_branches_for_supplier_payment(organization_id, month, supplier_id, branch_id):
    """Returns the concrete list of branch IDs to write per-branch payment rows for."""
    if branch_id:
        return [branch_id]
    org_branch_ids = list(
        Branch.objects.filter(organization_id=organization_id).values_list('id', flat=True),
    )
    payable = supplier_payable_branches_by_supplier(organization_id, month, org_branch_ids).get(supplier_id)
    return sorted(payable) if payable else org_branch_ids
