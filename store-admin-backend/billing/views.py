from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from billing.models import CreditCustomer, Invoice
from billing.serializers import CreditCustomerSerializer, InvoiceSerializer
from branches.models import Branch
from common.audit import log_audit
from common.monthly_lock import assert_month_open
from dailyreports.models import DailyReport
from paymentmethods.models import PaymentMethodDef


class CreditCustomerViewSet(viewsets.ModelViewSet):
    serializer_class = CreditCustomerSerializer

    def get_queryset(self):
        qs = CreditCustomer.objects.filter(organization_id=self.request.user.organization_id)
        if self.request.query_params.get('active_only') in ('1', 'true'):
            qs = qs.filter(active=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization)

    def perform_destroy(self, instance):
        try:
            super().perform_destroy(instance)
        except ProtectedError:
            raise ValidationError({'detail': ['customer-has-invoices']})


class InvoiceViewSet(viewsets.ModelViewSet):
    serializer_class = InvoiceSerializer

    def get_queryset(self):
        user = self.request.user
        qs = (
            Invoice.objects
            .filter(organization_id=user.organization_id)
            .select_related('branch', 'customer')
            .prefetch_related('lines')
        )
        if user.role == user.Role.BRANCH:
            qs = qs.filter(branch_id=user.branch_id)
        else:
            branch_id = self.request.query_params.get('branch')
            if branch_id:
                qs = qs.filter(branch_id=branch_id)
        month = (self.request.query_params.get('month') or '').strip()
        if month:
            try:
                y, m = month.split('-')
                start = date(int(y), int(m), 1)
                end = date(int(y) + (1 if int(m) == 12 else 0), 1 if int(m) == 12 else int(m) + 1, 1)
                qs = qs.filter(issue_date__gte=start, issue_date__lt=end)
            except ValueError:
                pass
        customer_id = self.request.query_params.get('customer')
        if customer_id:
            qs = qs.filter(customer_id=customer_id)
        status_param = self.request.query_params.get('status')
        if status_param:
            qs = qs.filter(status=status_param)
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        branch = serializer.validated_data.get('branch')
        branch_id = branch.id if branch else user.branch_id
        issue_date = serializer.validated_data.get('issue_date')
        assert_month_open(branch_id, issue_date)
        try:
            invoice = serializer.save()
        except IntegrityError:
            raise ValidationError({'invoice_number': ['duplicate-invoice-number']})
        log_audit(
            organization=user.organization, actor=user,
            action='invoice.create', target_type='invoice', target_id=invoice.id,
            summary=f'{invoice.invoice_number} ({invoice.customer.name}) ¥{int(invoice.total_amount)}',
        )

    def perform_update(self, serializer):
        instance = serializer.instance
        if instance.status == Invoice.Status.PAID:
            raise ValidationError({'status': ['paid-invoice-immutable']})
        new_date = serializer.validated_data.get('issue_date') or instance.issue_date
        new_branch = serializer.validated_data.get('branch') or instance.branch
        assert_month_open(instance.branch_id, instance.issue_date)
        assert_month_open(new_branch.id, new_date)
        try:
            invoice = serializer.save()
        except IntegrityError:
            raise ValidationError({'invoice_number': ['duplicate-invoice-number']})
        log_audit(
            organization=self.request.user.organization, actor=self.request.user,
            action='invoice.update', target_type='invoice', target_id=invoice.id,
            summary=f'{invoice.invoice_number} ({invoice.customer.name}) ¥{int(invoice.total_amount)}',
        )

    def perform_destroy(self, instance):
        if instance.status != Invoice.Status.DRAFT:
            raise ValidationError({'status': ['only-draft-invoice-deletable']})
        assert_month_open(instance.branch_id, instance.issue_date)
        summary = f'{instance.invoice_number} ({instance.customer.name})'
        inv_id = instance.id
        super().perform_destroy(instance)
        log_audit(
            organization=self.request.user.organization, actor=self.request.user,
            action='invoice.delete', target_type='invoice', target_id=inv_id,
            summary=summary,
        )

    @action(detail=True, methods=['post'])
    def mark_issued(self, request, pk=None):
        invoice = self.get_object()
        # On a paid invoice this withdraws the payment, which belongs to the
        # month it was received in rather than the month of issue.
        was_paid = invoice.status == Invoice.Status.PAID
        assert_month_open(invoice.branch_id, invoice.paid_date if was_paid else invoice.issue_date)
        invoice.status = Invoice.Status.ISSUED
        invoice.paid_date = None
        invoice.save(update_fields=['status', 'paid_date', 'updated_at'])
        log_audit(
            organization=request.user.organization, actor=request.user,
            action='invoice.unpaid' if was_paid else 'invoice.issue', target_type='invoice', target_id=invoice.id,
            summary=f'{invoice.invoice_number} ({invoice.customer.name}) ¥{int(invoice.total_amount)}',
        )
        return Response(self.get_serializer(invoice).data)

    @action(detail=True, methods=['post'])
    def mark_paid(self, request, pk=None):
        invoice = self.get_object()
        paid_date_raw = (request.data.get('paid_date') or '').strip()
        paid_date = timezone.localdate()
        if paid_date_raw:
            try:
                paid_date = date.fromisoformat(paid_date_raw)
            except ValueError:
                raise ValidationError({'paid_date': ['Invalid date format YYYY-MM-DD.']})
        if invoice.status == Invoice.Status.PAID:
            assert_month_open(invoice.branch_id, invoice.paid_date)
        elif invoice.status == Invoice.Status.DRAFT:
            assert_month_open(invoice.branch_id, invoice.issue_date)
        assert_month_open(invoice.branch_id, paid_date)
        invoice.status = Invoice.Status.PAID
        invoice.paid_date = paid_date
        invoice.save(update_fields=['status', 'paid_date', 'updated_at'])
        log_audit(
            organization=request.user.organization, actor=request.user,
            action='invoice.paid', target_type='invoice', target_id=invoice.id,
            summary=f'{invoice.invoice_number} paid on {paid_date}',
        )
        return Response(self.get_serializer(invoice).data)

    @action(detail=False, methods=['get'])
    def reconciliation(self, request):
        """Compares total Invoices issued for the month against DailyReport
        `onCredit` (掛金) totals so managers immediately spot unbilled credit."""
        month = (request.query_params.get('month') or '').strip()
        if not month:
            today = timezone.localdate()
            month = f'{today:%Y-%m}'
        try:
            y, m = month.split('-')
            start = date(int(y), int(m), 1)
            end = date(int(y) + (1 if int(m) == 12 else 0), 1 if int(m) == 12 else int(m) + 1, 1)
        except ValueError:
            raise ValidationError({'month': ['Required, format YYYY-MM.']})

        user = request.user
        if user.role in (user.Role.ADMIN, user.Role.ACCOUNTANT):
            branch_param = request.query_params.get('branch')
            qs_b = Branch.objects.filter(organization_id=user.organization_id)
            if branch_param:
                qs_b = qs_b.filter(id=branch_param)
            branch_ids = list(qs_b.values_list('id', flat=True))
        else:
            branch_ids = [user.branch_id]

        # Sum onCredit payment method across DailyReports in this month
        credit_pm_ids = {
            str(pm_id)
            for pm_id in PaymentMethodDef.objects.filter(
                branch_id__in=branch_ids, code='onCredit',
            ).values_list('id', flat=True)
        }
        on_credit_total = Decimal('0')
        if credit_pm_ids:
            for dr in DailyReport.objects.filter(branch_id__in=branch_ids, date__gte=start, date__lt=end).only('payment_amounts'):
                pa = dr.payment_amounts or {}
                for pm_id in credit_pm_ids:
                    val = pa.get(pm_id)
                    if val:
                        on_credit_total += Decimal(str(val))

        month_invoices = Invoice.objects.filter(
            organization_id=user.organization_id,
            branch_id__in=branch_ids,
            issue_date__gte=start,
            issue_date__lt=end,
        )
        invoiced_total = sum((Decimal(i.total_amount) for i in month_invoices), Decimal('0'))
        paid_total = sum((Decimal(i.total_amount) for i in month_invoices if i.status == Invoice.Status.PAID), Decimal('0'))
        unpaid_total = sum((Decimal(i.total_amount) for i in month_invoices if i.status == Invoice.Status.ISSUED), Decimal('0'))

        today = timezone.localdate()
        overdue_qs = Invoice.objects.filter(
            organization_id=user.organization_id,
            branch_id__in=branch_ids,
            status=Invoice.Status.ISSUED,
            due_date__lt=today,
        )
        overdue_count = overdue_qs.count()
        overdue_amount = sum((Decimal(i.total_amount) for i in overdue_qs), Decimal('0'))

        return Response({
            'month': month,
            'dailyReportOnCreditTotal': str(int(on_credit_total)),
            'invoicedTotal': str(int(invoiced_total)),
            'difference': str(int(invoiced_total - on_credit_total)),
            'paidTotal': str(int(paid_total)),
            'unpaidTotal': str(int(unpaid_total)),
            'overdueCount': overdue_count,
            'overdueAmount': str(int(overdue_amount)),
        })
