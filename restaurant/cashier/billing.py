import hashlib
import json
import re
from decimal import Decimal

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied

from .. import openapi
from ..access import may
from rest_framework.views import APIView

from ..api import checked
from ..models import Allocation, Collection, LineItem, StoppedCollection, Tender
from ..queries import staff_orders
from ..serializers import OrderSerializer
from ..services import Conflict, lock_restaurant, record_event
from .serializers import Payment


class ItemShare(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    quantity = serializers.IntegerField(min_value=1, max_value=99)


class RecordedTender(Payment):
    cash_received = serializers.DecimalField(max_digits=16, decimal_places=2, required=False)
    reference = serializers.CharField(max_length=64, required=False)
    terminal = serializers.CharField(max_length=32, required=False)
    card_type = serializers.ChoiceField(choices=["credit", "debit"], required=False)

    def validate(self, attrs):
        method = attrs["method"]
        if method != "cash" and "cash_received" in attrs:
            raise serializers.ValidationError("Only cash can have change.")
        if method == "cash" and "reference" in attrs:
            raise serializers.ValidationError("Cash cannot have a payment reference.")
        if method != "card" and ("terminal" in attrs or "card_type" in attrs):
            raise serializers.ValidationError("Terminal details are for card payments only.")
        for field in ("reference", "terminal"):
            if field in attrs:
                value = attrs[field].upper()
                if not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{3,63}", value) or len(re.sub(r"\D", "", value)) > 12:
                    raise serializers.ValidationError("Use only a transaction or terminal ID, never card details.")
                attrs[field] = value
        return attrs


class Share(serializers.Serializer):
    last_round = serializers.IntegerField(min_value=1, required=False)
    order_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    outstanding = serializers.DecimalField(max_digits=16, decimal_places=2, min_value=Decimal("0.01"))
    amount = serializers.DecimalField(max_digits=16, decimal_places=2, min_value=Decimal("0.01"))
    items = ItemShare(many=True, required=False, max_length=100)


class Receipt(serializers.Serializer):
    request_id = serializers.UUIDField()
    bills = Share(many=True, min_length=1, max_length=100)
    payments = RecordedTender(many=True, min_length=1, max_length=20)


def apply_share(shop, order, share, tenders, collection, user):
    rounds = list(order.rounds.all())
    if order.status != "open" or any(r.status not in ("served", "cancelled") for r in rounds):
        raise Conflict("Only open bills with all rounds served or cancelled are payable.")
    if "last_round" in share and (not rounds or rounds[-1].pk != share["last_round"]):
        raise Conflict("New round added. Review the updated bill and confirm again.")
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
        Allocation.objects.create(order=order, collection=collection, tender=tender["record"], method=tender["method"],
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
    if not may(user, "can_collect"):
        raise PermissionDenied("Payment collection requires manager permission.")
    if any(not getattr(shop, t["method"]) for t in payments):
        raise Conflict("A selected payment method is disabled.")
    if not shop.split_payments and (len(payments) > 1 or len(bills) > 1):
        raise Conflict("Split or combined payments are disabled.")
    if sum(t["amount"] for t in payments) != sum(b["amount"] for b in bills):
        raise Conflict("Payment amounts must match the selected bills.")
    receipt = Collection.objects.create(restaurant=shop, actor=user, signature=signature, request_id=request_id,
                                        receipt_details=receipt_details(shop, user))
    tenders = []
    for payment in payments:
        data = dict(payment)
        if data["method"] == "cash":
            if data.setdefault("cash_received", data["amount"]) < data["amount"]:
                raise Conflict("Cash received must cover the cash payment.")
        if data.get("reference") and Tender.objects.filter(
                restaurant=shop, method=data["method"], reference=data["reference"]).exists():
            raise Conflict("That external reference was already recorded. Check Payments.")
        record = Tender.objects.create(restaurant=shop, collection=receipt, **data)
        tenders.append(dict(data, record=record))
    for bill in bills:
        apply_share(shop, orders[bill["order_id"]], bill, tenders, receipt, user)


def receipt_details(shop, user):
    return {"name": shop.name, "address": shop.address, "phone": shop.contact_phone,
            "registration": shop.receipt_registration, "footer": shop.receipt_footer,
            "logo": str(shop.menu_logo_id) if shop.menu_logo_id else None,
            "cashier": user.get_full_name() or user.username, "currency": shop.currency, "zone": shop.time_zone}


@transaction.atomic
def collect(user, request_id, bills, payments):
    shop = lock_restaurant(user.restaurant_id)
    fingerprint = json.dumps([bills, payments], sort_keys=True, default=str).encode()
    signature = hashlib.sha256(fingerprint).hexdigest()
    previous = Collection.objects.filter(restaurant=shop, request_id=request_id).first()
    if StoppedCollection.objects.filter(restaurant=shop, request_id=request_id).exists():
        raise Conflict("This request was stopped during reconciliation.")
    if previous and (previous.signature != signature or previous.actor_id != user.pk):
        raise Conflict("This payment ID has already been used.")
    ids = [b["order_id"] for b in bills]
    orders = {o.pk: o for o in staff_orders(shop.pk).filter(pk__in=ids)}
    if len(orders) != len(ids):
        raise Conflict("Choose distinct bills from this restaurant.")
    if not previous:
        post_payment(shop, user, orders, bills, payments, request_id, signature)
    return list(orders.values())


@extend_schema(tags=[openapi.CASHIER_API])
class Collect(APIView):
    @extend_schema(request=Receipt, responses=OrderSerializer(many=True))
    def post(self, request):
        orders = collect(request.user, **checked(Receipt, request.data))
        return Response(OrderSerializer(orders, many=True).data)
