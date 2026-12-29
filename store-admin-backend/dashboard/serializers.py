from datetime import date

from rest_framework import serializers

from common.accounting import VALID_EXPENSE_CATEGORIES, VALID_TAX_RATES

from .models import MonthlyExpense


class MonthlyExpenseSerializer(serializers.ModelSerializer):
    # Accept YYYY-MM or YYYY-MM-DD for `month` and normalize to the 1st of month.
    month = serializers.CharField()

    class Meta:
        model = MonthlyExpense
        fields = [
            'id', 'branch', 'month', 'category', 'name', 'amount',
            'tax_rate', 'is_recurring', 'note', 'updated_at',
        ]
        read_only_fields = ['updated_at']
        extra_kwargs = {
            'branch': {'required': False},
            'tax_rate': {'required': False, 'allow_blank': True, 'allow_null': True},
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['month'] = instance.month.strftime('%Y-%m')
        return data

    def validate_month(self, value):
        raw = (value or '').strip()
        try:
            if len(raw) == 7:
                parsed = date.fromisoformat(f'{raw}-01')
            else:
                parsed = date.fromisoformat(raw).replace(day=1)
        except ValueError:
            raise serializers.ValidationError('Must be in YYYY-MM format.')
        return parsed

    def validate_category(self, value):
        if value not in VALID_EXPENSE_CATEGORIES:
            raise serializers.ValidationError('invalid-expense-category')
        return value

    def validate_tax_rate(self, value):
        cleaned = (value or '').strip()
        if cleaned and cleaned not in VALID_TAX_RATES:
            raise serializers.ValidationError('invalid-tax-rate')
        return cleaned

    def validate_amount(self, value):
        if value < 0:
            raise serializers.ValidationError('amount-negative')
        return value

    def validate_name(self, value):
        cleaned = (value or '').strip()
        if not cleaned:
            raise serializers.ValidationError('This field is required.')
        return cleaned

    def create(self, validated_data):
        validated_data['updated_by'] = self.context['request'].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data['updated_by'] = self.context['request'].user
        return super().update(instance, validated_data)
