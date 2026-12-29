import secrets

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import User, UserPreference
from branches.models import Branch
from common.features import FEATURE_REGISTRY
from dailyreports.models import CashRegisterDefaults
from paymentmethods.models import seed_default_payment_methods
from scheduling.services import seed_default_schedule_setting

from .models import Organization, OrganizationFeature, RegistrationRequest


class ProvisionError(Exception):
    """Raised for any validation failure — carries a stable machine-readable
    code (matching what the CLI command has always raised as CommandError
    messages) so both the management command and the platform API endpoint
    can present the same errors."""


def _generate_code(prefix, is_taken):
    """An opaque, slug-safe identifier. Codes are internal ids (they end up
    in Branch.id, API filters, URLs); what people read is the name, so nobody
    has to invent or remember one."""
    while True:
        code = f'{prefix}-{secrets.token_hex(4)}'
        if not is_taken(code):
            return code


def _next_branch_code(organization):
    """b1, b2, … — the first code no branch of this tenant, and no branch id
    anywhere, is using yet. Like the tenant code, nobody has to invent one."""
    n = organization.branches.count() + 1
    while Branch.objects.filter(
        Q(id=f'{organization.code}-b{n}') | Q(organization=organization, code=f'b{n}'),
    ).exists():
        n += 1
    return f'b{n}'


def provision_organization(
    *, code=None, name_zh, name_ja, business_type='',
    plan=Organization.Plan.STARTER,
    subscription_status=Organization.SubscriptionStatus.ACTIVE,
    expires_at=None,
    admin_account=None, admin_password=None, admin_password_hash=None,
    admin_display_name=None, admin_locale=None,
    branch_code=None, branch_name_zh=None, branch_name_ja=None,
    features=None, reviewer=None,
):
    """Atomically creates an Organization plus, optionally, its first branch
    and first business admin — the one place this logic lives, shared by
    `manage.py provision_organization`, the platform super admin's "new tenant"
    UI action, and approving a self-service RegistrationRequest.

    `code` and `branch_code` are generated when omitted. The branch is an
    all-or-nothing group — both names, or none of it — and so is the admin
    (account + password or pre-validated password_hash).
    """
    if code and Organization.objects.filter(code=code).exists():
        raise ProvisionError('organization-code-already-exists')

    valid_business_types = {''} | {c[0] for c in Organization.BusinessType.choices}
    if business_type not in valid_business_types:
        raise ProvisionError('invalid-business-type')

    has_branch = any((branch_code, branch_name_zh, branch_name_ja))
    if has_branch and not (branch_name_zh and branch_name_ja):
        raise ProvisionError('branch-fields-incomplete')

    has_secret = bool(admin_password or admin_password_hash)
    if bool(admin_account) != has_secret:
        raise ProvisionError('admin-fields-incomplete')

    if admin_account and User.objects.filter(username=admin_account).exists():
        raise ProvisionError('admin-account-already-exists')

    if admin_password:
        try:
            validate_password(admin_password, user=User(username=admin_account, first_name=admin_display_name or admin_account))
        except DjangoValidationError as exc:
            raise ProvisionError(f'admin-password-invalid: {"; ".join(exc.messages)}')

    if features:
        unknown = [k for k in features if k not in FEATURE_REGISTRY]
        if unknown:
            raise ProvisionError(f'unknown-feature: {unknown[0]}')

    with transaction.atomic():
        organization = Organization.objects.create(
            code=code or _generate_code('org', lambda c: Organization.objects.filter(code=c).exists()),
            name_zh=name_zh, name_ja=name_ja,
            business_type=business_type,
            plan=plan,
            subscription_status=subscription_status,
            expires_at=expires_at,
        )

        branch = None
        if has_branch:
            branch_code = branch_code or _next_branch_code(organization)
            # Branch.id is historically global. Prefixing with the tenant
            # code prevents collisions while `code` stays tenant-local.
            branch = Branch.objects.create(
                id=f'{organization.code}-{branch_code}',
                organization=organization, code=branch_code,
                name_zh=branch_name_zh, name_ja=branch_name_ja,
            )
            seed_default_payment_methods(branch)
            seed_default_schedule_setting(branch)
            if business_type:
                # External self-registered shops should not inherit the
                # original chain's hardcoded ¥130,000 register target.
                CashRegisterDefaults.objects.get_or_create(branch=branch, defaults={'expected_total': 0})

        admin = None
        if admin_account:
            admin = User(
                username=admin_account,
                first_name=(admin_display_name or admin_account).strip(),
                role=User.Role.ADMIN, organization=organization, branch=None,
                is_staff=False, is_superuser=False,
            )
            if admin_password_hash:
                admin.password = admin_password_hash
            else:
                admin.set_password(admin_password)
            admin.save()
            if admin_locale in (UserPreference.Locale.ZH, UserPreference.Locale.JA):
                UserPreference.objects.get_or_create(user=admin, defaults={'locale': admin_locale})

        if features:
            for feature, enabled in features.items():
                if not enabled:
                    OrganizationFeature.objects.update_or_create(
                        organization=organization, feature=feature,
                        defaults={'enabled': False, 'updated_by': reviewer},
                    )

    return organization, branch, admin


def create_branch_for_organization(organization, *, code=None, name_zh, name_ja):
    """Same seeding a chain's own admin gets from BranchViewSet.perform_create
    — the platform super admin reaches the same path when helping a tenant
    that can't (or shouldn't have to) do it themselves. `code` is generated
    when omitted."""
    code = code or _next_branch_code(organization)
    branch = Branch.objects.create(
        id=f'{organization.code}-{code}', organization=organization,
        code=code, name_zh=name_zh, name_ja=name_ja,
    )
    seed_default_payment_methods(branch)
    seed_default_schedule_setting(branch)
    if organization.business_type:
        CashRegisterDefaults.objects.get_or_create(branch=branch, defaults={'expected_total': 0})
    return branch


def approve_registration_request(
    registration_id,
    *,
    reviewer,
    features=None,
    review_note='',
    name_zh=None,
    name_ja=None,
    branch_name_zh=None,
    branch_name_ja=None,
    plan=Organization.Plan.STARTER,
    subscription_status=Organization.SubscriptionStatus.TRIAL,
    expires_at=None,
):
    """Atomically approves a pending RegistrationRequest and provisions the
    new Organization, its first Branch, and its admin User."""
    with transaction.atomic():
        req = RegistrationRequest.objects.select_for_update().filter(id=registration_id).first()
        if not req:
            raise ProvisionError('registration-not-found')
        if req.status != RegistrationRequest.Status.PENDING:
            raise ProvisionError('registration-already-reviewed')

        final_name_zh = (name_zh if name_zh is not None else req.store_name_zh).strip()
        final_name_ja = (name_ja if name_ja is not None else req.store_name_ja).strip()
        if not final_name_zh and final_name_ja:
            final_name_zh = final_name_ja
        if not final_name_ja and final_name_zh:
            final_name_ja = final_name_zh
        if not final_name_zh:
            raise ProvisionError('store-name-required')

        raw_branch_zh = (branch_name_zh if branch_name_zh is not None else req.branch_name_zh).strip()
        raw_branch_ja = (branch_name_ja if branch_name_ja is not None else req.branch_name_ja).strip()
        final_branch_zh = raw_branch_zh or f'{final_name_zh} 本店'
        final_branch_ja = raw_branch_ja or f'{final_name_ja} 本店'

        effective_features = features if features is not None else (req.requested_features or None)

        organization, _branch, _admin = provision_organization(
            name_zh=final_name_zh,
            name_ja=final_name_ja,
            business_type=req.business_type or Organization.BusinessType.OTHER,
            plan=plan,
            subscription_status=subscription_status,
            expires_at=expires_at,
            admin_account=req.requested_account,
            admin_password_hash=req.password_hash,
            admin_display_name=req.contact_name or req.requested_account,
            admin_locale=req.locale,
            branch_name_zh=final_branch_zh,
            branch_name_ja=final_branch_ja,
            features=effective_features,
            reviewer=reviewer,
        )

        req.status = RegistrationRequest.Status.APPROVED
        req.organization = organization
        req.reviewed_by = reviewer
        req.reviewed_at = timezone.now()
        req.review_note = (review_note or '').strip()
        req.save(update_fields=['status', 'organization', 'reviewed_by', 'reviewed_at', 'review_note', 'updated_at'])

    return req, organization


def reject_registration_request(registration_id, *, reviewer, review_note=''):
    """Atomically rejects a pending RegistrationRequest."""
    with transaction.atomic():
        req = RegistrationRequest.objects.select_for_update().filter(id=registration_id).first()
        if not req:
            raise ProvisionError('registration-not-found')
        if req.status != RegistrationRequest.Status.PENDING:
            raise ProvisionError('registration-already-reviewed')
        req.status = RegistrationRequest.Status.REJECTED
        req.reviewed_by = reviewer
        req.reviewed_at = timezone.now()
        req.review_note = (review_note or '').strip()
        req.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note', 'updated_at'])
    return req
