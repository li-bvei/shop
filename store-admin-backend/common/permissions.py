from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import SAFE_METHODS, BasePermission


def branches_in_scope(user):
    """Branches `user` may reference in a request body: every branch of its
    Organization for an admin or accountant, only its own branch otherwise."""
    from branches.models import Branch

    if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
        return Branch.objects.filter(organization_id=user.organization_id)
    return Branch.objects.filter(id=user.branch_id)


def scope_branch_fields(serializer, user):
    """Narrow every writable Branch primary-key field on `serializer` to
    `branches_in_scope(user)`, and for non-admins rewrite any such field in
    the incoming data to the caller's own branch.

    ModelSerializer generates `branch` as PrimaryKeyRelatedField over
    Branch.objects.all(), so validate() used to run its cross-field checks
    (employee belongs to branch, supplier in branch's org, copy that
    branch's report…) against *any* tenant's branch, and only afterwards
    did the view swap in the caller's own branch at save time. Doing both
    here, before validation, closes that whole class of hole in one place
    while keeping the long-standing "a branch account always writes to its
    own branch" behaviour (no new 400 for a stale branch id in a form)."""
    from collections.abc import Mapping

    from branches.models import Branch

    if not getattr(user, 'is_authenticated', False):
        return serializer
    target = getattr(serializer, 'child', serializer)
    fields = getattr(target, 'fields', None)
    if not fields:
        return serializer
    names = []
    for name, field in fields.items():
        if (
            isinstance(field, serializers.PrimaryKeyRelatedField)
            and not field.read_only
            and field.queryset is not None
            and field.queryset.model is Branch
        ):
            field.queryset = branches_in_scope(user)
            names.append(name)

    data = getattr(serializer, 'initial_data', None)
    if names and user.role != user.Role.ADMIN and target is serializer and isinstance(data, Mapping):
        present = [n for n in names if n in data]
        if present:
            data = data.copy()
            for n in present:
                data[n] = user.branch_id
            serializer.initial_data = data
    return serializer


class ScopedBranchFieldsMixin:
    """ViewSet mixin: apply scope_branch_fields to every serializer."""

    def get_serializer(self, *args, **kwargs):
        return scope_branch_fields(super().get_serializer(*args, **kwargs), self.request.user)


class BranchScopedQuerysetMixin(ScopedBranchFieldsMixin):
    """Restrict a viewset to the requesting user's Organization, and
    further to its own branch unless it's an admin: admins see/write every
    branch *in their own Organization*, branch accounts only ever see/write
    their own branch. `branch_field` supports records where the branch
    lives behind a relation (e.g. 'branch_id')."""

    branch_field = 'branch_id'

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        relation_name = self.branch_field.removesuffix('_id')
        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            return qs.filter(**{f'{relation_name}__organization_id': user.organization_id})
        return qs.filter(**{self.branch_field: user.branch_id})

    def perform_create(self, serializer):
        user = self.request.user
        if user.role == user.Role.ADMIN:
            # validated_data is keyed by the serializer field name ('branch'),
            # not the '_id' suffixed ORM lookup used for filtering/saving below.
            relation_name = self.branch_field.removesuffix('_id')
            branch = serializer.validated_data.get(relation_name)
            if not branch:
                raise ValidationError({relation_name: ['This field is required for admin accounts.']})
            if branch.organization_id != user.organization_id:
                raise ValidationError({relation_name: ['branch-outside-organization']})
            serializer.save()
        else:
            serializer.save(**{self.branch_field: user.branch_id})

    def perform_update(self, serializer):
        """A normal PATCH can never move a branch-scoped business row.

        Cross-branch moves, where supported, must use a dedicated audited
        action (for example StaffTransfer).  Keeping this invariant here
        also closes the common "retrieve in tenant A, PATCH branch=B" hole.
        """
        relation_name = self.branch_field.removesuffix('_id')
        serializer.save(**{relation_name: getattr(serializer.instance, relation_name)})


class IsAdminRole(BasePermission):
    """Restricts a view to accounts with role='admin' — used for account/
    branch management endpoints that only the chain admin should reach.
    Also enforces subscription read-only guards on unsafe methods."""

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated and user.role == user.Role.ADMIN):
            return False
        return EnforceReadOnlyRolesAndSubscription().has_permission(request, view)


class IsPlatformSuperuser(BasePermission):
    """Platform operator only — Django's own `is_superuser`, not the
    business `admin` role. Guards the cross-tenant feature-entitlement
    endpoints (see common.features)."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_superuser)


class DenyStaffRole(BasePermission):
    """Project-wide default (see REST_FRAMEWORK.DEFAULT_PERMISSION_CLASSES):
    blocks the staff role from every endpoint except the explicit
    self-service allowlist — auth/me, change-password, preference, and the
    scheduling/actual-work/wage self-service read views — which each
    override `permission_classes` back to plain IsAuthenticated to opt in.
    Staff must never reach dashboards, daily reports, purchasing, supplier,
    payment-method, staff-list, or account-management endpoints; hiding
    those in the frontend nav is not itself a permission control."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role != user.Role.STAFF)


class EnforceReadOnlyRolesAndSubscription(BasePermission):
    """Project-wide write guard for:
      1. `accountant` (税理士/財務閲覧) accounts — strictly read-only across
         all business endpoints (except own password/preference via view opt-in).
      2. Expired subscriptions (`Organization.is_readonly_expired`) — tenants
         whose trial/subscription ended may still inspect historical books and
         download PDF/Excel/CSV/ZIP exports, never mutate records."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        if not user or not user.is_authenticated:
            return True
        if user.is_superuser:
            return True
        if user.role == user.Role.ACCOUNTANT and not getattr(view, 'allow_accountant_write', False):
            raise PermissionDenied('accountant-read-only')
        if (
            getattr(user, 'organization_id', None)
            and user.organization.is_readonly_expired
            and not getattr(view, 'allow_expired_write', False)
        ):
            raise PermissionDenied('subscription-readonly')
        return True
