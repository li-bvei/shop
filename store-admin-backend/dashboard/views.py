from datetime import date, timedelta

from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserPreference
from branches.models import Branch
from common.audit import log_audit
from common.features import org_visible_feature_enabled
from common.monthly_lock import assert_month_open
from common.permissions import BranchScopedQuerysetMixin, IsAdminRole, branches_in_scope
from dailyreports.models import CashRegisterDefaults, DailyReport
from paymentmethods.models import PaymentMethodDef
from purchasing.models import PurchaseRecord, Supplier

from .accountant_pack import (
    build_accountant_pack_zip, build_dashboard_radar, build_monthly_checklist, build_tenant_full_export_zip,
)
from .accounting_export import (
    SUPPORTED_ENCODINGS,
    SUPPORTED_FORMATS,
    build_accounting_csv_with_meta,
)
from .analysis import build_monthly_analysis, build_yearly_analysis, previous_month
from .models import MonthlyClosing, MonthlyExpense
from .serializers import MonthlyExpenseSerializer


def _pct_delta(curr, prev):
    # None, not 0.0, when there is nothing to compare against — the card
    # showed a green "↑ 0%" for a day with no report the day before.
    if not prev:
        return None
    return round((curr - prev) / prev * 100, 1)


def _user_locale(user):
    """The insight text below is baked into a single plain-language string
    server-side (unlike, say, weekday names, which come back as both
    nameZh/nameJa for the frontend to pick from) — a branch name inside one
    of those messages has to already be in the right language. `UserPreference`
    is this account's own already-synced-across-devices language setting
    (`/api/auth/preference/`); read-only here, never created as a side
    effect of an unrelated GET."""
    return UserPreference.objects.filter(user=user).values_list('locale', flat=True).first() or 'zh'


class DashboardSummaryView(APIView):
    """Real aggregation over DailyReport/PurchaseRecord — admins see every
    branch combined (or a single branch when ?branch=<id> is passed), branch
    accounts always see only their own. `branchRevenueToday` stays org-wide
    for admin/accountant so the Dashboard store leaderboard remains a live
    in-place store switcher even while inspecting one store."""

    def get(self, request):
        user = request.user
        today = timezone.localdate()
        yesterday = today - timedelta(days=1)

        scoped_branch_ids = _resolve_branch_scope(request)
        reports = DailyReport.objects.filter(branch_id__in=scoped_branch_ids)
        purchases = PurchaseRecord.objects.filter(branch_id__in=scoped_branch_ids)

        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            org_reports_today = DailyReport.objects.filter(
                branch__organization_id=user.organization_id, date=today,
            )
        else:
            org_reports_today = DailyReport.objects.filter(
                branch_id=user.branch_id, date=today,
            )

        # Single GROUP BY query over the 14-day window (replaces 32+ per-day
        # aggregate queries that ran on every dashboard load).
        window_start = today - timedelta(days=13)
        by_date = {
            row['date']: (row['rev'] or 0, row['cust'] or 0)
            for row in reports.filter(date__gte=window_start, date__lte=today)
            .values('date')
            .annotate(rev=Sum('total_revenue'), cust=Sum('total_customers'))
        }

        today_revenue, today_customers = by_date.get(today, (0, 0))
        yesterday_revenue, yesterday_customers = by_date.get(yesterday, (0, 0))

        today_avg_spend = round(today_revenue / today_customers) if today_customers else 0
        yesterday_avg_spend = round(yesterday_revenue / yesterday_customers) if yesterday_customers else 0

        this_month_start = today.replace(day=1)
        last_month_end = this_month_start - timedelta(days=1)
        last_month_start = last_month_end.replace(day=1)

        monthly_purchasing = purchases.filter(
            date__gte=this_month_start, date__lte=today,
        ).aggregate(s=Sum('amount'))['s'] or 0
        last_month_purchasing = purchases.filter(
            date__gte=last_month_start, date__lte=last_month_end,
        ).aggregate(s=Sum('amount'))['s'] or 0

        revenue_trend = []
        for i in range(13, -1, -1):
            d = today - timedelta(days=i)
            rev, _ = by_date.get(d, (0, 0))
            revenue_trend.append({'date': d.isoformat(), 'revenue': rev})

        branch_revenue_today = [
            {'branchId': row['branch_id'], 'revenue': row['revenue']}
            for row in org_reports_today.values('branch_id').annotate(revenue=Sum('total_revenue')).order_by('-revenue')
        ]

        return Response({
            'todayRevenue': today_revenue,
            'todayRevenueDeltaPct': _pct_delta(today_revenue, yesterday_revenue),
            'customerCount': today_customers,
            'customerCountDelta': today_customers - yesterday_customers,
            'avgSpend': today_avg_spend,
            'avgSpendDeltaPct': _pct_delta(today_avg_spend, yesterday_avg_spend),
            'monthlyPurchasing': monthly_purchasing,
            'monthlyPurchasingDeltaPct': _pct_delta(monthly_purchasing, last_month_purchasing),
            'revenueTrend': revenue_trend,
            'branchRevenueToday': branch_revenue_today,
        })


class MonthlyAnalysisView(APIView):
    """GET /api/dashboard/monthly-analysis/?month=YYYY-MM&branch=<id>

    admin with no branch param sees every branch combined; admin with a
    branch param sees just that one. branch accounts always see their own
    branch only — a mismatched or missing branch param from a branch
    account is corrected to their own, never honored as an escalation.
    staff gets 403 via the project-wide DenyStaffRole default (this view
    declares no permission_classes override, so it inherits that)."""

    def get(self, request):
        user = request.user
        month_param = request.query_params.get('month')
        if not month_param:
            raise ValidationError({'month': ['Required, format YYYY-MM.']})
        try:
            year_str, month_str = month_param.split('-')
            year, month = int(year_str), int(month_str)
            if not (1 <= month <= 12):
                raise ValueError
        except ValueError:
            raise ValidationError({'month': ['Must be in YYYY-MM format.']})

        branch_param = request.query_params.get('branch')
        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            org_branches = Branch.objects.filter(organization_id=user.organization_id)
            if branch_param:
                if not org_branches.filter(id=branch_param).exists():
                    raise ValidationError({'branch': ['Unknown branch.']})
                branch_ids = [branch_param]
                is_admin_all_branches = False
            else:
                branch_ids = list(org_branches.values_list('id', flat=True))
                is_admin_all_branches = True
        else:
            # A branch account can never see another branch's data, even by
            # explicitly requesting it — the param is silently corrected,
            # not honored or rejected as an error, since "just show me my
            # own data" is what the UI actually asked for either way.
            branch_ids = [user.branch_id]
            is_admin_all_branches = False

        org = user.organization
        include_wages_total = (
            org_visible_feature_enabled(org, 'wages')
            and org_visible_feature_enabled(org, 'wages_total')
        )
        include_tax = org_visible_feature_enabled(org, 'tax')
        result = build_monthly_analysis(
            branch_ids=branch_ids, year=year, month=month, is_admin_all_branches=is_admin_all_branches,
            locale=_user_locale(user),
            include_wages_total=include_wages_total,
            include_tax=include_tax,
        )
        return Response(result)


class YearlyAnalysisView(APIView):
    """GET /api/dashboard/yearly-analysis/?year=YYYY&branch=<id>

    Same scoping rules as MonthlyAnalysisView (admin with no branch param
    sees every branch combined; branch accounts always see only their own,
    regardless of what's requested)."""

    def get(self, request):
        user = request.user
        year_param = request.query_params.get('year')
        if not year_param:
            raise ValidationError({'year': ['Required, format YYYY.']})
        try:
            year = int(year_param)
            if not (1 <= year <= 9999):
                raise ValueError
        except ValueError:
            raise ValidationError({'year': ['Must be a 4-digit year.']})

        branch_param = request.query_params.get('branch')
        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            org_branches = Branch.objects.filter(organization_id=user.organization_id)
            if branch_param:
                if not org_branches.filter(id=branch_param).exists():
                    raise ValidationError({'branch': ['Unknown branch.']})
                branch_ids = [branch_param]
                is_admin_all_branches = False
            else:
                branch_ids = list(org_branches.values_list('id', flat=True))
                is_admin_all_branches = True
        else:
            branch_ids = [user.branch_id]
            is_admin_all_branches = False

        org = user.organization
        include_wages_total = (
            org_visible_feature_enabled(org, 'wages')
            and org_visible_feature_enabled(org, 'wages_total')
        )
        include_tax = org_visible_feature_enabled(org, 'tax')
        result = build_yearly_analysis(
            branch_ids=branch_ids, year=year, is_admin_all_branches=is_admin_all_branches,
            locale=_user_locale(user),
            include_wages_total=include_wages_total,
            include_tax=include_tax,
        )
        return Response(result)


class MonthlyExpenseViewSet(BranchScopedQuerysetMixin, viewsets.ModelViewSet):
    """CRUD for monthly fixed / non-daily-report expenses (rent, utilities,
    platform fees, subscriptions, etc.), scoped to the user's organization /
    branch. Includes `copy_previous` to copy recurring items from the prior month."""

    queryset = MonthlyExpense.objects.all()
    serializer_class = MonthlyExpenseSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        month_param = self.request.query_params.get('month')
        if month_param:
            try:
                month_date = date.fromisoformat(f'{month_param}-01') if len(month_param) == 7 else date.fromisoformat(month_param).replace(day=1)
            except ValueError:
                return qs.none()
            qs = qs.filter(month=month_date)
        branch_param = self.request.query_params.get('branch')
        if branch_param and self.request.user.role in (self.request.user.Role.ADMIN, self.request.user.Role.ACCOUNTANT):
            qs = qs.filter(branch_id=branch_param)
        category_param = self.request.query_params.get('category')
        if category_param:
            qs = qs.filter(category=category_param)
        return qs

    def perform_create(self, serializer):
        branch = serializer.validated_data.get('branch')
        branch_id = branch.id if branch else self.request.user.branch_id
        assert_month_open(branch_id, serializer.validated_data.get('month'))
        super().perform_create(serializer)

    def perform_update(self, serializer):
        original_month = serializer.instance.month
        target_month = serializer.validated_data.get('month') or original_month
        assert_month_open(serializer.instance.branch_id, original_month)
        assert_month_open(serializer.instance.branch_id, target_month)
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        assert_month_open(instance.branch_id, instance.month)
        super().perform_destroy(instance)

    @action(detail=False, methods=['post'])
    def copy_previous(self, request):
        """POST /api/monthly-expenses/copy_previous/ {month: 'YYYY-MM', branch?: id}

        Copies `is_recurring=True` items from the previous month into `month`,
        skipping items whose `(branch, category, name)` already exists in the
        target month so re-clicking is safe and idempotent."""
        raw_month = (request.data.get('month') or '').strip()
        try:
            year_s, month_s = raw_month.split('-')
            year, month_num = int(year_s), int(month_s)
            target_month = date(year, month_num, 1)
        except (ValueError, AttributeError):
            raise ValidationError({'month': ['Required, format YYYY-MM.']})

        prev_y, prev_m = previous_month(year, month_num)
        prev_month = date(prev_y, prev_m, 1)

        user = request.user
        if user.role == user.Role.ADMIN:
            branch_param = request.data.get('branch')
            allowed = branches_in_scope(user)
            if branch_param:
                if not allowed.filter(id=branch_param).exists():
                    raise ValidationError({'branch': ['branch-outside-organization']})
                branch_ids = [branch_param]
            else:
                branch_ids = list(allowed.values_list('id', flat=True))
        else:
            branch_ids = [user.branch_id]

        for bid in branch_ids:
            assert_month_open(bid, target_month)

        source_rows = list(
            MonthlyExpense.objects.filter(
                branch_id__in=branch_ids, month=prev_month, is_recurring=True,
            ),
        )
        existing_keys = set(
            MonthlyExpense.objects.filter(branch_id__in=branch_ids, month=target_month)
            .values_list('branch_id', 'category', 'name'),
        )
        to_create = [
            MonthlyExpense(
                branch_id=row.branch_id,
                month=target_month,
                category=row.category,
                name=row.name,
                amount=row.amount,
                tax_rate=row.tax_rate,
                is_recurring=True,
                note=row.note,
                updated_by=user,
            )
            for row in source_rows
            if (row.branch_id, row.category, row.name) not in existing_keys
        ]
        with transaction.atomic():
            MonthlyExpense.objects.bulk_create(to_create)
        return Response({'copiedCount': len(to_create)})


class AccountingExportView(APIView):
    """GET /api/dashboard/accounting-export/?month=YYYY-MM&branch=<id>&software=freee|mf|yayoi&encoding=utf8|sjis

    Streams an import-ready CSV of monthly journal entries (sales, daily
    expenses, purchases, and monthly fixed expenses) for freee, Money Forward,
    or Yayoi Kaikei. Uses `software` rather than `format` because DRF reserves
    `?format=` for renderer content negotiation."""

    def get(self, request):
        user = request.user
        month_param = (request.query_params.get('month') or '').strip()
        try:
            year_s, month_s = month_param.split('-')
            year, month_num = int(year_s), int(month_s)
            if not (1 <= month_num <= 12):
                raise ValueError
        except ValueError:
            raise ValidationError({'month': ['Required, format YYYY-MM.']})

        fmt = (request.query_params.get('software') or 'freee').strip().lower()
        if fmt not in SUPPORTED_FORMATS:
            raise ValidationError({'software': [f'Must be one of: {", ".join(SUPPORTED_FORMATS)}']})

        encoding = (request.query_params.get('encoding') or ('sjis' if fmt == 'yayoi' else 'utf8')).strip().lower()
        if encoding not in SUPPORTED_ENCODINGS:
            raise ValidationError({'encoding': [f'Must be one of: {", ".join(SUPPORTED_ENCODINGS)}']})

        branch_param = request.query_params.get('branch')
        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            org_branches = Branch.objects.filter(organization_id=user.organization_id)
            if branch_param:
                if not org_branches.filter(id=branch_param).exists():
                    raise ValidationError({'branch': ['Unknown branch.']})
                branch_ids = [branch_param]
            else:
                branch_ids = list(org_branches.values_list('id', flat=True))
        else:
            branch_ids = [user.branch_id]

        include_tax = org_visible_feature_enabled(request.user.organization, 'tax')
        csv_bytes, is_lossy = build_accounting_csv_with_meta(
            branch_ids=branch_ids,
            year=year,
            month=month_num,
            fmt=fmt,
            encoding=encoding,
            include_tax=include_tax,
        )
        charset = 'shift_jis' if encoding == 'sjis' else 'utf-8'
        filename = f'journal_{fmt}_{year}-{month_num:02d}.csv'
        response = HttpResponse(csv_bytes, content_type=f'text/csv; charset={charset}')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        if is_lossy:
            response['X-Encoding-Lossy'] = '1'
            response['Access-Control-Expose-Headers'] = 'X-Encoding-Lossy, Content-Disposition'
        return response


def _resolve_branch_scope(request):
    user = request.user
    branch_param = request.query_params.get('branch') or (
        request.data.get('branch') if isinstance(request.data, dict) else None
    )
    if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
        org_branches = Branch.objects.filter(organization_id=user.organization_id)
        if branch_param:
            if not org_branches.filter(id=branch_param).exists():
                raise ValidationError({'branch': ['Unknown branch.']})
            return [branch_param]
        return list(org_branches.values_list('id', flat=True))
    return [user.branch_id]


def _parse_month_param(raw: str):
    try:
        year_s, month_s = (raw or '').strip().split('-')
        year, month_num = int(year_s), int(month_s)
        if not (1 <= month_num <= 12):
            raise ValueError
        return year, month_num, date(year, month_num, 1)
    except ValueError:
        raise ValidationError({'month': ['Required, format YYYY-MM.']})


class MonthlyClosingView(APIView):
    """GET / POST /api/dashboard/monthly-closing/ — manage month-end book
    closing (月次締め) and tax-accountant handoff notes."""

    def _closing_response(self, year, month_num, month_start, branch_ids):
        rows = {
            c.branch_id: c
            for c in MonthlyClosing.objects.filter(branch_id__in=branch_ids, month=month_start)
            .select_related('closed_by', 'reopened_by')
        }
        items = []
        for bid in branch_ids:
            c = rows.get(bid)
            items.append({
                'branchId': bid,
                'month': f'{year}-{month_num:02d}',
                'status': c.status if c else MonthlyClosing.Status.OPEN,
                'accountantNote': c.accountant_note if c else '',
                'closedBy': c.closed_by.username if (c and c.closed_by_id) else None,
                'closedAt': c.closed_at.isoformat() if (c and c.closed_at) else None,
                'reopenedBy': c.reopened_by.username if (c and c.reopened_by_id) else None,
                'reopenedAt': c.reopened_at.isoformat() if (c and c.reopened_at) else None,
                'reopenReason': c.reopen_reason if c else '',
            })
        all_closed = bool(items) and all(i['status'] == MonthlyClosing.Status.CLOSED for i in items)
        any_closed = any(i['status'] == MonthlyClosing.Status.CLOSED for i in items)
        return Response({
            'month': f'{year}-{month_num:02d}',
            'allClosed': all_closed,
            'anyClosed': any_closed,
            'items': items,
        })

    def get(self, request):
        year, month_num, month_start = _parse_month_param(request.query_params.get('month', ''))
        branch_ids = _resolve_branch_scope(request)
        return self._closing_response(year, month_num, month_start, branch_ids)

    def post(self, request):
        if request.user.role != request.user.Role.ADMIN:
            raise ValidationError({'detail': ['admin-only']})
        data = request.data if isinstance(request.data, dict) else {}
        year, month_num, month_start = _parse_month_param(data.get('month', ''))
        action_name = (data.get('action') or '').strip()
        if action_name not in ('close', 'reopen', 'note'):
            raise ValidationError({'action': ['Must be close, reopen or note.']})
        branch_ids = _resolve_branch_scope(request)
        now = timezone.now()

        with transaction.atomic():
            for bid in branch_ids:
                closing, _ = MonthlyClosing.objects.select_for_update().get_or_create(
                    branch_id=bid, month=month_start,
                )
                if action_name == 'close':
                    closing.status = MonthlyClosing.Status.CLOSED
                    closing.closed_by = request.user
                    closing.closed_at = now
                    if 'accountant_note' in data:
                        closing.accountant_note = (data.get('accountant_note') or '').strip()
                    closing.save()
                elif action_name == 'reopen':
                    reason = (data.get('reason') or '').strip()
                    if not reason:
                        raise ValidationError({'reason': ['reason-required']})
                    closing.status = MonthlyClosing.Status.OPEN
                    closing.reopened_by = request.user
                    closing.reopened_at = now
                    closing.reopen_reason = reason[:255]
                    closing.save()
                elif action_name == 'note':
                    closing.accountant_note = (data.get('accountant_note') or '').strip()
                    closing.save(update_fields=['accountant_note', 'updated_at'])

            if action_name in ('close', 'reopen'):
                log_audit(
                    organization=request.user.organization,
                    actor=request.user,
                    action=f'month.{action_name}',
                    target_type='monthly_closing',
                    target_id=f'{year}-{month_num:02d}',
                    summary=f'{year}-{month_num:02d} ({len(branch_ids)} branches)'
                    + (f' - {data.get("reason", "").strip()}' if action_name == 'reopen' else ''),
                    metadata={'branches': branch_ids, 'month': f'{year}-{month_num:02d}'},
                )
        return self._closing_response(year, month_num, month_start, branch_ids)


class MonthlyChecklistView(APIView):
    """GET /api/dashboard/monthly-checklist/?month=YYYY-MM&branch=<id>"""

    def get(self, request):
        year, month_num, _ = _parse_month_param(request.query_params.get('month', ''))
        branch_ids = _resolve_branch_scope(request)
        return Response(build_monthly_checklist(
            branch_ids=branch_ids, year=year, month=month_num,
            include_tax=org_visible_feature_enabled(request.user.organization, 'tax'),
        ))


class AccountantPackView(APIView):
    """GET /api/dashboard/accountant-pack/?month=YYYY-MM&branch=<id>&software=freee|mf|yayoi&encoding=utf8|sjis"""

    def get(self, request):
        year, month_num, _ = _parse_month_param(request.query_params.get('month', ''))
        fmt = (request.query_params.get('software') or 'freee').strip().lower()
        if fmt not in SUPPORTED_FORMATS:
            raise ValidationError({'software': [f'Must be one of: {", ".join(SUPPORTED_FORMATS)}']})
        encoding = (request.query_params.get('encoding') or ('sjis' if fmt == 'yayoi' else 'utf8')).strip().lower()
        if encoding not in SUPPORTED_ENCODINGS:
            raise ValidationError({'encoding': [f'Must be one of: {", ".join(SUPPORTED_ENCODINGS)}']})
        branch_ids = _resolve_branch_scope(request)
        zip_bytes = build_accountant_pack_zip(
            organization=request.user.organization,
            branch_ids=branch_ids, year=year, month=month_num, fmt=fmt, encoding=encoding,
        )
        filename = f'accountant_pack_{fmt}_{year}-{month_num:02d}.zip'
        resp = HttpResponse(zip_bytes, content_type='application/zip')
        resp['Content-Disposition'] = f'attachment; filename="{filename}"'
        return resp


class TenantFullExportView(APIView):
    """GET /api/dashboard/tenant-export/ — full tenant backup ZIP (admin only)."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        org = request.user.organization
        zip_bytes = build_tenant_full_export_zip(organization=org)
        today_str = timezone.localdate().isoformat()
        resp = HttpResponse(zip_bytes, content_type='application/zip')
        resp['Content-Disposition'] = f'attachment; filename="store_backup_{org.code}_{today_str}.zip"'
        return resp


class DashboardRadarView(APIView):
    """GET /api/dashboard/radar/ — actionable daily/monthly alerts & target progress."""

    def get(self, request):
        branch_ids = _resolve_branch_scope(request)
        return Response(build_dashboard_radar(organization=request.user.organization, branch_ids=branch_ids))


class OnboardingStatusView(APIView):
    """GET /api/dashboard/onboarding-status/ — 5-step setup checklist for new shops."""

    def get(self, request):
        org = request.user.organization
        branch_ids = _resolve_branch_scope(request)
        has_daily_report = DailyReport.objects.filter(branch_id__in=branch_ids).exists()
        has_supplier = Supplier.objects.filter(organization=org).exists()
        has_fixed_expense = MonthlyExpense.objects.filter(branch_id__in=branch_ids).exists()
        has_register_target = CashRegisterDefaults.objects.filter(
            branch_id__in=branch_ids, expected_total__gt=0,
        ).exists()
        has_fee_or_custom_pm = PaymentMethodDef.objects.filter(
            branch_id__in=branch_ids,
        ).filter(fee_rate__gt=0).exists() or PaymentMethodDef.objects.filter(
            branch_id__in=branch_ids, custom_name__gt='',
        ).exists()
        steps = [
            {'key': 'paymentMethods', 'done': has_fee_or_custom_pm, 'route': '/settings'},
            {'key': 'registerFloat', 'done': has_register_target, 'route': '/daily-report'},
            {'key': 'suppliers', 'done': has_supplier, 'route': '/suppliers'},
            {'key': 'fixedExpenses', 'done': has_fixed_expense, 'route': '/monthly-analysis'},
            {'key': 'firstDailyReport', 'done': has_daily_report, 'route': '/daily-report'},
        ]
        completed = sum(1 for s in steps if s['done'])
        return Response({
            'completed': completed,
            'total': len(steps),
            'allDone': completed == len(steps),
            'steps': steps,
        })
