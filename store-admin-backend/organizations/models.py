import uuid

from django.db import models
from django.utils import timezone


def default_hidden_features():
    """Monthly wage totals stay off by default unless a tenant explicitly enables
    them in Settings (matching the owner's privacy requirement)."""
    return ['wages_total']


class Organization(models.Model):
    """A tenant — one customer's whole store group. Every business user
    (admin/branch/staff/accountant), branch, and piece of shared master data
    ultimately belongs to exactly one Organization; platform-level
    cross-tenant access is Django's own is_superuser/is_staff, never the
    business `admin` role (see accounts.User.Role)."""

    class BusinessType(models.TextChoices):
        RESTAURANT = 'restaurant', 'Restaurant'
        RETAIL = 'retail', 'Retail'
        SERVICE = 'service', 'Service'
        OTHER = 'other', 'Other'

    class Plan(models.TextChoices):
        STARTER = 'starter', 'Starter'
        GROWTH = 'growth', 'Growth'
        MULTI_STORE = 'multi_store', 'Multi-store'
        CUSTOM = 'custom', 'Custom'

    class SubscriptionStatus(models.TextChoices):
        TRIAL = 'trial', 'Trial'
        ACTIVE = 'active', 'Active'
        READONLY_EXPIRED = 'readonly_expired', 'Read-only (Expired)'
        SUSPENDED = 'suspended', 'Suspended'

    code = models.SlugField(max_length=50, unique=True)
    name_zh = models.CharField(max_length=100)
    name_ja = models.CharField(max_length=100)
    # Blank for legacy tenants created before self-service onboarding;
    # populated for external shops so new branches receive universal Japanese
    # shop defaults (no original-chain Osaka coupon or ¥130,000 float).
    business_type = models.CharField(
        max_length=20, choices=BusinessType.choices, blank=True, default='',
    )
    # Tenant-side UI module hiding: keys from FEATURE_REGISTRY that the org's
    # own admin chose to hide from navigation/screens. Always intersected with
    # platform entitlements — an org can hide an entitled module, never enable
    # one the platform turned off.
    hidden_features = models.JSONField(default=default_hidden_features, blank=True)
    plan = models.CharField(max_length=20, choices=Plan.choices, default=Plan.STARTER)
    subscription_status = models.CharField(
        max_length=20, choices=SubscriptionStatus.choices, default=SubscriptionStatus.ACTIVE,
    )
    expires_at = models.DateField(null=True, blank=True)
    # Brand logo for the customer-facing loyalty pages (register / recovery
    # / card). Either an external "https://…" URL the chain hosts itself, or
    # an inline "data:image/…;base64,…" URI when the admin uploads a file in
    # Settings (the frontend shrinks it to ≤256px first, so it stays small).
    # TextField, not URLField, to hold the data: form. Empty = name only.
    logo_url = models.TextField(blank=True, default='')
    # Business issuer profile used on commercial PDFs (Qualified Invoices /
    # Receipts / Daily & Monthly Reports / Supplier Payable sheets).
    postal_code = models.CharField(max_length=20, blank=True, default='')
    address = models.CharField(max_length=255, blank=True, default='')
    phone = models.CharField(max_length=40, blank=True, default='')
    invoice_number = models.CharField(
        max_length=20, blank=True, default='',
        help_text='Issuer Qualified Invoice registration number (T + 13 digits).',
    )
    representative = models.CharField(max_length=100, blank=True, default='')
    bank_name = models.CharField(max_length=100, blank=True, default='')
    bank_name_furigana = models.CharField(max_length=100, blank=True, default='')
    branch_name = models.CharField(max_length=100, blank=True, default='')
    branch_name_furigana = models.CharField(max_length=100, blank=True, default='')
    account_type = models.CharField(max_length=20, blank=True, default='')
    account_number = models.CharField(max_length=40, blank=True, default='')
    account_holder_furigana = models.CharField(max_length=100, blank=True, default='')
    stamp_url = models.TextField(blank=True, default='')
    # A shared operational secret (hashed with the same hasher as User
    # passwords) that unlocks editing a daily report dated before today —
    # see dailyreports.report_lock. Blank = the lock feature is off for this
    # tenant, so every existing organization behaves exactly as before until
    # an admin opts in by setting one in Settings.
    report_unlock_password_hash = models.CharField(max_length=128, blank=True, default='')
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return self.name_zh

    @property
    def effective_subscription_status(self) -> str:
        if not self.active or self.subscription_status == self.SubscriptionStatus.SUSPENDED:
            return self.SubscriptionStatus.SUSPENDED
        if self.subscription_status == self.SubscriptionStatus.READONLY_EXPIRED:
            return self.SubscriptionStatus.READONLY_EXPIRED
        if self.expires_at and self.expires_at < timezone.localdate():
            return self.SubscriptionStatus.READONLY_EXPIRED
        return self.subscription_status

    @property
    def is_readonly_expired(self) -> bool:
        return self.effective_subscription_status == self.SubscriptionStatus.READONLY_EXPIRED


class RegistrationRequest(models.Model):
    """Self-service onboarding application submitted by a prospective shop.

    Stays in `pending` until a platform superuser approves or rejects it in
    `/platform/manage`. Password is validated and hashed immediately on
    submission — plaintext is never persisted. On approval, `provision_organization`
    creates the tenant, its first branch (with clean defaults), and the admin
    account using `password_hash` directly."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    store_name_zh = models.CharField(max_length=100)
    store_name_ja = models.CharField(max_length=100)
    branch_name_zh = models.CharField(max_length=100, blank=True, default='')
    branch_name_ja = models.CharField(max_length=100, blank=True, default='')
    business_type = models.CharField(
        max_length=20, choices=Organization.BusinessType.choices, default=Organization.BusinessType.RESTAURANT,
    )
    contact_name = models.CharField(max_length=100)
    contact_phone = models.CharField(max_length=40, blank=True, default='')
    contact_email = models.EmailField(blank=True, default='')
    note = models.TextField(blank=True, default='')
    requested_account = models.CharField(max_length=150, db_index=True)
    password_hash = models.CharField(max_length=128)
    # Modules the applicant selected on /register (e.g. {"purchasing": true,
    # "promotions": false}). Pre-fills the platform operator's approval dialog.
    requested_features = models.JSONField(default=dict, blank=True)
    locale = models.CharField(max_length=2, default='ja')
    request_ip = models.CharField(max_length=64, blank=True, default='')
    reviewed_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=255, blank=True, default='')
    organization = models.ForeignKey(
        Organization, on_delete=models.SET_NULL, null=True, blank=True, related_name='registration_requests',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.requested_account} ({self.status})'


class OrganizationFeature(models.Model):
    """One row per (organization, feature module) the platform super admin
    has explicitly switched OFF (or back on). **No row = the feature is
    enabled** — so an existing tenant keeps everything until the operator
    touches it, and the future "pay per module" model is just a matter of
    inserting `enabled=False` rows. Every account in the organization
    (admin / branch / staff) inherits this — a branch can never re-enable
    what the platform turned off for its chain.

    The set of valid `feature` keys lives in common.features.FEATURE_REGISTRY,
    not as DB choices, so adding a module doesn't need a migration here."""

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='features',
    )
    feature = models.CharField(max_length=32)
    enabled = models.BooleanField(default=True)
    note = models.CharField(max_length=255, blank=True, default='')
    updated_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['organization', 'feature']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'feature'], name='unique_org_feature',
            ),
        ]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from common.features import invalidate_org_features_cache
        invalidate_org_features_cache(self.organization_id)

    def delete(self, *args, **kwargs):
        org_id = self.organization_id
        res = super().delete(*args, **kwargs)
        from common.features import invalidate_org_features_cache
        invalidate_org_features_cache(org_id)
        return res

    def __str__(self):
        return f'{self.organization_id}/{self.feature}={self.enabled}'


class AuditLog(models.Model):
    """Immutable tenant-scoped audit trail for sensitive financial and account
    mutations (month closing/reopening, purchase bulk replace, payable overrides,
    payment status updates, past-report unlocks, account changes, etc.)."""

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='audit_logs',
    )
    actor = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    actor_username = models.CharField(max_length=150, blank=True, default='')
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=64, blank=True, default='')
    target_id = models.CharField(max_length=64, blank=True, default='')
    summary = models.CharField(max_length=255, blank=True, default='')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['organization', '-created_at']),
        ]

    def __str__(self):
        return f'{self.organization_id} {self.action} by {self.actor_username}'


class DemoState(models.Model):
    """Singleton tracking the last full reset of the public demo tenant.
    Stored outside the demo Organization so `purge()` never wipes it."""

    key = models.CharField(max_length=32, unique=True, default='default')
    last_reset_at = models.DateTimeField(null=True, blank=True)
    last_reset_date = models.DateField(null=True, blank=True)

    def __str__(self):
        return f'DemoState({self.key}, date={self.last_reset_date})'


class DemoSession(models.Model):
    """Active visitor sessions for the public demo tenant, shared across
    gunicorn workers so auto-reset fires only when every visitor has left."""

    session_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_active_at = models.DateTimeField(db_index=True)
    closed_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ['-last_active_at']

    def __str__(self):
        return f'DemoSession({self.session_id})'
