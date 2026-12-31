import hashlib
import json
from decimal import Decimal

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from ..api import checked
from ..models import Allocation, Collection, LineItem
from ..queries import staff_orders
from ..serializers import OrderSerializer
from ..services import Conflict, lock_restaurant, record_event
from .serializers import Payment


class ItemShare(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    quantity = serializers.IntegerField(min_value=1, max_value=99)


class Share(serializers.Serializer):
    order_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    outstanding = serializers.DecimalField(max_digits=16, decimal_places=2, min_value=Decimal("0.01"))
    amount = serializers.DecimalField(max_digits=16, decimal_places=2, min_value=Decimal("0.01"))
    items = ItemShare(many=True, required=False, max_length=100)


class Receipt(serializers.Serializer):
    request_id = serializers.UUIDField()
    bills = Share(many=True, min_length=1, max_length=100)
    payments = Payment(many=True, min_length=1, max_length=20)


def apply_share(shop, order, share, tenders, collection, user):
    rounds = list(order.rounds.all())
    if order.status != "open" or any(r.status not in ("served", "cancelled") for r in rounds):
        raise Conflict("Only open bills with all rounds served or cancelled are payable.")
    due = order.total - order.collected
    amount = share["amount"]
    if share["outstanding"] != due or amount > due:
        raise Conflict("The balance has changed. Refresh the bill before collecting.")
    if amount < due and not shop.partial_payments:
        raise Conflict("Partial payments are disabled.")
    items = share.get("items", [])
    lines = {i.id: i for r in rounds if r.status == "served" for i in r.items.all()}
    if items:
        if not shop.split_payments:
            raise Conflict("Split payments are disabled.")
        if sum(i.unit_price * i.settled_quantity for i in lines.values()) != order.collected:
            raise Conflict("An amount was already paid without item allocation. Split the remaining amount by value.")
        subtotal = Decimal("0")
        for selected in items:
            line = lines.get(selected["id"])
            if not line or line.quantity - line.settled_quantity < selected["quantity"]:
                raise Conflict("Check the unpaid item quantities.")
            line.settled_quantity += selected["quantity"]
            subtotal += line.unit_price * selected["quantity"]
        if subtotal != amount:
            raise Conflict("Selected items do not match the amount.")
        LineItem.objects.bulk_update(list(lines.values()), ["settled_quantity"])
    methods = set(order.payments.values_list("method", flat=True)) if order.collected else set()
    remaining = amount
    while remaining:
        tender = tenders[0]
        methods.add(tender["method"])
        part = min(tender["amount"], remaining)
        Allocation.objects.create(order=order, collection=collection, method=tender["method"],
                                  amount=part, items=items)
        items = []
        tender["amount"] -= part
        remaining -= part
        if not tender["amount"]:
            tenders.pop(0)
    order.collected += amount
    if amount == due:
        order.status = "paid"
        order.paid_amount = order.collected
        order.payment_method = next(iter(methods)) if len(methods) == 1 else "mixed"
        order.closed_by = user
        order.closed_at = collection.created_at
    order.save(update_fields=["collected", "status", "paid_amount", "payment_method", "closed_by", "closed_at"])
    record_event(order, "paid" if order.status == "paid" else "partial_payment", actor=user)


def post_payment(shop, user, orders, bills, payments, request_id, signature):
    if any(not getattr(shop, t["method"]) for t in payments):
        raise Conflict("A selected payment method is disabled.")
    if not shop.split_payments and (len(payments) > 1 or len(bills) > 1):
        raise Conflict("Split or combined payments are disabled.")
    if sum(t["amount"] for t in payments) != sum(b["amount"] for b in bills):
        raise Conflict("Payment amounts must match the selected bills.")
    receipt = Collection.objects.create(restaurant=shop, actor=user, signature=signature, request_id=request_id)
    tenders = [dict(p) for p in payments]
    for bill in bills:
        apply_share(shop, orders[bill["order_id"]], bill, tenders, receipt, user)


@transaction.atomic
def collect(user, request_id, bills, payments):
    shop = lock_restaurant(user.restaurant_id)
    fingerprint = json.dumps([bills, payments], sort_keys=True, default=str).encode()
    signature = hashlib.sha256(fingerprint).hexdigest()
    previous = Collection.objects.filter(restaurant=shop, request_id=request_id).first()
    if previous and previous.signature != signature:
        raise Conflict("This payment ID has already been used.")
    ids = [b["order_id"] for b in bills]
    orders = {o.pk: o for o in staff_orders(shop.pk).filter(pk__in=ids)}
    if len(orders) != len(ids):
        raise Conflict("Choose distinct bills from this restaurant.")
    if not previous:
        post_payment(shop, user, orders, bills, payments, request_id, signature)
    return list(orders.values())


class Collect(APIView):
    @extend_schema(request=Receipt, responses=OrderSerializer(many=True))
    def post(self, request):
        orders = collect(request.user, **checked(Receipt, request.data))
        return Response(OrderSerializer(orders, many=True).data)
