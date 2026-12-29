from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models

from common.accounting import TAX_RATE_CHOICES

from .utils import normalize_item_name


class Supplier(models.Model):
    # Suppliers are shared master data *within* an Organization (any branch
    # in the same Organization can use the same supplier record) but never
    # across Organizations.
    organization = models.ForeignKey(
        'organizations.Organization', on_delete=models.PROTECT, related_name='suppliers',
    )
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=100, blank=True)
    contact = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    address = models.CharField(max_length=255, blank=True)
    # Remittance account, split into the fields a Japanese bank transfer slip
    # actually needs. Furigana readings are free text (not derived from the
    # kanji fields) since some names have more than one plausible reading and
    # only the supplier can say which one their bank has on file.
    bank_name = models.CharField(max_length=100, blank=True)
    bank_name_furigana = models.CharField(max_length=100, blank=True)
    branch_name = models.CharField(max_length=100, blank=True)
    branch_name_furigana = models.CharField(max_length=100, blank=True)
    account_type = models.CharField(max_length=20, blank=True)
    account_number = models.CharField(max_length=30, blank=True)
    account_holder_furigana = models.CharField(max_length=255, blank=True)
    # Japanese Qualified Invoice System issuer number (T + 13 digits).
    invoice_number = models.CharField(max_length=32, blank=True, default='')
    # Default consumption tax rate applied to new purchase lines from this supplier (optional).
    default_tax_rate = models.CharField(max_length=10, choices=TAX_RATE_CHOICES, blank=True, default='')
    note = models.TextField(blank=True)
    payable_override = models.DecimalField(
        max_digits=12, decimal_places=0, null=True, blank=True,
        help_text='Manual override for this month\'s payable; null means auto-computed from purchase records.',
    )

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class SupplierMonthlyPayableOverride(models.Model):
    """A branch/month-specific manual replacement for the calculated total."""

    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='monthly_payable_overrides')
    branch = models.ForeignKey('branches.Branch', on_delete=models.CASCADE, related_name='+')
    # Always stored as the first day of the selected calendar month.
    month = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['supplier', 'branch', 'month'], name='unique_supplier_branch_month_payable_override',
            ),
        ]


class SupplierMonthlyPayment(models.Model):
    """Tracks whether a supplier's monthly payable has been settled (paid / unpaid)
    for a given month and branch scope (`__all__` for org-wide settlement, or a
    specific Branch.id for per-branch settlement)."""

    ALL_BRANCHES_SCOPE = '__all__'

    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='monthly_payments')
    branch_scope = models.CharField(max_length=64, default=ALL_BRANCHES_SCOPE)
    month = models.DateField(help_text='Always stored as the 1st of the target month.')
    paid = models.BooleanField(default=False)
    paid_date = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True, default='')
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['supplier', 'branch_scope', 'month'],
                name='unique_supplier_monthly_payment',
            ),
        ]


class PurchaseItemSeed(models.Model):
    """Autocomplete-only item seed; it never contributes to purchasing totals."""

    branch = models.ForeignKey('branches.Branch', on_delete=models.CASCADE, related_name='purchase_item_seeds')
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='+')
    item_name = models.CharField(max_length=150)
    item_name_normalized = models.CharField(max_length=150)
    last_unit_price = models.DecimalField(max_digits=12, decimal_places=0, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['branch', 'supplier', 'item_name_normalized'], name='unique_purchase_item_seed',
            ),
        ]


class PurchaseRecord(models.Model):
    class RecordType(models.TextChoices):
        PURCHASE = 'purchase', 'Purchase'
        RETURN = 'return', 'Return / Credit'

    date = models.DateField()
    branch = models.ForeignKey('branches.Branch', on_delete=models.CASCADE, related_name='purchase_records')
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='purchase_records')
    record_type = models.CharField(
        max_length=16, choices=RecordType.choices, default=RecordType.PURCHASE,
    )
    tax_rate = models.CharField(max_length=10, choices=TAX_RATE_CHOICES, blank=True, default='')
    item_name = models.CharField(max_length=150)
    # Derived from item_name on every save (see normalize_item_name) — never
    # set directly. Used to group the same product across whitespace/width
    # variations for month-over-month price comparison and search.
    item_name_normalized = models.CharField(max_length=150, blank=True, db_index=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    amount = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-date', '-id']
        indexes = [
            models.Index(fields=['branch', 'supplier', 'item_name_normalized']),
        ]

    def __str__(self):
        return f'{self.date} {self.item_name}'

    def save(self, *args, **kwargs):
        # Amount and the normalized item name are always derived
        # server-side — never trust a client-supplied value for either.
        # Whole yen, rounded half up (四捨五入) — the same rule the entry
        # screen's preview uses. Left to the DecimalField it was rounded
        # half-to-even on save, so 2.5 yen became 2 while the preview said 3.
        raw_amount = (Decimal(self.quantity) * Decimal(self.unit_price)).quantize(
            Decimal('1'), rounding=ROUND_HALF_UP,
        )
        if self.record_type == self.RecordType.RETURN:
            self.amount = -abs(raw_amount)
        else:
            self.amount = raw_amount
        self.item_name_normalized = normalize_item_name(self.item_name)
        super().save(*args, **kwargs)
