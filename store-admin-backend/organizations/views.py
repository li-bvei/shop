import re
from datetime import date

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User, UserPreference
from accounts.services import guard_account_deactivation, guard_account_deletion, validate_new_password
from branches.models import Branch
from branches.services import guard_branch_deletion
from common.audit import log_audit
from common.features import FEATURE_REGISTRY, feature_state_for_org
from common.permissions import IsPlatformSuperuser
from promotions.utils import client_ip
from staff.models import StaffMember

from .models import Organization, OrganizationFeature, RegistrationRequest
from .overview import build_platform_overview
from .services import (
    ProvisionError, approve_registration_request, create_branch_for_organization,
    provision_organization, reject_registration_request,
)
from .throttling import RegistrationIpThrottle, RegistrationTotalThrottle

_ACCOUNT_RE = re.compile(r'^[A-Za-z0-9_.@+-]{3,150}$')


def _user_body(u):
    return {
        'id': u.id,
        'account': u.username,
        'displayName': u.first_name or u.username,
        'role': u.role,
        'branchId': u.branch_id,
        'staffMemberId': u.staff_member_id,
        'isActive': u.is_active,
        'isSuperuser': u.is_superuser,
    }


def _org_body(org):
    return {
        'id': org.id,
        'code': org.code,
        'name_zh': org.name_zh,
        'name_ja': org.name_ja,
        'business_type': org.business_type,
        'plan': org.plan,
        'subscription_status': org.subscription_status,
        'effective_subscription_status': org.effective_subscription_status,
        'expires_at': org.expires_at.isoformat() if org.expires_at else None,
        'hidden_features': list(org.hidden_features or []),
        'active': org.active,
        'branch_count': org.branches.count(),
        'features': feature_state_for_org(org.id),
    }


def _registration_body(req):
    return {
        'id': req.id,
        'status': req.status,
        'store_name_zh': req.store_name_zh,
        'store_name_ja': req.store_name_ja,
        'branch_name_zh': req.branch_name_zh,
        'branch_name_ja': req.branch_name_ja,
        'business_type': req.business_type,
        'contact_name': req.contact_name,
        'contact_phone': req.contact_phone,
        'contact_email': req.contact_email,
        'note': req.note,
        'requested_account': req.requested_account,
        'requested_features': req.requested_features or {},
        'locale': req.locale,
        'review_note': req.review_note,
        'reviewed_by': req.reviewed_by.username if req.reviewed_by_id else None,
        'reviewed_at': req.reviewed_at.isoformat() if req.reviewed_at else None,
        'organization_id': req.organization_id,
        'organization_code': req.organization.code if req.organization_id else None,
        'created_at': req.created_at.isoformat(),
    }


def _branch_body(b):
    return {
        'id': b.id,
        'code': b.code,
        'name_zh': b.name_zh,
        'name_ja': b.name_ja,
        'account_count': b.users.count(),
    }


def _get_org_or_404(org_id):
    org = Organization.objects.filter(id=org_id).first()
    if not org:
        raise NotFound('organization-not-found')
    return org


class PlatformOverviewView(APIView):
    """GET /api/platform/overview/ — the super admin's cross-tenant data
    console: per-org counts + this-month money, plus platform totals."""

    permission_classes = [IsPlatformSuperuser]

    def get(self, request):
        return Response(build_platform_overview())


class PlatformOrganizationListView(APIView):
    """GET /api/platform/organizations/ — every tenant + its module
    entitlements. POST creates a new tenant — the UI form for what
    `manage.py provision_organization` has always done from the shell,
    for onboarding a new chain without server access."""

    permission_classes = [IsPlatformSuperuser]

    def get(self, request):
        orgs = Organization.objects.all().prefetch_related('branches')
        return Response([_org_body(o) for o in orgs])

    def post(self, request):
        data = request.data
        for field in ('name_zh', 'name_ja'):
            if not data.get(field):
                raise ValidationError({field: ['This field is required.']})
        try:
            organization, branch, admin = provision_organization(
                code=data.get('code') or None, name_zh=data['name_zh'], name_ja=data['name_ja'],
                business_type=(data.get('business_type') or '').strip(),
                admin_account=data.get('admin_account') or None,
                admin_password=data.get('admin_password') or None,
                branch_code=data.get('branch_code') or None,
                branch_name_zh=data.get('branch_name_zh') or None,
                branch_name_ja=data.get('branch_name_ja') or None,
            )
        except ProvisionError as exc:
            raise ValidationError({'detail': [str(exc)]})
        return Response(_org_body(organization), status=201)


class PlatformOrganizationDetailView(APIView):
    """PATCH /api/platform/organizations/<id>/ — rename a tenant, or
    suspend/reactivate it (`active`). A suspended tenant's accounts are
    rejected at login and on every subsequent request — see
    common.authentication.OrganizationScopedJWTAuthentication."""

    permission_classes = [IsPlatformSuperuser]

    def patch(self, request, org_id):
        org = _get_org_or_404(org_id)
        data = request.data
        update_fields = ['updated_at']
        for field in ('name_zh', 'name_ja'):
            if field in data:
                setattr(org, field, (data[field] or '').strip())
                update_fields.append(field)
        if 'active' in data:
            org.active = bool(data['active'])
            update_fields.append('active')
        if 'plan' in data:
            plan = (data['plan'] or '').strip()
            if plan not in Organization.Plan.values:
                raise ValidationError({'plan': ['Invalid plan.']})
            org.plan = plan
            update_fields.append('plan')
        if 'subscription_status' in data:
            st = (data['subscription_status'] or '').strip()
            if st not in Organization.SubscriptionStatus.values:
                raise ValidationError({'subscription_status': ['Invalid subscription status.']})
            org.subscription_status = st
            update_fields.append('subscription_status')
        if 'expires_at' in data:
            raw_exp = data['expires_at']
            if raw_exp in (None, ''):
                org.expires_at = None
            else:
                try:
                    org.expires_at = date.fromisoformat(str(raw_exp))
                except ValueError:
                    raise ValidationError({'expires_at': ['Use YYYY-MM-DD.']})
            update_fields.append('expires_at')
        org.save(update_fields=update_fields)
        if any(k in data for k in ('plan', 'subscription_status', 'expires_at', 'active')):
            log_audit(
                organization=org, actor=request.user, action='org.subscription_update',
                target_type='organization', target_id=org.id,
                summary=f'{org.plan} / {org.effective_subscription_status} (expires {org.expires_at or "—"})',
            )
        return Response(_org_body(org))


class PlatformOrganizationFeaturesView(APIView):
    """PATCH /api/platform/organizations/<id>/features/ with a body like
    {"inventory": false, "products": true} — upserts the OrganizationFeature
    rows. Only keys in FEATURE_REGISTRY are accepted."""

    permission_classes = [IsPlatformSuperuser]

    def patch(self, request, org_id):
        org = _get_org_or_404(org_id)

        updates = request.data if isinstance(request.data, dict) else {}
        unknown = [k for k in updates if k not in FEATURE_REGISTRY]
        if unknown:
            raise ValidationError({'features': [f'unknown-feature: {k}' for k in unknown]})

        for feature, enabled in updates.items():
            OrganizationFeature.objects.update_or_create(
                organization=org, feature=feature,
                defaults={'enabled': bool(enabled), 'updated_by': request.user},
            )
        return Response(_org_body(org))


class PlatformOrganizationBranchesView(APIView):
    """GET/POST /api/platform/organizations/<id>/branches/ — every branch
    in the tenant, and creating a new one. Same seeding a tenant's own
    admin gets from Settings (BranchViewSet.perform_create)."""

    permission_classes = [IsPlatformSuperuser]

    def get(self, request, org_id):
        org = _get_org_or_404(org_id)
        branches = org.branches.all().order_by('id')
        return Response([_branch_body(b) for b in branches])

    def post(self, request, org_id):
        org = _get_org_or_404(org_id)
        data = request.data
        for field in ('name_zh', 'name_ja'):
            if not data.get(field):
                raise ValidationError({field: ['This field is required.']})
        code = data.get('code') or None
        if code and Branch.objects.filter(organization=org, code=code).exists():
            raise ValidationError({'code': ['branch-code-already-exists-in-organization']})
        branch = create_branch_for_organization(
            org, code=code, name_zh=data['name_zh'], name_ja=data['name_ja'],
        )
        return Response(_branch_body(branch), status=201)


class PlatformBranchDetailView(APIView):
    """PATCH/DELETE /api/platform/branches/<id>/ — same rename/delete a
    tenant's own admin has in Settings, reachable by the platform super
    admin across any tenant."""

    permission_classes = [IsPlatformSuperuser]

    def _get_branch_or_404(self, branch_id):
        branch = Branch.objects.filter(id=branch_id).first()
        if not branch:
            raise NotFound('branch-not-found')
        return branch

    def patch(self, request, branch_id):
        branch = self._get_branch_or_404(branch_id)
        data = request.data
        for field in ('name_zh', 'name_ja'):
            if field in data:
                setattr(branch, field, (data[field] or '').strip())
        branch.save(update_fields=['name_zh', 'name_ja'])
        return Response(_branch_body(branch))

    def delete(self, request, branch_id):
        branch = self._get_branch_or_404(branch_id)
        guard_branch_deletion(branch)
        branch.delete()
        return Response(status=204)


class PlatformOrganizationUsersView(APIView):
    """GET /api/platform/organizations/<id>/users/ — every account in the
    tenant. POST creates one — same shape/rules as a tenant's own Settings
    account screen (accounts.serializers.UserSerializer.validate), just
    reachable for any organization instead of only the caller's own."""

    permission_classes = [IsPlatformSuperuser]

    def get(self, request, org_id):
        org = _get_org_or_404(org_id)
        users = User.objects.filter(organization=org, is_superuser=False).select_related('branch').order_by(
            'role', 'username',
        )
        return Response([_user_body(u) for u in users])

    def post(self, request, org_id):
        org = _get_org_or_404(org_id)
        data = request.data
        account = (data.get('account') or '').strip()
        password = data.get('password') or ''
        display_name = (data.get('display_name') or account).strip()
        role = data.get('role')
        if not account:
            raise ValidationError({'account': ['This field is required.']})
        validate_new_password(password, user=User(username=account, first_name=display_name))
        if role not in (User.Role.ADMIN, User.Role.BRANCH, User.Role.STAFF, User.Role.ACCOUNTANT):
            raise ValidationError({'role': ['Must be admin, branch, staff or accountant.']})
        if User.objects.filter(username=account).exists():
            raise ValidationError({'account': ['account-exists']})

        branch = None
        staff_member = None
        if role == User.Role.BRANCH:
            branch = Branch.objects.filter(id=data.get('branch_id'), organization=org).first()
            if not branch:
                raise ValidationError({'branch_id': ['This field is required.']})
        elif role == User.Role.STAFF:
            staff_member = StaffMember.objects.filter(id=data.get('staff_member_id'), branch__organization=org).first()
            if not staff_member:
                raise ValidationError({'staff_member_id': ['This field is required.']})
            if User.objects.filter(staff_member=staff_member).exists():
                raise ValidationError({'staff_member_id': ['employee-already-has-account']})
            branch = staff_member.branch

        user = User(
            username=account, first_name=display_name, role=role,
            organization=org, branch=branch, staff_member=staff_member,
        )
        user.set_password(password)
        user.save()
        return Response(_user_body(user), status=201)


class PlatformUserDetailView(APIView):
    """PATCH/DELETE /api/platform/users/<id>/ — edit display name / branch,
    or delete an account, across any tenant. Password changes go through
    the dedicated reset_password action below, same convention as the
    tenant-level account screen."""

    permission_classes = [IsPlatformSuperuser]

    def _get_user_or_404(self, user_id):
        user = User.objects.filter(id=user_id, is_superuser=False).first()
        if not user:
            raise NotFound('user-not-found')
        return user

    def patch(self, request, user_id):
        user = self._get_user_or_404(user_id)
        data = request.data
        if 'display_name' in data:
            user.first_name = (data['display_name'] or '').strip()
        if 'branch_id' in data and user.role == User.Role.BRANCH:
            branch = Branch.objects.filter(id=data['branch_id'], organization_id=user.organization_id).first()
            if not branch:
                raise ValidationError({'branch_id': ['branch-not-found']})
            user.branch = branch
        user.save()
        return Response(_user_body(user))

    def delete(self, request, user_id):
        user = self._get_user_or_404(user_id)
        if user == request.user:
            raise PermissionDenied('cannot delete the account you are currently logged in as.')
        guard_account_deletion(user, acting_user=request.user)
        user.delete()
        return Response(status=204)


class PlatformUserResetPasswordView(APIView):
    """POST /api/platform/users/<id>/reset_password/ {"password": "..."}"""

    permission_classes = [IsPlatformSuperuser]

    def post(self, request, user_id):
        user = User.objects.filter(id=user_id, is_superuser=False).first()
        if not user:
            raise NotFound('user-not-found')
        password = request.data.get('password', '')
        validate_new_password(password, user=user)
        user.set_password(password)
        user.token_version = (user.token_version or 1) + 1
        user.save(update_fields=['password', 'token_version'])
        log_audit(
            organization=user.organization, actor=request.user, action='account.reset_password',
            target_type='user', target_id=user.id, summary=user.username,
        )
        return Response({'status': 'ok'})


class PlatformUserSetActiveView(APIView):
    """POST /api/platform/users/<id>/set_active/ {"is_active": false} — the
    super admin can enable/disable any account across any tenant."""

    permission_classes = [IsPlatformSuperuser]

    def post(self, request, user_id):
        # Same is_superuser=False scope as every other platform account
        # endpoint: one platform operator can't lock another out from here.
        user = User.objects.filter(id=user_id, is_superuser=False).first()
        if not user:
            raise NotFound('user-not-found')
        is_active = bool(request.data.get('is_active'))
        guard_account_deactivation(user, is_active, acting_user=request.user)
        user.is_active = is_active
        user.save(update_fields=['is_active'])
        return Response(_user_body(user))


def _clean_str_field(data, key, default=''):
    val = data.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise ValidationError({key: ['must-be-string']})
    return val.strip()


class PublicRegistrationView(APIView):
    """POST /api/public/register/ — public self-service shop onboarding form.

    Creates a pending RegistrationRequest for the platform superuser to review.
    No auth required; rate-limited per-IP and globally. Plaintext password is
    validated and hashed immediately, never stored."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [RegistrationIpThrottle, RegistrationTotalThrottle]

    def check_throttles(self, request):
        # Evaluate per-IP throttle first and fail fast so a single abusive IP
        # that already hit its ceiling does not burn the global total quota.
        for throttle in self.get_throttles():
            if not throttle.allow_request(request, self):
                self.throttled(request, throttle.wait())

    def post(self, request):
        if not isinstance(request.data, dict):
            raise ValidationError({'detail': ['invalid-payload']})
        data = request.data

        store_name_zh = _clean_str_field(data, 'store_name_zh')
        store_name_ja = _clean_str_field(data, 'store_name_ja')
        if not store_name_zh and not store_name_ja:
            raise ValidationError({'store_name': ['store-name-required']})
        if not store_name_zh:
            store_name_zh = store_name_ja
        if not store_name_ja:
            store_name_ja = store_name_zh

        branch_name_zh = _clean_str_field(data, 'branch_name_zh')
        branch_name_ja = _clean_str_field(data, 'branch_name_ja')
        if branch_name_zh and not branch_name_ja:
            branch_name_ja = branch_name_zh
        elif branch_name_ja and not branch_name_zh:
            branch_name_zh = branch_name_ja

        business_type = _clean_str_field(data, 'business_type', Organization.BusinessType.RESTAURANT) or Organization.BusinessType.RESTAURANT
        if business_type not in Organization.BusinessType.values:
            raise ValidationError({'business_type': ['invalid-business-type']})

        contact_name = _clean_str_field(data, 'contact_name')
        if not contact_name:
            raise ValidationError({'contact_name': ['This field is required.']})

        contact_phone = _clean_str_field(data, 'contact_phone')
        contact_email = _clean_str_field(data, 'contact_email')
        if not contact_phone and not contact_email:
            raise ValidationError({'contact': ['contact-required']})
        if contact_email:
            try:
                validate_email(contact_email)
            except DjangoValidationError:
                raise ValidationError({'contact_email': ['invalid-email']})

        requested_account = _clean_str_field(data, 'requested_account')
        if not requested_account or not _ACCOUNT_RE.match(requested_account):
            raise ValidationError({'requested_account': ['invalid-account-format']})
        if User.objects.filter(username=requested_account).exists():
            raise ValidationError({'requested_account': ['account-exists']})
        if RegistrationRequest.objects.filter(
            requested_account=requested_account, status=RegistrationRequest.Status.PENDING,
        ).exists():
            raise ValidationError({'requested_account': ['account-pending']})

        password = data.get('password')
        if password is None:
            password = ''
        elif not isinstance(password, str):
            raise ValidationError({'password': ['must-be-string']})
        validate_new_password(password, user=User(username=requested_account, first_name=contact_name))

        locale = _clean_str_field(data, 'locale', UserPreference.Locale.JA) or UserPreference.Locale.JA
        if locale not in (UserPreference.Locale.ZH, UserPreference.Locale.JA):
            locale = UserPreference.Locale.JA

        note = _clean_str_field(data, 'note')[:1000]

        raw_features = data.get('requested_features')
        requested_features = {}
        if isinstance(raw_features, dict):
            for k, v in raw_features.items():
                if k in FEATURE_REGISTRY:
                    requested_features[k] = bool(v)

        req = RegistrationRequest.objects.create(
            store_name_zh=store_name_zh[:100],
            store_name_ja=store_name_ja[:100],
            branch_name_zh=branch_name_zh[:100],
            branch_name_ja=branch_name_ja[:100],
            business_type=business_type,
            contact_name=contact_name[:100],
            contact_phone=contact_phone[:40],
            contact_email=contact_email[:254],
            note=note,
            requested_account=requested_account,
            password_hash=make_password(password),
            requested_features=requested_features,
            locale=locale,
            request_ip=client_ip(request)[:64],
        )
        return Response({
            'id': req.id,
            'status': req.status,
            'requested_account': req.requested_account,
            'store_name_zh': req.store_name_zh,
            'store_name_ja': req.store_name_ja,
        }, status=201)


class PlatformRegistrationListView(APIView):
    """GET /api/platform/registrations/?status=pending|approved|rejected|all"""

    permission_classes = [IsPlatformSuperuser]

    def get(self, request):
        status_filter = (request.query_params.get('status') or 'all').strip()
        qs = RegistrationRequest.objects.select_related('reviewed_by', 'organization').all()
        if status_filter in RegistrationRequest.Status.values:
            qs = qs.filter(status=status_filter)
        pending_count = RegistrationRequest.objects.filter(status=RegistrationRequest.Status.PENDING).count()
        return Response({
            'pending_count': pending_count,
            'results': [_registration_body(r) for r in qs],
        })


class PlatformRegistrationApproveView(APIView):
    """POST /api/platform/registrations/<id>/approve/ — provisions the new
    tenant, first branch, and admin account from the pending application."""

    permission_classes = [IsPlatformSuperuser]

    def post(self, request, reg_id):
        data = request.data if isinstance(request.data, dict) else {}
        features = data.get('features')
        if features is not None and not isinstance(features, dict):
            raise ValidationError({'features': ['Must be an object.']})
        plan = (data.get('plan') or Organization.Plan.STARTER).strip()
        if plan not in Organization.Plan.values:
            raise ValidationError({'plan': ['Invalid plan.']})
        sub_status = (data.get('subscription_status') or Organization.SubscriptionStatus.TRIAL).strip()
        if sub_status not in Organization.SubscriptionStatus.values:
            raise ValidationError({'subscription_status': ['Invalid subscription status.']})
        expires_at = None
        if data.get('expires_at'):
            try:
                expires_at = date.fromisoformat(str(data['expires_at']))
            except ValueError:
                raise ValidationError({'expires_at': ['Use YYYY-MM-DD.']})
        try:
            req, org = approve_registration_request(
                reg_id,
                reviewer=request.user,
                features=features,
                review_note=data.get('review_note') or '',
                name_zh=data.get('name_zh'),
                name_ja=data.get('name_ja'),
                branch_name_zh=data.get('branch_name_zh'),
                branch_name_ja=data.get('branch_name_ja'),
                plan=plan,
                subscription_status=sub_status,
                expires_at=expires_at,
            )
        except ProvisionError as exc:
            code = str(exc)
            if code == 'registration-not-found':
                raise NotFound(code)
            raise ValidationError({'detail': [code]})
        return Response({
            'registration': _registration_body(req),
            'organization': _org_body(org),
        })


class PlatformRegistrationRejectView(APIView):
    """POST /api/platform/registrations/<id>/reject/ — rejects a pending
    application with an optional review_note."""

    permission_classes = [IsPlatformSuperuser]

    def post(self, request, reg_id):
        data = request.data if isinstance(request.data, dict) else {}
        try:
            req = reject_registration_request(
                reg_id, reviewer=request.user, review_note=data.get('review_note') or '',
            )
        except ProvisionError as exc:
            code = str(exc)
            if code == 'registration-not-found':
                raise NotFound(code)
            raise ValidationError({'detail': [code]})
        return Response(_registration_body(req))
