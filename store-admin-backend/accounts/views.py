from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.generics import RetrieveAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import AuthenticationFailed, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from common.accounting import INVOICE_NUMBER_RE
from common.audit import log_audit
from common.features import FEATURE_REGISTRY, enabled_features_for_org
from common.permissions import EnforceReadOnlyRolesAndSubscription, IsAdminRole
from organizations.demo import DEMO_ORG_CODE, is_demo_organization
from organizations.demo_session import (
    close_demo_session,
    create_demo_session,
    maybe_reset_demo_before_login,
    validate_and_touch_demo_session,
)
from organizations.models import AuditLog

from .models import User, UserPreference
from .serializers import (
    MeSerializer, OrganizationScopedTokenObtainPairSerializer, UserPreferenceSerializer, UserSerializer,
)
from .services import guard_account_deactivation, guard_account_deletion, validate_new_password
from .throttling import LoginAccountThrottle, LoginIpThrottle


_DEMO_ROLE_USERNAMES = {
    'admin': 'demo-admin',
    'branch': 'demo-branch',
    'staff': 'demo-staff',
    'accountant': 'demo-accountant',
}


class OrganizationScopedTokenObtainPairView(TokenObtainPairView):
    serializer_class = OrganizationScopedTokenObtainPairSerializer
    throttle_classes = [LoginIpThrottle, LoginAccountThrottle]

    def post(self, request, *args, **kwargs):
        username = ''
        if isinstance(request.data, dict):
            username = str(request.data.get('username') or '').strip()
        if username and (
            username in _DEMO_ROLE_USERNAMES.values()
            or User.objects.filter(username=username, organization__code=DEMO_ORG_CODE).exists()
        ):
            maybe_reset_demo_before_login()
        return super().post(request, *args, **kwargs)


class VersionedTokenRefreshSerializer(TokenRefreshSerializer):
    """Validates `token_version`, organization suspension, and (for demo users)
    `demo_sid` before issuing a fresh access token, and preserves those claims."""

    def validate(self, attrs):
        refresh = self.token_class(attrs['refresh'])
        user_id = refresh.get('user_id')
        user = User.objects.select_related('organization').filter(pk=user_id, is_active=True).first()
        if not user:
            raise AuthenticationFailed('token-revoked', code='token_revoked')
        token_version = refresh.get('tv', 1)
        if token_version != (user.token_version or 1):
            raise AuthenticationFailed('token-revoked', code='token_revoked')
        if not user.is_superuser and user.organization.effective_subscription_status == 'suspended':
            raise AuthenticationFailed('organization-suspended', code='organization_suspended')
        if not user.is_superuser and is_demo_organization(user.organization):
            validate_and_touch_demo_session(refresh.get('demo_sid'))
        access = refresh.access_token
        access['tv'] = user.token_version or 1
        if refresh.get('demo_sid'):
            access['demo_sid'] = refresh.get('demo_sid')
        return {'access': str(access)}


class VersionedTokenRefreshView(TokenRefreshView):
    serializer_class = VersionedTokenRefreshSerializer


class DemoLoginView(APIView):
    """POST /api/public/demo-login/ — one-click passwordless entry into the
    isolated `demo-showcase` tenant so prospective shops can explore HQ admin,
    single-branch manager, staff, or accountant perspectives before signing up."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginIpThrottle]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        role_key = str(data.get('role') or 'admin').strip().lower()
        target_username = _DEMO_ROLE_USERNAMES.get(role_key)
        if not target_username:
            raise ValidationError({'role': ['invalid-demo-role']})

        maybe_reset_demo_before_login()

        demo_user = (
            User.objects
            .select_related('organization')
            .filter(
                username=target_username,
                is_active=True,
                organization__code=DEMO_ORG_CODE,
                organization__active=True,
            )
            .first()
        )
        if not demo_user:
            raise NotFound('demo-not-available')
        refresh = OrganizationScopedTokenObtainPairSerializer.get_token(demo_user)
        refresh['demo_sid'] = create_demo_session()
        return Response({
            'refresh': str(refresh),
            'access': str(refresh.access_token),
        })


class DemoLeaveView(APIView):
    """POST /api/public/demo-leave/ — signals that a demo visitor logged out
    or closed their tab (`pagehide` keepalive). Always returns 204."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        explicit = bool(data.get('explicit', True))
        sid = data.get('demo_sid')
        if not sid:
            auth_header = request.META.get('HTTP_AUTHORIZATION', '')
            if auth_header.startswith('Bearer '):
                raw_token = auth_header[7:].strip()
                try:
                    token = AccessToken(raw_token)
                    sid = token.get('demo_sid')
                except TokenError:
                    try:
                        token = RefreshToken(raw_token)
                        sid = token.get('demo_sid')
                    except TokenError:
                        sid = None
        close_demo_session(sid, explicit=explicit)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(RetrieveAPIView):
    # Every role, including staff, needs this right after login to learn
    # who it is — explicitly opts out of the project-wide DenyStaffRole
    # default (see REST_FRAMEWORK.DEFAULT_PERMISSION_CLASSES).
    permission_classes = [IsAuthenticated]
    serializer_class = MeSerializer

    def get_object(self):
        return self.request.user


class OrganizationView(APIView):
    """The caller's own tenant. Every role may read it (the customer-facing
    loyalty pages need the brand logo); only an admin may change the
    display name / logo."""

    permission_classes = [IsAuthenticated, EnforceReadOnlyRolesAndSubscription]

    def get(self, request):
        return Response(_org_body(request.user.organization))

    def patch(self, request):
        if request.user.role != request.user.Role.ADMIN:
            raise PermissionDenied('admin-only')
        org = request.user.organization
        update_fields = ['updated_at']
        for field in (
            'name_zh', 'name_ja', 'logo_url',
            'postal_code', 'address', 'phone', 'invoice_number', 'representative',
            'bank_name', 'bank_name_furigana', 'branch_name', 'branch_name_furigana',
            'account_type', 'account_number', 'account_holder_furigana', 'stamp_url',
        ):
            if field in request.data:
                setattr(org, field, (request.data[field] or '').strip())
                update_fields.append(field)
        if 'logo_url' in request.data:
            org.logo_url = _clean_logo(org.logo_url)
        if 'stamp_url' in request.data:
            org.stamp_url = _clean_logo(org.stamp_url, field_name='stamp_url')
        if 'invoice_number' in request.data and org.invoice_number:
            inv = org.invoice_number.upper()
            if not INVOICE_NUMBER_RE.match(inv):
                raise ValidationError({'invoice_number': ['invalid-invoice-number']})
            org.invoice_number = inv
        if 'report_unlock_password' in request.data:
            password = (request.data['report_unlock_password'] or '').strip()
            if password and len(password) < 4:
                raise ValidationError({'report_unlock_password': ['too-short']})
            # Empty string explicitly clears it — that's how an admin turns
            # the lock feature back off for the org (see report_lock.py).
            org.report_unlock_password_hash = make_password(password) if password else ''
            update_fields.append('report_unlock_password_hash')
        if 'hidden_features' in request.data:
            raw_hidden = request.data.get('hidden_features')
            if not isinstance(raw_hidden, list):
                raise ValidationError({'hidden_features': ['Must be a list of feature keys.']})
            unknown = [k for k in raw_hidden if k not in FEATURE_REGISTRY]
            if unknown:
                raise ValidationError({'hidden_features': [f'unknown-feature:{k}' for k in unknown]})
            org.hidden_features = sorted(set(raw_hidden))
            update_fields.append('hidden_features')
        try:
            org.full_clean(exclude=['code'])
        except DjangoValidationError as exc:
            raise ValidationError(exc.message_dict)
        org.save(update_fields=update_fields)
        if 'hidden_features' in request.data or 'report_unlock_password' in request.data:
            log_audit(
                organization=org, actor=request.user, action='org.settings_update',
                target_type='organization', target_id=org.id,
                summary='Updated organization settings',
                metadata={'fields': [f for f in update_fields if f != 'updated_at']},
            )
        return Response(_org_body(org))


# A logo is either a link the chain hosts, or a small inline image the admin
# uploaded in Settings (the frontend resizes it to ≤256px before encoding).
_LOGO_MAX_LEN = 500_000  # ~365KB of image once base64 is decoded


def _clean_logo(value, field_name='logo_url'):
    if not value:
        return ''
    if value.startswith(('http://', 'https://')):
        return value
    if value.startswith('data:image/'):
        if len(value) > _LOGO_MAX_LEN:
            raise ValidationError({field_name: ['image-too-large']})
        return value
    raise ValidationError({field_name: ['must-be-an-image-or-https-url']})


def _org_body(org):
    return {
        'code': org.code,
        'name_zh': org.name_zh,
        'name_ja': org.name_ja,
        'logo_url': org.logo_url,
        'postal_code': org.postal_code,
        'address': org.address,
        'phone': org.phone,
        'invoice_number': org.invoice_number,
        'representative': org.representative,
        'bank_name': org.bank_name,
        'bank_name_furigana': org.bank_name_furigana,
        'branch_name': org.branch_name,
        'branch_name_furigana': org.branch_name_furigana,
        'account_type': org.account_type,
        'account_number': org.account_number,
        'account_holder_furigana': org.account_holder_furigana,
        'stamp_url': org.stamp_url,
        'report_unlock_password_set': bool(org.report_unlock_password_hash),
        'entitled_features': enabled_features_for_org(org.id),
        'hidden_features': list(org.hidden_features or []),
        'plan': org.plan,
        'subscription_status': org.effective_subscription_status,
        'expires_at': org.expires_at.isoformat() if org.expires_at else None,
    }


class PreferenceView(APIView):
    """Self-service UI preferences (locale/theme) — every account reads and
    writes only its own row, created lazily on first access so there's no
    seed step every account needs to go through first."""

    permission_classes = [IsAuthenticated]
    allow_accountant_write = True
    allow_expired_write = True

    def get(self, request):
        preference, _ = UserPreference.objects.get_or_create(user=request.user)
        return Response(UserPreferenceSerializer(preference).data)

    def patch(self, request):
        preference, _ = UserPreference.objects.get_or_create(user=request.user)
        serializer = UserPreferenceSerializer(preference, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class UserViewSet(viewsets.ModelViewSet):
    """Account management — admin only, and scoped to the admin's own
    Organization: an admin can only ever see, create, edit, reset the
    password of, or delete accounts belonging to its own Organization,
    never another customer's. Mirrors the frontend's 账号管理, plus a
    reset_password action for forcing a new password onto any account
    without knowing the old one."""

    serializer_class = UserSerializer
    permission_classes = [IsAdminRole]

    def get_queryset(self):
        # is_superuser=False: a platform superuser account can belong to an
        # Organization (see organizations.views.PlatformOrganizationUsersView)
        # without being manageable by that org's own admin — it must never
        # show up in, or be editable from, a regular org's account list.
        return User.objects.filter(organization_id=self.request.user.organization_id, is_superuser=False)

    def perform_create(self, serializer):
        created = serializer.save(organization=self.request.user.organization)
        log_audit(
            organization=self.request.user.organization, actor=self.request.user,
            action='account.create', target_type='user', target_id=created.id,
            summary=f'{created.username} ({created.role})',
        )

    def perform_destroy(self, instance):
        guard_account_deletion(instance, acting_user=self.request.user)
        log_audit(
            organization=self.request.user.organization, actor=self.request.user,
            action='account.delete', target_type='user', target_id=instance.id,
            summary=f'{instance.username} ({instance.role})',
        )
        instance.delete()

    @action(detail=True, methods=['post'])
    def reset_password(self, request, pk=None):
        user = self.get_object()
        new_password = request.data.get('password', '')
        validate_new_password(new_password, user=user)
        user.set_password(new_password)
        user.token_version = (user.token_version or 1) + 1
        user.save(update_fields=['password', 'token_version'])
        log_audit(
            organization=self.request.user.organization, actor=self.request.user,
            action='account.reset_password', target_type='user', target_id=user.id,
            summary=user.username,
        )
        return Response({'status': 'ok'})

    @action(detail=True, methods=['post'])
    def set_active(self, request, pk=None):
        """Enable / disable an account. A disabled account can't log in and
        its live tokens stop working right away."""
        user = self.get_object()
        is_active = bool(request.data.get('is_active'))
        guard_account_deactivation(user, is_active, acting_user=request.user)
        user.is_active = is_active
        user.save(update_fields=['is_active'])
        log_audit(
            organization=self.request.user.organization, actor=self.request.user,
            action='account.set_active', target_type='user', target_id=user.id,
            summary=f'{user.username} -> {"active" if is_active else "inactive"}',
            metadata={'is_active': is_active},
        )
        return Response(UserSerializer(user, context={'request': request}).data)


class ChangePasswordView(APIView):
    """Self-service — any authenticated account changes its own password,
    old password required."""

    permission_classes = [IsAuthenticated]
    allow_accountant_write = True
    allow_expired_write = True

    def post(self, request):
        old_password = request.data.get('old_password', '')
        new_password = request.data.get('new_password', '')
        user = request.user
        if not user.check_password(old_password):
            raise ValidationError({'old_password': ['invalid-old-password']})
        try:
            validate_new_password(new_password, user=user)
        except ValidationError as exc:
            # Same shape as every other error this endpoint raises: a
            # `new_password` key, not `password` — validate_new_password is
            # shared across endpoints that each name the field differently.
            raise ValidationError({'new_password': exc.detail.get('password', exc.detail)})
        user.set_password(new_password)
        user.token_version = (user.token_version or 1) + 1
        user.save(update_fields=['password', 'token_version'])
        # Mint a fresh token pair for the caller so self-service password
        # changes don't immediately kick the current session out on next click.
        refresh = OrganizationScopedTokenObtainPairSerializer.get_token(user)
        if request.auth and hasattr(request.auth, 'get') and request.auth.get('demo_sid'):
            refresh['demo_sid'] = request.auth.get('demo_sid')
        return Response({
            'status': 'ok',
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        })


class AuditLogListView(APIView):
    """GET /api/audit-logs/?action=... — recent immutable audit entries for
    the caller's own Organization (admin only)."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        qs = AuditLog.objects.filter(organization_id=request.user.organization_id)
        action_filter = (request.query_params.get('action') or '').strip()
        if action_filter:
            qs = qs.filter(action=action_filter)
        rows = qs[:200]
        return Response([
            {
                'id': row.id,
                'actor': row.actor_username,
                'action': row.action,
                'target_type': row.target_type,
                'target_id': row.target_id,
                'summary': row.summary,
                'metadata': row.metadata,
                'created_at': row.created_at.isoformat(),
            }
            for row in rows
        ])
