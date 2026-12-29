import csv
import io
import django_filters
from datetime import date
from django.db import transaction
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters as drf_filters, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from common.accounting import INVOICE_NUMBER_RE, VALID_TAX_RATES
from common.audit import log_audit
from common.features import org_visible_feature_enabled
from common.monthly_lock import assert_month_open, closed_branch_months
from common.permissions import BranchScopedQuerysetMixin, branches_in_scope
from dashboard.accounting_export import encode_csv_text

from branches.models import Branch
from .models import (
    PurchaseItemSeed, PurchaseRecord, Supplier, SupplierMonthlyPayableOverride, SupplierMonthlyPayment,
)
from .serializers import PurchaseRecordSerializer, SupplierSerializer
from .services import (
    compute_price_comparisons,
    compute_prior_purchase_deltas,
    paid_supplier_branches,
    resolve_supplier_payment_statuses,
    supplier_branch_payables,
    supplier_payable_split,
    target_branches_for_supplier_payment,
)
from .utils import normalize_item_name


class SupplierViewSet(viewsets.ModelViewSet):
    """Shared master data across all branches *within one Organization* —
    never across Organizations."""

    serializer_class = SupplierSerializer

    def get_queryset(self):
        # Most-used suppliers first (by purchase record count) instead of
        # kana/alphabetical order, so the entry-row dropdown surfaces the
        # suppliers staff actually order from most often at the top.
        user = self.request.user
        return Supplier.objects.filter(organization_id=user.organization_id).annotate(
            purchase_count=Count('purchase_records'),
        ).order_by('-purchase_count', 'name')

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization)

    def _payable_scope(self):
        raw_month = self.request.query_params.get('month') or timezone.localdate().strftime('%Y-%m')
        try:
            month = date.fromisoformat(f'{raw_month}-01')
        except ValueError:
            raise ValidationError({'month': ['Use YYYY-MM.']})

        user = self.request.user
        branch_id = self.request.query_params.get('branch') if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT) else user.branch_id
        if branch_id and not Branch.objects.filter(id=branch_id, organization_id=user.organization_id).exists():
            raise ValidationError({'branch': ['branch-outside-organization']})
        return month, branch_id

    def get_serializer_context(self):
        context = super().get_serializer_context()
        month, branch_id = self._payable_scope()
        overrides = {}
        if branch_id:
            overrides = dict(SupplierMonthlyPayableOverride.objects.filter(
                supplier__organization_id=self.request.user.organization_id,
                branch_id=branch_id,
                month=month,
            ).values_list('supplier_id', 'amount'))
        org_id = self.request.user.organization_id
        if branch_id:
            scope_branch_ids = [branch_id]
        else:
            scope_branch_ids = list(
                Branch.objects.filter(organization_id=org_id).values_list('id', flat=True),
            )
        payment_statuses = resolve_supplier_payment_statuses(org_id, month, scope_branch_ids)
        return {
            **context, 'payable_month': month, 'payable_branch_id': branch_id, 'payable_overrides': overrides,
            'payment_statuses': payment_statuses,
            'branch_payables': self._branch_payables(month),
            # The breakdown covers every branch only for an admin/accountant;
            # a branch account's is empty, so its total must not be built from it.
            'branch_payables_complete': self.request.user.role in (self.request.user.Role.ADMIN, self.request.user.Role.ACCOUNTANT),
        }

    def _branch_payables(self, month):
        """Per supplier, per-branch payable for `month` across every branch
        in the Organization — independent of whichever single branch (if
        any) the `branch` query param narrows the rest of the response to.
        Same override-wins-over-auto-sum rule as get_monthly_payable, just
        grouped by branch instead of collapsed into one total.

        Admin/accountant only: a branch account's `monthly_payable` is already
        forced to just its own branch (_payable_scope), and it must stay that
        way — this cross-branch breakdown would otherwise leak other branches'
        totals to an account that isn't supposed to see them."""
        user = self.request.user
        if user.role not in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            return {}
        org_id = user.organization_id
        branch_ids = list(Branch.objects.filter(organization_id=org_id).values_list('id', flat=True))
        paid = paid_supplier_branches(org_id, month, branch_ids)
        return {
            supplier_id: [
                {'branch_id': branch_id, 'amount': amount, 'paid': (supplier_id, branch_id) in paid}
                for branch_id, amount in sorted(by_branch.items())
            ]
            for supplier_id, by_branch in supplier_branch_payables(org_id, month, branch_ids).items()
        }

    @action(detail=True, methods=['patch'], url_path='monthly-payable')
    def monthly_payable(self, request, pk=None):
        supplier = self.get_object()
        month, branch_id = self._payable_scope()
        if not branch_id:
            raise ValidationError({'branch': ['A branch is required.']})
        assert_month_open(branch_id, month)
        amount = request.data.get('amount')
        if amount is None:
            SupplierMonthlyPayableOverride.objects.filter(
                supplier=supplier, branch_id=branch_id, month=month,
            ).delete()
            return Response({'payable_override': None})
        field = serializers.DecimalField(max_digits=12, decimal_places=0, min_value=0)
        parsed = field.to_internal_value(amount)
        row, _ = SupplierMonthlyPayableOverride.objects.update_or_create(
            supplier=supplier, branch_id=branch_id, month=month, defaults={'amount': parsed},
        )
        log_audit(
            organization=request.user.organization, actor=request.user,
            action='supplier.payable_override', target_type='supplier', target_id=supplier.id,
            summary=f'{supplier.name} {month:%Y-%m} = ¥{parsed}',
            metadata={'branch': branch_id, 'month': month.strftime('%Y-%m'), 'amount': str(parsed)},
        )
        return Response({'payable_override': row.amount})

    @action(detail=True, methods=['patch'], url_path='payment-status')
    def payment_status(self, request, pk=None):
        """PATCH /api/suppliers/<id>/payment-status/?month=YYYY-MM&branch=<id>
        Marks a supplier's monthly payable as paid or unpaid with optional date & note.
        Stored strictly per-branch so single-branch and all-branches views never diverge."""
        supplier = self.get_object()
        month, branch_id = self._payable_scope()

        paid = bool(request.data.get('paid'))
        raw_paid_date = request.data.get('paid_date')
        paid_date = None
        if paid:
            if raw_paid_date:
                try:
                    paid_date = date.fromisoformat(str(raw_paid_date))
                except ValueError:
                    raise ValidationError({'paid_date': ['Use YYYY-MM-DD.']})
            else:
                paid_date = timezone.localdate()
        note = (request.data.get('note') or '').strip()[:255]

        target_branch_ids = target_branches_for_supplier_payment(
            request.user.organization_id, month, supplier.id, branch_id,
        )
        if paid and not branch_id:
            # "All branches paid" settles what is left: a branch that already
            # paid earlier keeps its own payment date.
            settled = paid_supplier_branches(request.user.organization_id, month, target_branch_ids)
            target_branch_ids = [bid for bid in target_branch_ids if (supplier.id, bid) not in settled]
        with transaction.atomic():
            for bid in target_branch_ids:
                SupplierMonthlyPayment.objects.update_or_create(
                    supplier=supplier,
                    branch_scope=bid,
                    month=month,
                    defaults={
                        'paid': paid,
                        'paid_date': paid_date,
                        'note': note,
                        'updated_by': request.user,
                    },
                )
            # Clean up any legacy __all__ row so only per-branch rows remain.
            SupplierMonthlyPayment.objects.filter(
                supplier=supplier,
                branch_scope=SupplierMonthlyPayment.ALL_BRANCHES_SCOPE,
                month=month,
            ).delete()

        log_audit(
            organization=request.user.organization, actor=request.user,
            action='supplier.payment_status', target_type='supplier', target_id=supplier.id,
            summary=f'{supplier.name} {month:%Y-%m} -> {"paid" if paid else "unpaid"}',
            metadata={'branches': target_branch_ids, 'month': month.strftime('%Y-%m'), 'paid': paid},
        )
        return Response({
            'paid': paid,
            'paid_date': paid_date.isoformat() if paid_date else None,
            'note': note,
        })

    @action(detail=False, methods=['get'])
    def zenginkyo(self, request):
        """GET /api/suppliers/zenginkyo/?month=YYYY-MM&branch=<id>&unpaid_only=1&encoding=sjis|utf8
        Exports a Japanese bank transfer summary CSV (振込一覧 CSV) for monthly
        supplier payables."""
        month, branch_id = self._payable_scope()
        unpaid_only = request.query_params.get('unpaid_only') in ('1', 'true', 'True')
        encoding = (request.query_params.get('encoding') or 'sjis').strip().lower()
        if encoding not in ('sjis', 'utf8'):
            encoding = 'sjis'
        include_tax = org_visible_feature_enabled(request.user.organization, 'tax')
        serializer = self.get_serializer(self.get_queryset(), many=True)
        buf = io.StringIO(newline='')
        writer = csv.writer(buf, lineterminator='\r\n')
        headers = [
            '仕入先名', '銀行名', '銀行名カナ', '支店名', '支店名カナ',
            '口座種別', '口座番号', '受取人名カナ', '振込金額(円)',
        ]
        if include_tax:
            headers.append('インボイス番号')
        headers.append('支払状況')
        writer.writerow(headers)
        org_id = request.user.organization_id
        scope_branch_ids = [branch_id] if branch_id else list(
            Branch.objects.filter(organization_id=org_id).values_list('id', flat=True),
        )
        split = supplier_payable_split(org_id, month, scope_branch_ids)
        lines = []
        for row in serializer.data:
            amounts = split.get(row['id'])
            if not amounts:
                continue
            # A supplier settled by some branches only gets one line per state,
            # so an unpaid line always carries just what is still owed.
            for is_paid in ((False,) if unpaid_only else (True, False)):
                amount = amounts['paid' if is_paid else 'unpaid']
                if int(amount) > 0:
                    lines.append((row, int(amount), is_paid))
        for row, amount, is_paid in lines:
            line = [
                row['name'], row['bank_name'], row['bank_name_furigana'],
                row['branch_name'], row['branch_name_furigana'],
                row['account_type'], row['account_number'], row['account_holder_furigana'],
                str(amount),
            ]
            if include_tax:
                line.append(row.get('invoice_number') or '')
            line.append('支払済' if is_paid else '未払')
            writer.writerow(line)
        csv_bytes, is_lossy = encode_csv_text(buf.getvalue(), encoding)
        charset = 'shift_jis' if encoding == 'sjis' else 'utf-8'
        resp = HttpResponse(csv_bytes, content_type=f'text/csv; charset={charset}')
        resp['Content-Disposition'] = f'attachment; filename="transfer_list_{month:%Y-%m}.csv"'
        if is_lossy:
            resp['X-Encoding-Lossy'] = '1'
            resp['Access-Control-Expose-Headers'] = 'X-Encoding-Lossy, Content-Disposition'
        return resp

    @action(detail=False, methods=['post'])
    def bulk_import(self, request):
        """POST /api/suppliers/bulk_import/ {rows: [...], confirm: bool}
        Batch-imports suppliers from parsed CSV/Excel rows with preview & validation."""
        raw_rows = request.data.get('rows')
        if not isinstance(raw_rows, list) or not raw_rows:
            raise ValidationError({'rows': ['Must be a non-empty list.']})
        if len(raw_rows) > 500:
            raise ValidationError({'rows': ['Maximum 500 rows per import.']})
        org = request.user.organization
        existing_names = set(Supplier.objects.filter(organization=org).values_list('name', flat=True))
        to_create = []
        errors = []
        seen_names = set()
        for idx, item in enumerate(raw_rows, start=1):
            if not isinstance(item, dict):
                errors.append({'row': idx, 'error': 'invalid-row'})
                continue
            name = (str(item.get('name') or '')).strip()
            if not name:
                errors.append({'row': idx, 'error': 'name-required'})
                continue
            if name in existing_names or name in seen_names:
                continue
            inv = (str(item.get('invoice_number') or '')).strip().upper()
            if inv and not INVOICE_NUMBER_RE.match(inv):
                errors.append({'row': idx, 'error': 'invalid-invoice-number'})
                continue
            tax = (str(item.get('default_tax_rate') or '')).strip()
            if tax and tax not in VALID_TAX_RATES:
                tax = ''
            seen_names.add(name)
            to_create.append(Supplier(
                organization=org,
                name=name[:150],
                category=(str(item.get('category') or '')).strip()[:100],
                contact=(str(item.get('contact') or '')).strip()[:100],
                phone=(str(item.get('phone') or '')).strip()[:30],
                address=(str(item.get('address') or '')).strip()[:255],
                bank_name=(str(item.get('bank_name') or '')).strip()[:100],
                branch_name=(str(item.get('branch_name') or '')).strip()[:100],
                account_type=(str(item.get('account_type') or '')).strip()[:20],
                account_number=(str(item.get('account_number') or '')).strip()[:30],
                account_holder_furigana=(str(item.get('account_holder_furigana') or '')).strip()[:255],
                invoice_number=inv,
                default_tax_rate=tax,
                note=(str(item.get('note') or '')).strip(),
            ))
        if not request.data.get('confirm'):
            return Response({
                'readyCount': len(to_create),
                'skippedDuplicates': len(raw_rows) - len(to_create) - len(errors),
                'errors': errors[:30],
            })
        if errors:
            raise ValidationError({'errors': errors[:30]})
        with transaction.atomic():
            Supplier.objects.bulk_create(to_create)
        return Response({'importedCount': len(to_create)})


class PurchasePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200


class PurchaseRecordFilter(django_filters.FilterSet):
    month = django_filters.CharFilter(method='filter_month')
    date_from = django_filters.DateFilter(field_name='date', lookup_expr='gte')
    date_to = django_filters.DateFilter(field_name='date', lookup_expr='lte')
    item_name = django_filters.CharFilter(method='filter_item_name')

    class Meta:
        model = PurchaseRecord
        fields = ['branch', 'supplier']

    def filter_month(self, queryset, name, value):
        try:
            year_str, month_str = value.split('-')
            year, month = int(year_str), int(month_str)
        except (ValueError, AttributeError):
            return queryset.none()
        return queryset.filter(date__year=year, date__month=month)

    def filter_item_name(self, queryset, name, value):
        return queryset.filter(item_name_normalized__icontains=normalize_item_name(value))


class PurchaseRecordViewSet(BranchScopedQuerysetMixin, viewsets.ModelViewSet):
    queryset = PurchaseRecord.objects.select_related('supplier', 'branch').all()
    serializer_class = PurchaseRecordSerializer
    filterset_class = PurchaseRecordFilter
    filter_backends = [DjangoFilterBackend, drf_filters.OrderingFilter]
    ordering_fields = ['date', 'unit_price', 'amount', 'item_name']
    ordering = ['-date', '-id']
    pagination_class = PurchasePagination

    def perform_create(self, serializer):
        branch = serializer.validated_data.get('branch')
        branch_id = branch.id if branch else self.request.user.branch_id
        assert_month_open(branch_id, serializer.validated_data.get('date'))
        super().perform_create(serializer)

    def perform_update(self, serializer):
        target_date = serializer.validated_data.get('date') or serializer.instance.date
        assert_month_open(serializer.instance.branch_id, serializer.instance.date)
        assert_month_open(serializer.instance.branch_id, target_date)
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        assert_month_open(instance.branch_id, instance.date)
        super().perform_destroy(instance)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        # OrderingFilter fully replaces the queryset's ordering with whatever
        # single field the frontend requested (e.g. just 'date') the moment an
        # `ordering` query param is present — it doesn't fall back to this
        # viewset's own `ordering = ['-date', '-id']` default for the tiebreak
        # anymore. Without `-id` here, several rows entered on the same date
        # come back in whatever order the DB happens to return them, not
        # newest-entered-first. Appending it is always safe (redundant, never
        # wrong) even when the requested field already disambiguates ties.
        order_by = list(queryset.query.order_by)
        if 'id' not in order_by and '-id' not in order_by:
            queryset = queryset.order_by(*order_by, '-id')
        price_change = self.request.query_params.get('price_change')
        # month_total too, so the total above the table adds up exactly the
        # rows the table shows.
        if price_change and self.action in ('list', 'month_total'):
            if price_change not in ('up', 'down'):
                raise ValidationError({'price_change': ["Must be 'up' or 'down'."]})
            if not self.request.query_params.get('month'):
                # Comparing price direction over an unbounded date range would
                # require pulling every matching record into Python just to
                # group them — cheap for one month, not for the whole table.
                raise ValidationError({'price_change': ['Requires the month filter to also be set.']})
            comparisons = compute_price_comparisons(queryset)
            matching_ids = [rid for rid, v in comparisons.items() if v['direction'] == price_change]
            queryset = queryset.filter(id__in=matching_ids)
        return queryset

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        target = page if page is not None else queryset
        context = {
            **self.get_serializer_context(),
            'price_comparisons': compute_price_comparisons(target),
            'prior_purchase_deltas': compute_prior_purchase_deltas(target),
        }
        serializer = self.get_serializer(target, many=True, context=context)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def month_total(self, request):
        """Sum of `amount` over whatever filters are in effect, computed
        DB-side. Exists so the frontend's month-total tile no longer has to
        page through every matching record just to add them up client-side
        — that extra unbounded fetch (on top of the already-paginated list
        request) was the main cost behind the multi-second filter/page
        delay reported against this view."""
        total = self.filter_queryset(self.get_queryset()).aggregate(total=Sum('amount'))['total']
        return Response({'total': total or 0})

    @action(detail=False, methods=['post'])
    def bulk_replace(self, request):
        """Find-and-replace across every record matching a combination of
        conditions — e.g. "everything on 2026-08-15 from supplier X" is
        often the only way to pin down exactly the rows one bad delivery
        entry produced, since date alone or supplier alone usually matches
        far more than intended. `match` narrows the search (any combination
        of date/date_from/date_to/supplier/item_name — at least one
        required); `replace` says what to overwrite on every matching row
        (date and/or supplier — at least one required). Always previews the
        match count and a short sample first; only writes when
        `confirm: true` is also sent.

        Only `date` and `supplier` are replaceable — item_name/quantity/
        unit_price are typed per row on purpose (batch-editing those would
        mean overwriting a mix of different real transactions, not fixing
        one repeated mistake)."""
        match = request.data.get('match')
        replace = request.data.get('replace')
        if not isinstance(match, dict):
            raise ValidationError({'match': ['Must be an object.']})
        if not isinstance(replace, dict):
            raise ValidationError({'replace': ['Must be an object.']})

        # Parsed eagerly (not left to the queryset's lazy evaluation) so a
        # malformed date reliably surfaces as 400 here, not as an unhandled
        # exception whenever the queryset later gets evaluated.
        date_field = serializers.DateField()

        def parse_date(value, field_name):
            try:
                return date_field.to_internal_value(value)
            except serializers.ValidationError as exc:
                raise ValidationError({field_name: exc.detail})

        match_date = parse_date(match['date'], 'match.date') if match.get('date') else None
        match_date_from = parse_date(match['date_from'], 'match.date_from') if match.get('date_from') else None
        match_date_to = parse_date(match['date_to'], 'match.date_to') if match.get('date_to') else None
        if match_date_from and match_date_to and match_date_from > match_date_to:
            raise ValidationError({'match.date_from': ['must not be after match.date_to']})
        # Whitespace-only is not "no filter" by accident — normalize_item_name
        # would reduce it to '', and item_name_normalized__icontains('')
        # matches every row in scope instead of narrowing anything.
        match_item_name = (match.get('item_name') or '').strip() or None
        match_supplier = match.get('supplier') or None

        if not any([match_date, match_date_from, match_date_to, match_supplier, match_item_name]):
            raise ValidationError({'match': ['At least one match condition is required.']})

        replace_date = parse_date(replace['date'], 'replace.date') if replace.get('date') else None
        replace_supplier = replace.get('supplier') or None
        if not replace_date and not replace_supplier:
            raise ValidationError({'replace': ['At least one field to replace is required.']})

        queryset = self.get_queryset()
        if match_date:
            queryset = queryset.filter(date=match_date)
        if match_date_from:
            queryset = queryset.filter(date__gte=match_date_from)
        if match_date_to:
            queryset = queryset.filter(date__lte=match_date_to)
        if match_supplier:
            queryset = queryset.filter(supplier_id=match_supplier)
        if match_item_name:
            queryset = queryset.filter(item_name_normalized__icontains=normalize_item_name(match_item_name))

        update_fields = {}
        if replace_date:
            update_fields['date'] = replace_date
        if replace_supplier:
            new_supplier = Supplier.objects.filter(
                id=replace_supplier, organization_id=request.user.organization_id,
            ).first()
            if not new_supplier:
                raise ValidationError({'replace': ['supplier-not-found']})
            update_fields['supplier_id'] = replace_supplier

        count = queryset.count()
        if not request.data.get('confirm'):
            preview = list(
                queryset.select_related('supplier').order_by('-date', '-id')[:20].values(
                    'id', 'date', 'branch_id', 'supplier_id', 'supplier__name', 'item_name', 'quantity', 'unit_price',
                ),
            )
            return Response({'matchedCount': count, 'preview': preview})

        if count:
            # Verify neither matched rows' current months nor target replacement
            # date fall inside a closed month (月次締め).
            matched_pairs = list(queryset.values_list('branch_id', 'date'))
            branch_ids_in_match = {b for b, _ in matched_pairs}
            dates_to_check = [d for _, d in matched_pairs]
            if replace_date:
                dates_to_check.append(replace_date)
            if closed_branch_months(branch_ids_in_match, dates_to_check):
                raise PermissionDenied('month-closed')
            queryset.update(**update_fields)
            log_audit(
                organization=request.user.organization, actor=request.user,
                action='purchase.bulk_replace', target_type='purchase_record',
                summary=f'Bulk replaced {count} purchase records',
                metadata={'count': count, 'match': match, 'replace': replace},
            )
        return Response({'replacedCount': count})

    @action(detail=False, methods=['get'])
    def suggestions(self, request):
        """Item-name autocomplete for the entry row, ranked by the same
        frequency+recency score the frontend mock used, scoped to one
        supplier so unit prices stay comparable.

        Grouped in Python from one flat, already-recency-ordered fetch
        rather than a GROUP BY with a correlated per-group subquery — the
        latter took 2+ seconds against a supplier with ~2,000 records
        (no index makes a per-distinct-item-name subquery cheap at that
        scale). One bounded query is fast regardless of table growth."""
        supplier_id = request.query_params.get('supplier')
        keyword = request.query_params.get('q', '')
        if not supplier_id:
            return Response([])

        qs = self.get_queryset().filter(supplier_id=supplier_id)
        branch_id = request.user.branch_id if request.user.role != request.user.Role.ADMIN else request.query_params.get('branch')
        if branch_id and not branches_in_scope(request.user).filter(id=branch_id).exists():
            return Response([])
        if branch_id:
            qs = qs.filter(branch_id=branch_id)
        if keyword:
            qs = qs.filter(item_name__icontains=keyword)

        # Ranking only ever rewards recent activity (score caps the recency
        # bonus at 60 days back), so capping the scan at the most recent
        # 500 records per supplier changes nothing about which items rank
        # highest — it only bounds worst-case cost as the table grows.
        rows = list(qs.order_by('-date', '-id').values_list('item_name', 'date', 'unit_price')[:500])

        today = timezone.localdate()
        groups: dict[str, dict] = {}
        for item_name, date, unit_price in rows:
            group = groups.setdefault(item_name, {'use_count': 0, 'latest_date': date, 'latest_unit_price': unit_price})
            group['use_count'] += 1

        results = []
        for item_name, group in groups.items():
            days_since_latest = (today - group['latest_date']).days
            score = group['use_count'] * 20 + max(0, 60 - days_since_latest)
            results.append({
                'itemName': item_name,
                'lastUnitPrice': group['latest_unit_price'] or 0,
                'useCount': group['use_count'],
                '_score': score,
            })

        # A newly opened branch has no transactions yet, but can still use
        # the catalogue copied from another branch. Seeds are suggestions
        # only and therefore never alter reports or monthly purchasing sums.
        seeded = PurchaseItemSeed.objects.filter(
            branch_id=branch_id,
            supplier_id=supplier_id,
        )
        if keyword:
            seeded = seeded.filter(item_name__icontains=keyword)
        existing_names = set(groups)
        for seed in seeded.order_by('item_name')[:100]:
            if seed.item_name in existing_names:
                continue
            results.append({
                'itemName': seed.item_name,
                'lastUnitPrice': seed.last_unit_price,
                'useCount': 0,
                '_score': -1,
            })

        results.sort(key=lambda r: r['_score'], reverse=True)
        for r in results:
            r.pop('_score')
        return Response(results[:10])

    @action(detail=False, methods=['get'])
    def price_history(self, request):
        """Chronological unit-price history for one (branch, supplier, item)
        — kept branch-specific throughout, same as the month-over-month
        comparison, since different branches may have different negotiated
        prices with the same supplier."""
        branch_id = request.query_params.get('branch')
        supplier_id = request.query_params.get('supplier')
        item_name = request.query_params.get('item_name')
        if not branch_id or not supplier_id or not item_name:
            raise ValidationError({'branch': ['branch, supplier and item_name are all required.']})

        qs = self.get_queryset().filter(
            branch_id=branch_id, supplier_id=supplier_id,
            item_name_normalized=normalize_item_name(item_name),
        ).order_by('-date', '-id')[:100]

        return Response([
            {
                'id': r.id, 'date': r.date, 'itemName': r.item_name,
                'quantity': r.quantity, 'unitPrice': r.unit_price, 'amount': r.amount,
            }
            for r in qs
        ])

    @action(detail=False, methods=['get'])
    def supplier_comparison(self, request):
        """Cross-supplier price comparison for one item at one branch — the
        one place this feature deliberately *does* mix suppliers, since the
        entire point is letting the user pick the cheaper one."""
        branch_id = request.query_params.get('branch')
        item_name = request.query_params.get('item_name')
        if not branch_id or not item_name:
            raise ValidationError({'branch': ['branch and item_name are both required.']})

        qs = self.get_queryset().filter(
            branch_id=branch_id, item_name_normalized=normalize_item_name(item_name),
        ).select_related('supplier').order_by('-date', '-id')

        by_supplier = {}
        for r in qs:
            entry = by_supplier.setdefault(r.supplier_id, {
                'supplierId': r.supplier_id, 'supplierName': r.supplier.name,
                'latestUnitPrice': None, 'latestDate': None, 'recordCount': 0, 'prices': [],
            })
            entry['recordCount'] += 1
            if entry['latestDate'] is None:
                entry['latestUnitPrice'] = r.unit_price
                entry['latestDate'] = r.date
            entry['prices'].append(r.unit_price)

        results = []
        for entry in by_supplier.values():
            prices = entry.pop('prices')
            entry['avgUnitPrice'] = sum(prices) / len(prices) if prices else None
            results.append(entry)
        results.sort(key=lambda e: (e['latestUnitPrice'] is None, e['latestUnitPrice'] or 0))
        return Response(results)
