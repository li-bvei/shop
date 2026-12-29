from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from common.accounting import VALID_EXPENSE_CATEGORIES, VALID_TAX_RATES
from paymentmethods.models import PaymentMethodDef

from .models import CashRegisterDefaults, DailyReport, DailyReportHistory


CASH_REGISTER_DENOMINATIONS = ('10000', '5000', '1000', '500', '100', '50', '10', '5', '1')


def clean_cash_register_float(value):
    """Validates a {denomination: count} float and returns it with every
    float denomination present (missing/blank → 0), non-negative integers only."""
    if not isinstance(value, dict):
        raise serializers.ValidationError({'cash_register_float': ['Must be an object.']})
    unknown = sorted(set(map(str, value)) - set(CashRegisterDefaults.FLOAT_DENOMINATIONS))
    if unknown:
        raise serializers.ValidationError({
            'cash_register_float': [f'unknown-denomination:{key}' for key in unknown],
        })
    cleaned = {}
    for denomination in CashRegisterDefaults.FLOAT_DENOMINATIONS:
        raw = value.get(denomination, 0)
        try:
            count = Decimal(str(raw if raw not in (None, '') else 0))
        except (InvalidOperation, TypeError, ValueError):
            raise serializers.ValidationError({'cash_register_float': [f'invalid-count:{denomination}']})
        if count < 0 or count != count.to_integral_value():
            raise serializers.ValidationError({'cash_register_float': [f'non-negative-integer-required:{denomination}']})
        cleaned[denomination] = int(count)
    return cleaned


class CashRegisterDefaultsSerializer(serializers.ModelSerializer):
    class Meta:
        model = CashRegisterDefaults
        fields = ['denomination_defaults', 'expected_total', 'updated_at']
        read_only_fields = ['updated_at']

    def validate_denomination_defaults(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError('Must be an object.')
        unknown = sorted(set(value) - set(CashRegisterDefaults.FLOAT_DENOMINATIONS))
        if unknown:
            raise serializers.ValidationError(f'unknown denominations: {unknown}')
        cleaned = {}
        for key, raw in value.items():
            try:
                count = int(raw)
            except (TypeError, ValueError):
                raise serializers.ValidationError(f'invalid count for {key}')
            if count < 0:
                raise serializers.ValidationError(f'negative count for {key}')
            cleaned[key] = count
        return cleaned


class DailyReportSerializer(serializers.ModelSerializer):
    cash_remaining = serializers.SerializerMethodField()
    class Meta:
        model = DailyReport
        fields = [
            'id', 'branch', 'date', 'person_in_charge',
            'total_revenue', 'total_customers', 'group_count',
            'morning_revenue', 'morning_customers', 'morning_group_count',
            'payment_amounts', 'expenses', 'cash_register_counts', 'cash_register_float', 'cash_remaining',
            'note', 'updated_by', 'updated_at',
        ]
        read_only_fields = ['updated_by', 'updated_at', 'cash_remaining']
        extra_kwargs = {
            # Branch-role users never submit a branch — BranchScopedQuerysetMixin
            # injects request.user.branch_id in perform_create.
            'branch': {'required': False},
        }

    def create(self, validated_data):
        validated_data['updated_by'] = self.context['request'].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data['updated_by'] = self.context['request'].user
        return super().update(instance, validated_data)

    def _effective_branch(self, attrs):
        if self.instance:
            return self.instance.branch
        branch = attrs.get('branch')
        request = self.context.get('request')
        if not branch and request and request.user.branch_id:
            branch = request.user.branch
        return branch

    def validate(self, attrs):
        branch = self._effective_branch(attrs)
        person = attrs.get('person_in_charge', self.instance.person_in_charge if self.instance else None)
        if person and branch and person.branch_id != branch.id:
            raise serializers.ValidationError({'person_in_charge': ['person-in-charge-branch-mismatch']})

        raw = attrs.get('payment_amounts', self.instance.payment_amounts if self.instance else {}) or {}
        methods = {str(m.id): m for m in PaymentMethodDef.objects.filter(branch=branch)} if branch else {}
        unknown = sorted(set(map(str, raw.keys())) - set(methods))
        if unknown:
            raise serializers.ValidationError({'payment_amounts': [f'unknown-payment-method:{key}' for key in unknown]})
        cleaned = {}
        for key, value in raw.items():
            # The cash row is always recomputed server-side (DailyReport.save)
            # and may legitimately be negative, so whatever the client echoes
            # back for it (or what is already stored) is ignored, not
            # validated — checking it first made every re-save of a
            # negative-cash day fail with non-negative-yen-required.
            if methods[str(key)].protected:
                continue
            try:
                amount = Decimal(str(value))
            except (InvalidOperation, TypeError, ValueError):
                raise serializers.ValidationError({'payment_amounts': [f'invalid-amount:{key}']})
            if amount < 0 or amount != amount.to_integral_value():
                raise serializers.ValidationError({'payment_amounts': [f'non-negative-yen-required:{key}']})
            cleaned[str(key)] = int(amount)
        # No cap against total_revenue: computed cash may legitimately go
        # negative (expenses paid out of pocket, a short previous day).
        attrs['payment_amounts'] = cleaned

        raw_cash_counts = attrs.get(
            'cash_register_counts',
            self.instance.cash_register_counts if self.instance else {},
        ) or {}
        if not isinstance(raw_cash_counts, dict):
            raise serializers.ValidationError({'cash_register_counts': ['Must be an object.']})
        unknown_cash_denominations = sorted(set(map(str, raw_cash_counts)) - set(CASH_REGISTER_DENOMINATIONS))
        if unknown_cash_denominations:
            raise serializers.ValidationError({
                'cash_register_counts': [
                    f'unknown-denomination:{key}' for key in unknown_cash_denominations
                ],
            })
        cleaned_cash_counts = {}
        for denomination in CASH_REGISTER_DENOMINATIONS:
            raw_count = raw_cash_counts.get(denomination, 0)
            try:
                count = Decimal(str(raw_count))
            except (InvalidOperation, TypeError, ValueError):
                raise serializers.ValidationError({
                    'cash_register_counts': [f'invalid-count:{denomination}'],
                })
            if count < 0 or count != count.to_integral_value():
                raise serializers.ValidationError({
                    'cash_register_counts': [f'non-negative-integer-required:{denomination}'],
                })
            cleaned_cash_counts[denomination] = int(count)
        attrs['cash_register_counts'] = cleaned_cash_counts

        # Only validated when the client actually sent it — a client that
        # predates the field (e.g. an old offline draft) must leave the
        # stored float alone rather than have it reset to zeros.
        if 'cash_register_float' in attrs:
            attrs['cash_register_float'] = clean_cash_register_float(attrs['cash_register_float'])

        expenses = attrs.get('expenses', self.instance.expenses if self.instance else []) or []
        for index, expense in enumerate(expenses):
            try:
                amount = Decimal(str(expense.get('amount', 0)))
            except (InvalidOperation, TypeError, ValueError):
                raise serializers.ValidationError({'expenses': [f'invalid-amount:{index}']})
            if amount < 0:
                raise serializers.ValidationError({'expenses': [f'non-negative-amount-required:{index}']})
            category = expense.get('category')
            if category not in (None, '') and category not in VALID_EXPENSE_CATEGORIES:
                raise serializers.ValidationError({'expenses': [f'invalid-expense-category:{index}']})
            tax_rate = expense.get('taxRate')
            if tax_rate not in (None, '') and str(tax_rate) not in VALID_TAX_RATES:
                raise serializers.ValidationError({'expenses': [f'invalid-tax-rate:{index}']})
        return attrs

    def get_cash_remaining(self, obj):
        # Reuse a per-serializer cache of protected cash method IDs by branch
        # so listing many reports doesn't trigger an N+1 query.
        cash_ids = self.context.setdefault('_cash_method_ids', {})
        if obj.branch_id not in cash_ids:
            cash = PaymentMethodDef.objects.filter(branch_id=obj.branch_id, protected=True).first()
            cash_ids[obj.branch_id] = str(cash.id) if cash else None
        cash_key = cash_ids[obj.branch_id]
        cash_amount = Decimal(str((obj.payment_amounts or {}).get(cash_key, 0))) if cash_key else Decimal(0)
        expenses = sum(Decimal(str(e.get('amount', 0) or 0)) for e in (obj.expenses or []))
        return cash_amount - expenses


class DailyReportHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyReportHistory
        fields = [
            'id', 'branch', 'date', 'saved_at', 'edited_by', 'edited_by_name',
            'person_in_charge', 'total_revenue', 'cash_remaining', 'data',
        ]
        read_only_fields = ['saved_at', 'edited_by', 'edited_by_name']
        extra_kwargs = {'branch': {'required': False}}

    def create(self, validated_data):
        user = self.context['request'].user
        validated_data['edited_by'] = user
        validated_data['edited_by_name'] = user.username
        return super().create(validated_data)

    def validate(self, attrs):
        branch = attrs.get('branch')
        request = self.context.get('request')
        if not branch and request and request.user.branch_id:
            branch = request.user.branch
        person = attrs.get('person_in_charge')
        if person and branch and person.branch_id != branch.id:
            raise serializers.ValidationError({'person_in_charge': ['person-in-charge-branch-mismatch']})
        # A history row is a server-trusted snapshot of the already saved
        # report. Never accept a client-computed cash remainder.
        data = attrs.get('data') or {}
        report = DailyReport.objects.filter(branch=branch, date=attrs.get('date')).first()
        if report:
            cash = PaymentMethodDef.objects.filter(branch=branch, protected=True).first()
            cash_amount = Decimal(str((report.payment_amounts or {}).get(str(cash.id), 0))) if cash else Decimal(0)
            expenses = sum(Decimal(str(e.get('amount', 0) or 0)) for e in (report.expenses or []))
            attrs['total_revenue'] = report.total_revenue
            attrs['cash_remaining'] = cash_amount - expenses
            attrs['person_in_charge'] = report.person_in_charge
            data['paymentAmounts'] = report.payment_amounts
            data['expenses'] = report.expenses
            attrs['data'] = data
        return attrs
