from __future__ import annotations

from django.db import transaction
from rest_framework import serializers

from billing.models import CreditCustomer, Invoice, InvoiceLine
from branches.models import Branch
from common.accounting import VALID_TAX_RATES


class CreditCustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = CreditCustomer
        fields = [
            'id', 'name', 'honorific', 'contact_name', 'phone', 'email',
            'postal_code', 'address', 'payment_terms', 'note', 'active',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class InvoiceLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceLine
        fields = [
            'id', 'sort_order', 'service_date', 'description',
            'quantity', 'unit', 'unit_price', 'tax_rate', 'amount',
        ]
        read_only_fields = ['id', 'amount']
        extra_kwargs = {
            'tax_rate': {'required': False, 'allow_blank': True, 'allow_null': True},
        }

    def validate_tax_rate(self, value):
        cleaned = (value or '').strip()
        if cleaned and cleaned not in VALID_TAX_RATES:
            raise serializers.ValidationError('invalid-tax-rate')
        return cleaned


def _next_invoice_number(organization, issue_date) -> str:
    prefix = f'INV-{issue_date:%Y%m}-'
    existing = (
        Invoice.objects
        .filter(organization=organization, invoice_number__startswith=prefix)
        .values_list('invoice_number', flat=True)
    )
    max_seq = 0
    for code in existing:
        tail = code[len(prefix):]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f'{prefix}{max_seq + 1:03d}'


class InvoiceSerializer(serializers.ModelSerializer):
    lines = InvoiceLineSerializer(many=True)
    customer_name = serializers.CharField(source='customer.name', read_only=True)
    customer_honorific = serializers.CharField(source='customer.honorific', read_only=True)
    customer_postal_code = serializers.CharField(source='customer.postal_code', read_only=True)
    customer_address = serializers.CharField(source='customer.address', read_only=True)
    branch_name_zh = serializers.CharField(source='branch.name_zh', read_only=True)
    branch_name_ja = serializers.CharField(source='branch.name_ja', read_only=True)
    invoice_number = serializers.CharField(max_length=40, required=False, allow_blank=True)

    class Meta:
        model = Invoice
        fields = [
            'id', 'branch', 'branch_name_zh', 'branch_name_ja',
            'customer', 'customer_name', 'customer_honorific',
            'customer_postal_code', 'customer_address',
            'invoice_number', 'subject', 'issue_date', 'due_date',
            'status', 'paid_date', 'receipt_purpose', 'note',
            'subtotal_10', 'tax_10', 'subtotal_8', 'tax_8', 'subtotal_0', 'total_amount',
            'lines', 'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'subtotal_10', 'tax_10', 'subtotal_8', 'tax_8', 'subtotal_0', 'total_amount',
            'created_at', 'updated_at',
            # Only mark_issued / mark_paid may change these: they carry the
            # month-lock check and the audit entry a plain PATCH would skip.
            'status', 'paid_date',
        ]

    def validate(self, attrs):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        branch = attrs.get('branch') or (self.instance.branch if self.instance else None)
        customer = attrs.get('customer') or (self.instance.customer if self.instance else None)
        if user and branch:
            if branch.organization_id != user.organization_id:
                raise serializers.ValidationError({'branch': ['Unknown branch.']})
            if user.role == user.Role.BRANCH and branch.id != user.branch_id:
                raise serializers.ValidationError({'branch': ['Branch mismatch.']})
        if user and customer and customer.organization_id != user.organization_id:
            raise serializers.ValidationError({'customer': ['Unknown customer.']})
        issue_date = attrs.get('issue_date') or (self.instance.issue_date if self.instance else None)
        due_date = attrs.get('due_date') or (self.instance.due_date if self.instance else None)
        if issue_date and due_date and due_date < issue_date:
            raise serializers.ValidationError({'due_date': ['end-must-be-after-start']})
        return attrs

    def create(self, validated_data):
        lines_data = validated_data.pop('lines', [])
        user = self.context['request'].user
        org = user.organization
        if not validated_data.get('invoice_number'):
            validated_data['invoice_number'] = _next_invoice_number(org, validated_data['issue_date'])
        with transaction.atomic():
            invoice = Invoice.objects.create(organization=org, created_by=user, **validated_data)
            for idx, line in enumerate(lines_data):
                line.setdefault('sort_order', idx)
                InvoiceLine.objects.create(invoice=invoice, **line)
            invoice.recalculate_totals(save=True)
        return invoice

    def update(self, instance, validated_data):
        lines_data = validated_data.pop('lines', None)
        if not validated_data.get('invoice_number'):
            # Left blank while editing means "keep the number", not "remove it".
            validated_data.pop('invoice_number', None)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            instance.save()
            if lines_data is not None:
                instance.lines.all().delete()
                for idx, line in enumerate(lines_data):
                    line['sort_order'] = idx
                    InvoiceLine.objects.create(invoice=instance, **line)
            instance.recalculate_totals(save=True)
        return instance
