from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from branches.models import Branch
from common.audit import log_audit
from common.monthly_lock import assert_month_open
from common.permissions import BranchScopedQuerysetMixin, branches_in_scope
from paymentmethods.models import PaymentMethodDef

from .models import CashRegisterDefaults, DailyReport, DailyReportHistory
from .report_lock import UNLOCK_TOKEN_TTL_SECONDS, issue_unlock_token, unlock_token_is_valid
from .serializers import CashRegisterDefaultsSerializer, DailyReportHistorySerializer, DailyReportSerializer


class DailyReportViewSet(BranchScopedQuerysetMixin, viewsets.ModelViewSet):
    queryset = DailyReport.objects.all()
    serializer_class = DailyReportSerializer
    filterset_fields = ['branch', 'date']

    def _enforce_report_lock(self, date):
        """A report dated before today is locked once the org has opted in
        (set a non-blank report_unlock_password_hash) — an org that never
        configured one behaves exactly as before this feature existed."""
        org = self.request.user.organization
        if not org.report_unlock_password_hash:
            return
        if date is None or date >= timezone.localdate():
            return
        if not unlock_token_is_valid(self.request):
            raise PermissionDenied('report-locked')

    @staticmethod
    def _record_history_snapshot(report, user):
        cash = PaymentMethodDef.objects.filter(branch_id=report.branch_id, protected=True).first()
        cash_amount = Decimal(str((report.payment_amounts or {}).get(str(cash.id), 0))) if cash else Decimal(0)
        expenses = sum(Decimal(str(e.get('amount', 0) or 0)) for e in (report.expenses or []))
        DailyReportHistory.objects.create(
            branch_id=report.branch_id,
            date=report.date,
            edited_by=user,
            edited_by_name=user.username,
            person_in_charge=report.person_in_charge,
            total_revenue=report.total_revenue,
            cash_remaining=cash_amount - expenses,
            data={
                'personInCharge': str(report.person_in_charge_id) if report.person_in_charge_id else '',
                'totalRevenue': int(report.total_revenue),
                'totalCustomers': report.total_customers,
                'groupCount': report.group_count,
                'morningRevenue': int(report.morning_revenue),
                'morningCustomers': report.morning_customers,
                'morningGroupCount': report.morning_group_count,
                'paymentAmounts': report.payment_amounts or {},
                'expenses': report.expenses or [],
                'cashRegisterCounts': report.cash_register_counts or {},
                'cashRegisterFloat': report.cash_register_float or {},
                'note': report.note or '',
            },
        )

    def perform_create(self, serializer):
        target_date = serializer.validated_data.get('date')
        user = self.request.user
        branch = serializer.validated_data.get('branch')
        branch_id = branch.id if branch else user.branch_id
        assert_month_open(branch_id, target_date)
        self._enforce_report_lock(target_date)
        with transaction.atomic():
            super().perform_create(serializer)
            self._record_history_snapshot(serializer.instance, user)

    def perform_update(self, serializer):
        original_date = serializer.instance.date
        target_date = serializer.validated_data.get('date') or original_date
        assert_month_open(serializer.instance.branch_id, original_date)
        assert_month_open(serializer.instance.branch_id, target_date)
        self._enforce_report_lock(original_date)
        if target_date != original_date:
            self._enforce_report_lock(target_date)
        with transaction.atomic():
            super().perform_update(serializer)
            self._record_history_snapshot(serializer.instance, self.request.user)

    def perform_destroy(self, instance):
        assert_month_open(instance.branch_id, instance.date)
        self._enforce_report_lock(instance.date)
        super().perform_destroy(instance)

    @action(detail=False, methods=['get'])
    def previous(self, request):
        """GET /api/daily-reports/previous/?branch=<id>&date=YYYY-MM-DD —
        the most recent report strictly before `date` for the branch (a
        0-or-1 element list, same shape as the list endpoint). A new day's
        report reads its starting cash-register float from this, and the
        screen/PDF derive the prior day's carried difference from it."""
        date = request.query_params.get('date')
        if not date:
            raise ValidationError({'date': ['This field is required.']})
        qs = self.get_queryset()
        branch_id = request.query_params.get('branch')
        if branch_id:
            qs = qs.filter(branch_id=branch_id)
        try:
            report = qs.filter(date__lt=date).order_by('-date').first()
        except (ValueError, TypeError, DjangoValidationError):
            raise ValidationError({'date': ['Invalid date.']})
        return Response([self.get_serializer(report).data] if report else [])

    @action(detail=False, methods=['get'])
    def expense_suggestions(self, request):
        """Item-name autocomplete for the 报销明细 rows, ranked by frequency +
        recency. Bounded to the last 180 days of live DailyReports (instead of
        scanning every historical report + unbounded DailyReportHistory blobs)
        so memory stays flat on small servers as tenants accumulate years of data."""
        branch_id = request.query_params.get('branch')
        if request.user.role != request.user.Role.ADMIN:
            branch_id = request.user.branch_id
        keyword = request.query_params.get('q', '')
        if not branch_id:
            return Response([])
        if not branches_in_scope(request.user).filter(id=branch_id).exists():
            return Response([])

        today = timezone.localdate()
        cutoff = today - timedelta(days=180)
        records = []
        for report_date, expenses in (
            DailyReport.objects
            .filter(branch_id=branch_id, date__gte=cutoff)
            .values_list('date', 'expenses')
        ):
            for e in expenses or []:
                records.append((
                    e.get('itemName', ''),
                    e.get('amount', 0),
                    e.get('purpose', ''),
                    e.get('category', ''),
                    e.get('taxRate', ''),
                    report_date,
                ))

        by_item = {}
        for item_name, amount, purpose, category, tax_rate, rec_date in records:
            if not item_name or (keyword and keyword not in item_name):
                continue
            by_item.setdefault(item_name, []).append((amount, purpose, category, tax_rate, rec_date))

        results = []
        for item_name, entries in by_item.items():
            entries.sort(key=lambda e: e[4], reverse=True)
            latest_amount, latest_purpose, latest_category, latest_tax_rate, latest_date = entries[0]
            days_since_latest = (today - latest_date).days
            score = len(entries) * 20 + max(0, 60 - days_since_latest)
            results.append({
                'itemName': item_name,
                'lastAmount': latest_amount,
                'lastPurpose': latest_purpose,
                'lastCategory': latest_category,
                'lastTaxRate': latest_tax_rate,
                'useCount': len(entries),
                '_score': score,
            })
        results.sort(key=lambda r: r['_score'], reverse=True)
        for r in results:
            r.pop('_score')
        return Response(results[:10])


_UNLOCK_FAIL_LIMIT = 5
_UNLOCK_FAIL_WINDOW_SECONDS = 600


class ReportUnlockView(APIView):
    """POST {password} — checks it against the org's shared unlock password
    and, on success, issues a short-lived token that lets this user's next
    daily-report writes through the date lock (see report_lock.py). Failed
    attempts are rate-limited per user since this is a single shared
    secret, not an individual account password."""

    def post(self, request):
        org = request.user.organization
        if not org.report_unlock_password_hash:
            raise NotFound('report-lock-not-configured')

        fail_key = f'report-unlock-fail:{request.user.id}'
        if cache.get(fail_key, 0) >= _UNLOCK_FAIL_LIMIT:
            raise PermissionDenied('too-many-attempts')

        password = request.data.get('password') or ''
        if not check_password(password, org.report_unlock_password_hash):
            cache.set(fail_key, cache.get(fail_key, 0) + 1, _UNLOCK_FAIL_WINDOW_SECONDS)
            raise ValidationError({'password': ['incorrect-password']})

        cache.delete(fail_key)
        log_audit(
            organization=org, actor=request.user, action='report.unlock',
            target_type='organization', target_id=org.id,
            summary='Unlocked past daily report editing session',
        )
        return Response({
            'token': issue_unlock_token(request.user),
            'expires_in_seconds': UNLOCK_TOKEN_TTL_SECONDS,
        })


class CashRegisterDefaultsView(APIView):
    """GET/PATCH /api/cash-register-defaults/?branch=<id> — the branch's
    standing float default for the 5 small denominations plus its レジ固定
    金額 (expected total). `branch` is required for admin and accountant
    accounts (which aren't tied to one branch; an accountant only ever
    reads); branch/staff accounts always act on their own branch and the
    query param is ignored for them. Lazily created on first access, same
    convention as accounts.UserPreference."""

    def _resolve_branch(self, request):
        user = request.user
        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            branch_id = request.query_params.get('branch') or request.data.get('branch')
            if not branch_id:
                raise ValidationError({'branch': ['This field is required for admin accounts.']})
            branch = Branch.objects.filter(id=branch_id, organization_id=user.organization_id).first()
            if not branch:
                raise NotFound('branch-not-found')
            return branch
        if not user.branch_id:
            raise ValidationError({'branch': ['This account has no branch.']})
        return user.branch

    def get(self, request):
        branch = self._resolve_branch(request)
        defaults, _ = CashRegisterDefaults.objects.get_or_create(branch=branch)
        return Response(CashRegisterDefaultsSerializer(defaults).data)

    def patch(self, request):
        branch = self._resolve_branch(request)
        defaults, _ = CashRegisterDefaults.objects.get_or_create(branch=branch)
        serializer = CashRegisterDefaultsSerializer(defaults, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)


class DailyReportHistoryViewSet(BranchScopedQuerysetMixin, viewsets.ModelViewSet):
    """Read + create only — history is an append-only audit trail, so
    entries are never updated or deleted once saved."""

    http_method_names = ['get', 'post', 'head', 'options']
    queryset = DailyReportHistory.objects.all()
    serializer_class = DailyReportHistorySerializer
    filterset_fields = ['branch', 'date']
