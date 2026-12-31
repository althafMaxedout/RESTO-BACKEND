from decimal import Decimal

from rest_framework import serializers

from ..serializers import OrderSerializer
from ..models import Order, OrderEvent, Round


class StatusChange(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    rejected = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=Round.Status.choices)

    def validate(self, attrs):
        # A stale client must never turn a per-item action into a whole-round update.
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError("Only status, reason and rejected are supported.")
        return attrs


class Payment(serializers.Serializer):
    method = serializers.ChoiceField(choices=Order.Method.choices)
    amount = serializers.DecimalField(max_digits=16, decimal_places=2, min_value=Decimal("0.01"))


class EventSerializer(serializers.ModelSerializer):
    table = serializers.IntegerField(source="order.seat.table.number")
    seat_number = serializers.IntegerField(source="order.seat.number")
    round_id = serializers.IntegerField(source="batch_id", allow_null=True)

    class Meta:
        model = OrderEvent
        fields = ["id", "action", "order_id", "round_id", "actor_id", "table", "seat_number", "created_at"]


class HistoryEvent(serializers.ModelSerializer):
    class Meta:
        model = OrderEvent
        fields = ["id", "actor_id", "action", "created_at", "batch_id"]


class StaffBill(OrderSerializer):
    payments = serializers.SerializerMethodField()
    events = HistoryEvent(many=True)
    service_table = serializers.SerializerMethodField()

    def get_service_table(self, order) -> int:
        table = order.seat.table
        return (table.joined_to or table).number

    waiter = serializers.CharField(source="seat.table.waiter")

    class Meta(OrderSerializer.Meta):
        fields = [*OrderSerializer.Meta.fields, "payments", "events", "waiter", "service_table"]

    def get_payments(self, order) -> list[dict]:
        return [dict(id=p.pk, method=p.method, amount=str(p.amount), at=p.collection.created_at,
                     cashier=p.collection.actor_id, items=p.items) for p in order.payments.all()]


class EventQuery(serializers.Serializer):
    after = serializers.IntegerField(min_value=0, max_value=2**63 - 1, default=0)
