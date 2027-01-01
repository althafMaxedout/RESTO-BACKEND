from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..serializers import ItemSerializer, OrderSerializer, RoundSerializer
from ..models import Order, OrderEvent, Round
from .queries import refund_quote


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


class StaffBillItem(ItemSerializer):
    image_url = serializers.SerializerMethodField()
    line_total = serializers.SerializerMethodField()

    class Meta(ItemSerializer.Meta):
        fields = [*ItemSerializer.Meta.fields, "image_url", "line_total"]

    def get_image_url(self, item) -> str:
        # Only the register loads current menu photos. Printed receipts use the bill snapshot.
        product = getattr(item, "menu_product", None)
        if not product:
            return ""
        return f"/api/images/{product.image_id}/" if product.image_id else product.image_url

    def get_line_total(self, item) -> str:
        return format(Decimal(item.unit_price) * item.quantity, ".2f")


class StaffBillRound(RoundSerializer):
    items = StaffBillItem(many=True)


class RefundMethod(serializers.Serializer):
    method = serializers.ChoiceField(choices=Order.Method.choices)
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)


class RefundQuote(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)
    currency = serializers.CharField()
    methods = RefundMethod(many=True)


class RefundDetails(RefundQuote):
    id = serializers.IntegerField()
    operator = serializers.CharField()
    reason = serializers.CharField()
    reference = serializers.CharField()
    at = serializers.DateTimeField(source="created_at")


class StaffBill(OrderSerializer):
    rounds = StaffBillRound(many=True)
    payments = serializers.SerializerMethodField()
    events = HistoryEvent(many=True)
    service_table = serializers.SerializerMethodField()
    refund = RefundDetails(read_only=True, allow_null=True)
    refund_quote = serializers.SerializerMethodField()

    @extend_schema_field(RefundQuote(allow_null=True))
    def get_refund_quote(self, order):
        quote = refund_quote(order) if getattr(order, "refund", None) is None else None
        return RefundQuote(quote).data if quote else None

    def get_service_table(self, order) -> int:
        table = order.seat.table
        return (table.joined_to or table).number

    waiter = serializers.CharField(source="seat.table.waiter")

    class Meta(OrderSerializer.Meta):
        fields = [*OrderSerializer.Meta.fields, "payments", "events", "waiter", "service_table", "refund", "refund_quote"]

    def get_payments(self, order) -> list[dict]:
        return [allocation_details(p) for p in order.payments.all()]


def allocation_details(p) -> dict:
    t = p.tender
    details = p.collection.receipt_details
    return dict(id=p.pk, collection=p.collection_id, order=p.order_id, method=p.method,
                amount=str(p.amount), at=p.collection.created_at, cashier=p.collection.actor_id,
                operator=details.get("cashier") or (p.collection.actor.username if p.collection.actor_id else None),
                items=p.items, reference=t.reference if t else "", terminal=t.terminal if t else "",
                card_type=t.card_type if t else "", tender_id=p.tender_id,
                received=str(t.cash_received) if t and t.cash_received is not None else None,
                change=str(t.cash_received - t.amount) if t and t.cash_received is not None else None,
                tender_amount=str(t.amount) if t else None, status="recorded", verification="manual")


class EventQuery(serializers.Serializer):
    after = serializers.IntegerField(min_value=0, max_value=2**63 - 1, default=0)
