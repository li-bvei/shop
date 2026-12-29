from decimal import Decimal

from rest_framework import serializers

from .models import PaymentMethodDef


class PaymentMethodDefSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentMethodDef
        fields = [
            'id', 'branch', 'code', 'custom_name', 'i18n_key', 'sort_order',
            'protected', 'active', 'auto_source', 'fee_rate',
        ]
        read_only_fields = ['protected', 'active', 'auto_source']

    def validate_fee_rate(self, value):
        if value < Decimal('0') or value > Decimal('100'):
            raise serializers.ValidationError('fee-rate-out-of-range')
        return value

    def validate(self, attrs):
        if self.instance and self.instance.protected:
            # Cash stays undeletable, unrenamable, and 0% fee — only sort_order can change.
            blocked_fields = set(attrs.keys()) - {'sort_order'}
            if blocked_fields:
                raise serializers.ValidationError('this payment method cannot be modified.')
        return attrs
