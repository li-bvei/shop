from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from branches.models import Branch
from common.features import enabled_features_for_org
from organizations.demo import is_demo_organization
from staff.models import StaffMember

from .models import User, UserPreference
from .services import validate_new_password


class OrganizationScopedTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Blocks login itself for a suspended Organization's accounts, instead
    of letting them log in successfully only to have
    common.authentication.OrganizationScopedJWTAuthentication reject the
    very next request — confusing on its own, and every already-open tab
    for that tenant would also fail requests one call at a time rather
    than the more legible up-front auth error a suspended tenant should
    get."""

    def validate(self, attrs):
        data = super().validate(attrs)
        user = self.user
        if not user.is_superuser and not user.organization.active:
            raise AuthenticationFailed('organization-suspended', code='organization_suspended')
        return data


class MeSerializer(serializers.ModelSerializer):
    account = serializers.CharField(source='username')
    displayName = serializers.SerializerMethodField()
    branchId = serializers.CharField(source='branch_id', allow_null=True)
    staffMemberId = serializers.CharField(source='staff_member_id', allow_null=True)
    organizationId = serializers.SerializerMethodField()
    isSuperuser = serializers.BooleanField(source='is_superuser', read_only=True)
    # The module keys this account may use — its Organization's entitlement,
    # inherited by every role (see common.features).
    enabledFeatures = serializers.SerializerMethodField()
    # Exposed in both locales (matching Branch's own name_zh/name_ja
    # convention) rather than one server-resolved string — this app never
    # picks a display locale on the backend, the frontend always does.
    organizationNameZh = serializers.CharField(source='organization.name_zh', read_only=True)
    organizationNameJa = serializers.CharField(source='organization.name_ja', read_only=True)
    branchNameZh = serializers.CharField(source='branch.name_zh', read_only=True, allow_null=True)
    branchNameJa = serializers.CharField(source='branch.name_ja', read_only=True, allow_null=True)
    # True only inside the sales-demo tenant built by
    # `manage.py seed_customer_demo`. The frontend uses it to put a standing
    # "this is sample data" banner on screen, so nobody can mistake a demo
    # session for their own books. Derived from the Organization code rather
    # than stored, so it is impossible for a real tenant to acquire it by
    # editing a row.
    isDemo = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'account', 'displayName', 'role', 'branchId', 'staffMemberId',
            'organizationId', 'organizationNameZh', 'organizationNameJa',
            'branchNameZh', 'branchNameJa',
            'isSuperuser', 'enabledFeatures', 'isDemo',
        ]

    def get_displayName(self, obj):
        return (obj.first_name or obj.username)[:1].upper()

    def get_organizationId(self, obj):
        return str(obj.organization_id) if obj.organization_id else None

    def get_enabledFeatures(self, obj):
        return enabled_features_for_org(obj.organization_id)

    def get_isDemo(self, obj):
        return is_demo_organization(obj.organization if obj.organization_id else None)


class UserSerializer(serializers.ModelSerializer):
    """Admin-only account management — create/edit/list accounts. Password
    is write-only and only used on create; changing it afterwards goes
    through the dedicated reset/change-password endpoints so it's never
    silently overwritten by an unrelated PATCH."""

    account = serializers.CharField(source='username')
    password = serializers.CharField(write_only=True, required=False)
    displayName = serializers.CharField(source='first_name')
    # Deactivated accounts can't log in and any live token stops working
    # immediately (simplejwt re-checks is_active on every request).
    # Read-only here — changed only through the `set_active` action so the
    # last-admin / not-yourself guards always run.
    isActive = serializers.BooleanField(source='is_active', read_only=True)
    branchId = serializers.PrimaryKeyRelatedField(
        source='branch', queryset=Branch.objects.none(), allow_null=True, required=False,
    )
    staffMemberId = serializers.PrimaryKeyRelatedField(
        source='staff_member', queryset=StaffMember.objects.none(), allow_null=True, required=False,
    )

    class Meta:
        model = User
        fields = ['id', 'account', 'password', 'displayName', 'role', 'branchId', 'staffMemberId', 'isActive']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Scoped per-request so an admin can only ever pick a branch/
        # employee inside its own Organization — a cross-org id in the
        # request body simply won't validate, DRF treats it as "does not
        # exist" rather than needing a separate explicit check.
        request = self.context.get('request')
        org_id = getattr(getattr(request, 'user', None), 'organization_id', None)
        if org_id:
            self.fields['branchId'].queryset = Branch.objects.filter(organization_id=org_id)
            self.fields['staffMemberId'].queryset = StaffMember.objects.filter(branch__organization_id=org_id)

    def validate(self, attrs):
        if self.instance is None and not attrs.get('password'):
            raise serializers.ValidationError({'password': ['This field is required when creating an account.']})
        if attrs.get('password'):
            probe = User(
                username=attrs.get('username', getattr(self.instance, 'username', '')),
                first_name=attrs.get('first_name', getattr(self.instance, 'first_name', '')),
            )
            validate_new_password(attrs['password'], user=probe)

        role = attrs.get('role', self.instance.role if self.instance else None)
        if self.instance is not None and self.instance.role == User.Role.ADMIN and role != User.Role.ADMIN:
            # Demoting an admin must hit the same guards as disabling or
            # deleting one — otherwise a PATCH {"role": "branch"} could
            # leave the Organization with no admin at all.
            request = self.context.get('request')
            if request is not None and self.instance == request.user:
                raise serializers.ValidationError({'role': ['cannot-change-own-role']})
            other_active_admins = User.objects.filter(
                role=User.Role.ADMIN, organization_id=self.instance.organization_id, is_active=True,
            ).exclude(pk=self.instance.pk)
            if not other_active_admins.exists():
                raise serializers.ValidationError({'role': ['at least one active admin account must remain.']})

        if role == User.Role.ADMIN:
            # Admins see every branch; a stale branch/employee link would
            # only confuse BranchScopedQuerysetMixin-style checks later.
            attrs['branch'] = None
            attrs['staff_member'] = None
        elif role == User.Role.BRANCH:
            branch = attrs.get('branch', self.instance.branch if self.instance else None)
            if not branch:
                # A branch account with no branch can log in but every
                # branch-scoped list comes back empty.
                raise serializers.ValidationError({'branchId': ['Required for branch-role accounts.']})
            attrs['staff_member'] = None
        elif role == User.Role.STAFF:
            staff_member = attrs.get('staff_member', self.instance.staff_member if self.instance else None)
            if not staff_member:
                raise serializers.ValidationError({'staffMemberId': ['Required for staff-role accounts.']})
            existing = User.objects.filter(staff_member=staff_member)
            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError({'staffMemberId': ['This employee already has a login account.']})
            # A staff account's branch is never independently chosen — it
            # always follows the employee record it represents.
            attrs['branch'] = staff_member.branch
        return attrs

    def create(self, validated_data):
        password = validated_data.pop('password')
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        return user

    def update(self, instance, validated_data):
        validated_data.pop('password', None)
        return super().update(instance, validated_data)


class UserPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserPreference
        fields = ['locale', 'theme', 'updated_at']
        read_only_fields = ['updated_at']
