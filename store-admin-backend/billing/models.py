from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from django.conf import settings
from django.db import models

from common.accounting import TAX_RATE_0, TAX_RATE_8, TAX_RATE_10, TAX_RATE_CHOICES


class CreditCustomer(models.Model):
    """Corporate or regular credit customer (売掛先) for whom the shop issues
    Japanese Qualified Invoices (適格請求書) and Receipts (領収書)."""

    class Honorific(models.TextChoices):
        ONCHU = '御中', '御中（法人・団体）'
        SAMA = '様', '様（個人）'

    organization = models.ForeignKey(
        'organizations.Organization', on_delete=models.CASCADE, related_name='credit_customers',
    )
    name = models.CharField(max_length=150)
    honorific = models.CharField(max_length=10, choices=Honorific.choices, default=Honorific.ONCHU)
    contact_name = models.CharField(max_length=100, blank=True, default='')
    phone = models.CharField(max_length=40, blank=True, default='')
    email = models.EmailField(blank=True, default='')
    postal_code = models.CharField(max_length=20, blank=True, default='')
    address = models.CharField(max_length=255, blank=True, default='')
    payment_terms = models.CharField(max_length=120, blank=True, default='月末締め・翌月末払い')
    note = models.TextField(blank=True, default='')
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} {self.honorific}'


class Invoice(models.Model):
    """Japanese Qualified Invoice (適格請求書) & receivable tracker."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        ISSUED = 'issued', 'Issued (Unpaid)'
        PAID = 'paid', 'Paid'

    organization = models.ForeignKey(
        'organizations.Organization', on_delete=models.CASCADE, related_name='invoices',
    )
    branch = models.ForeignKey(
        'branches.Branch', on_delete=models.PROTECT, related_name='invoices',
    )
    customer = models.ForeignKey(
        CreditCustomer, on_delete=models.PROTECT, related_name='invoices',
    )
    invoice_number = models.CharField(max_length=40)
    subject = models.CharField(max_length=150, blank=True, default='')
    issue_date = models.DateField(db_index=True)
    due_date = models.DateField(db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    paid_date = models.DateField(null=True, blank=True)
    receipt_purpose = models.CharField(max_length=120, blank=True, default='お食事代として')
    note = models.TextField(blank=True, default='')

    # Tax-inclusive (内税) Japanese Qualified Invoice breakdown
    subtotal_10 = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    tax_10 = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    subtotal_8 = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    tax_8 = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    subtotal_0 = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    total_amount = models.DecimalField(max_digits=12, decimal_places=0, default=0)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-issue_date', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'invoice_number'],
                name='unique_invoice_number_per_org',
            ),
        ]

    def __str__(self):
        return f'{self.invoice_number} ({self.customer.name})'

    def recalculate_totals(self, save: bool = True) -> None:
        s10 = Decimal('0')
        s8 = Decimal('0')
        s0 = Decimal('0')
        total = Decimal('0')
        for line in self.lines.all():
            amt = Decimal(line.amount or 0)
            total += amt
            if line.tax_rate == TAX_RATE_10:
                s10 += amt
            elif line.tax_rate == TAX_RATE_8:
                s8 += amt
            elif line.tax_rate == TAX_RATE_0:
                s0 += amt
            # Unspecified / blank tax_rate contributes to total_amount without
            # being silently attributed to 10%.
        # Japanese consumption tax (内税): floor(inclusive * rate / (100 + rate))
        t10 = (s10 * Decimal('10') / Decimal('110')).quantize(Decimal('1'), rounding=ROUND_FLOOR)
        t8 = (s8 * Decimal('8') / Decimal('108')).quantize(Decimal('1'), rounding=ROUND_FLOOR)
        self.subtotal_10 = s10
        self.tax_10 = t10
        self.subtotal_8 = s8
        self.tax_8 = t8
        self.subtotal_0 = s0
        self.total_amount = total
        if save:
            self.save(update_fields=[
                'subtotal_10', 'tax_10', 'subtotal_8', 'tax_8', 'subtotal_0', 'total_amount', 'updated_at',
            ])


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='lines')
    sort_order = models.PositiveSmallIntegerField(default=0)
    service_date = models.DateField(null=True, blank=True)
    description = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1'))
    unit = models.CharField(max_length=20, blank=True, default='式')
    unit_price = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    tax_rate = models.CharField(max_length=10, choices=TAX_RATE_CHOICES, blank=True, default='')
    amount = models.DecimalField(max_digits=12, decimal_places=0, default=0)

    class Meta:
        ordering = ['sort_order', 'id']

    def save(self, *args, **kwargs):
        self.amount = (Decimal(self.quantity or 0) * Decimal(self.unit_price or 0)).quantize(
            Decimal('1'), rounding=ROUND_HALF_UP,
        )
        super().save(*args, **kwargs)
