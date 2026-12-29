from django.db.models import Sum
from django.utils import timezone
from rest_framework import serializers

from common.accounting import INVOICE_NUMBER_RE, VALID_TAX_RATES

from .models import PurchaseRecord, Supplier


class SupplierSerializer(serializers.ModelSerializer):
    payable_override = serializers.SerializerMethodField()
    monthly_payable = serializers.SerializerMethodField()
    branch_payables = serializers.SerializerMethodField()
    payment_status = serializers.SerializerMethodField()

    class Meta:
        model = Supplier
        fields = [
            'id', 'name', 'category', 'contact', 'phone', 'address',
            'bank_name', 'bank_name_furigana', 'branch_name', 'branch_name_furigana',
            'account_type', 'account_number', 'account_holder_furigana',
            'invoice_number', 'default_tax_rate',
            'note', 'payable_override', 'monthly_payable', 'branch_payables', 'payment_status',
        ]
        extra_kwargs = {
            'default_tax_rate': {'required': False, 'allow_blank': True, 'allow_null': True},
        }

    def validate_invoice_number(self, value):
        cleaned = (value or '').strip().upper()
        if cleaned and not INVOICE_NUMBER_RE.match(cleaned):
            raise serializers.ValidationError('invalid-invoice-number')
        return cleaned

    def validate_default_tax_rate(self, value):
        cleaned = (value or '').strip()
        if cleaned and cleaned not in VALID_TAX_RATES:
            raise serializers.ValidationError('invalid-tax-rate')
        return cleaned

    def get_payment_status(self, obj):
        entry = self.context.get('payment_statuses', {}).get(obj.id)
        if not entry:
            return {'paid': False, 'paid_date': None, 'note': ''}
        if isinstance(entry, dict):
            paid_date = entry.get('paid_date')
            return {
                'paid': bool(entry.get('paid')),
                'paid_date': paid_date.isoformat() if hasattr(paid_date, 'isoformat') else paid_date,
                'note': entry.get('note') or '',
            }
        return {
            'paid': entry.paid,
            'paid_date': entry.paid_date.isoformat() if entry.paid_date else None,
            'note': entry.note,
        }

    # Per-branch breakdown of this same month's payable, always across every
    # branch regardless of the `branch` query param (that param only narrows
    # monthly_payable above) — see SupplierViewSet.get_serializer_context for
    # how it's computed. Branches with nothing owed are left out entirely.
    def get_branch_payables(self, obj):
        return self.context.get('branch_payables', {}).get(obj.id, [])

    def get_monthly_payable(self, obj):
        override = self.get_payable_override(obj)
        if override is not None:
            return override
        month = self.context.get('payable_month') or timezone.localdate().replace(day=1)
        branch_id = self.context.get('payable_branch_id')
        if not branch_id and 'branch_payables' in self.context and self.context.get('branch_payables_complete'):
            # All branches (admin): the sum of each branch's payable, where a
            # branch's manual figure replaces its purchases. Summing purchase
            # records alone left every manual correction out of the total
            # (and out of the PDF built from it).
            return sum((bp['amount'] for bp in self.get_branch_payables(obj)), 0)
        records = obj.purchase_records.filter(date__year=month.year, date__month=month.month)
        if branch_id:
            records = records.filter(branch_id=branch_id)
        total = records.aggregate(total=Sum('amount'))['total']
        return total or 0

    def get_payable_override(self, obj):
        return self.context.get('payable_overrides', {}).get(obj.id)


class PurchaseRecordSerializer(serializers.ModelSerializer):
    # Populated by the view (list/retrieve) from a bulk-computed lookup
    # passed in via serializer context — never queried per-row here, which
    # would turn a list of 50 records into 50+ extra queries.
    price_direction = serializers.SerializerMethodField()
    prior_month_avg_unit_price = serializers.SerializerMethodField()
    price_delta_amount = serializers.SerializerMethodField()
    price_delta_percent = serializers.SerializerMethodField()
    # A second, separate comparison basis — see
    # purchasing.services.compute_prior_purchase_deltas for why this isn't
    # just derived from the fields above.
    prior_purchase_unit_price = serializers.SerializerMethodField()
    prior_purchase_direction = serializers.SerializerMethodField()
    prior_purchase_delta_amount = serializers.SerializerMethodField()
    prior_purchase_delta_percent = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseRecord
        fields = [
            'id', 'date', 'branch', 'supplier', 'record_type', 'tax_rate', 'item_name', 'item_name_normalized',
            'quantity', 'unit_price', 'amount', 'note',
            'price_direction', 'prior_month_avg_unit_price',
            'price_delta_amount', 'price_delta_percent',
            'prior_purchase_unit_price', 'prior_purchase_direction',
            'prior_purchase_delta_amount', 'prior_purchase_delta_percent',
        ]
        read_only_fields = ['amount', 'item_name_normalized']
        extra_kwargs = {
            # Branch-role users never submit a branch — BranchScopedQuerysetMixin
            # injects request.user.branch_id in perform_create. Admins still
            # must supply one; that's enforced in the mixin, not here.
            'branch': {'required': False},
            'tax_rate': {'required': False, 'allow_blank': True, 'allow_null': True},
        }

    def validate_tax_rate(self, value):
        cleaned = (value or '').strip()
        if cleaned and cleaned not in VALID_TAX_RATES:
            raise serializers.ValidationError('invalid-tax-rate')
        return cleaned

    def validate_quantity(self, value):
        if value < 0:
            raise serializers.ValidationError('must-be-non-negative')
        return value

    def validate_unit_price(self, value):
        if value < 0:
            raise serializers.ValidationError('must-be-non-negative')
        return value

    def get_price_direction(self, obj):
        lookup = self.context.get('price_comparisons', {})
        entry = lookup.get(obj.id)
        return entry['direction'] if entry else None

    def get_prior_month_avg_unit_price(self, obj):
        lookup = self.context.get('price_comparisons', {})
        entry = lookup.get(obj.id)
        return entry['prior_avg'] if entry else None

    def get_price_delta_amount(self, obj):
        entry = self.context.get('price_comparisons', {}).get(obj.id)
        return entry['delta_amount'] if entry else None

    def get_price_delta_percent(self, obj):
        entry = self.context.get('price_comparisons', {}).get(obj.id)
        return entry['delta_percent'] if entry else None

    def get_prior_purchase_unit_price(self, obj):
        entry = self.context.get('prior_purchase_deltas', {}).get(obj.id)
        return entry['prior_unit_price'] if entry else None

    def get_prior_purchase_direction(self, obj):
        entry = self.context.get('prior_purchase_deltas', {}).get(obj.id)
        return entry['direction'] if entry else None

    def get_prior_purchase_delta_amount(self, obj):
        entry = self.context.get('prior_purchase_deltas', {}).get(obj.id)
        return entry['delta_amount'] if entry else None

    def get_prior_purchase_delta_percent(self, obj):
        entry = self.context.get('prior_purchase_deltas', {}).get(obj.id)
        return entry['delta_percent'] if entry else None

    def validate(self, attrs):
        instance = self.instance
        branch = attrs.get('branch', instance.branch if instance else None)
        supplier = attrs.get('supplier', instance.supplier if instance else None)
        request = self.context.get('request')
        if not branch and request and request.user.branch_id:
            branch = request.user.branch
        if branch and supplier and branch.organization_id != supplier.organization_id:
            raise serializers.ValidationError({'supplier': ['supplier-outside-organization']})
        if (
            supplier and request and request.user.is_authenticated
            and supplier.organization_id != request.user.organization_id
        ):
            raise serializers.ValidationError({'supplier': ['supplier-outside-organization']})
        return attrs
