from django.conf import settings
from django.db import models

from common.accounting import EXPENSE_CATEGORY_CHOICES, TAX_RATE_CHOICES


class MonthlyExpense(models.Model):
    """Non-daily-report monthly / fixed operating expenses (rent, utilities,
    telecom, subscriptions, platform fees, accountant fees, etc.).

    Stored per branch and calendar month (`month` is always the 1st of the
    month). Items marked `is_recurring=True` can be copied into the next
    month with a single click (`POST /api/monthly-expenses/copy_previous/`),
    saving store owners from re-typing rent and fixed bills every month."""

    branch = models.ForeignKey(
        'branches.Branch', on_delete=models.CASCADE, related_name='monthly_expenses',
    )
    month = models.DateField(help_text='Always stored as the 1st of the target month.')
    category = models.CharField(
        max_length=40, choices=EXPENSE_CATEGORY_CHOICES, default='other',
    )
    name = models.CharField(max_length=150)
    amount = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    tax_rate = models.CharField(max_length=10, choices=TAX_RATE_CHOICES, blank=True, default='')
    is_recurring = models.BooleanField(default=True)
    note = models.CharField(max_length=255, blank=True, default='')
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-month', 'category', 'id']
        indexes = [
            models.Index(fields=['branch', 'month']),
        ]

    def __str__(self):
        return f'{self.branch_id} {self.month:%Y-%m} {self.name} ¥{self.amount}'


class MonthlyClosing(models.Model):
    """Month-end lock (月次締め) for one branch + calendar month.

    Once `status='closed'`, all writes to DailyReport, PurchaseRecord, and
    MonthlyExpense for that branch and month are blocked server-side (`month-
    closed`) so a tax accountant (税理士) can export journals and file monthly
    books with confidence that store staff won't retroactively edit figures.
    Only an org admin may reopen a closed month (recording `reopen_reason` and
    writing an AuditLog entry). Also holds `accountant_note` for handoff notes."""

    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        CLOSED = 'closed', 'Closed'

    branch = models.ForeignKey(
        'branches.Branch', on_delete=models.CASCADE, related_name='monthly_closings',
    )
    month = models.DateField(help_text='Always stored as the 1st of the target month.')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    accountant_note = models.TextField(blank=True, default='')
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopen_reason = models.CharField(max_length=255, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-month', 'branch_id']
        constraints = [
            models.UniqueConstraint(
                fields=['branch', 'month'], name='unique_monthly_closing_per_branch_month',
            ),
        ]

    def __str__(self):
        return f'{self.branch_id} {self.month:%Y-%m} [{self.status}]'
