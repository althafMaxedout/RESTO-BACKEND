"""Read models for the cashier and explicit reconciliation of uncertain writes."""
import base64
from datetime import datetime, time, timedelta
from io import BytesIO
from urllib.parse import urlencode, quote
from zoneinfo import ZoneInfo

import qrcode
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import may
from ..api import checked
from ..models import Allocation, Collection, Order, OrderEvent, StoppedCollection
from ..queries import staff_orders
from ..serializers import RestaurantSerializer
from ..services import Conflict, lock_restaurant, record_event
from .billing import receipt_details
from .serializers import StaffBill, allocation_details


class BillFilters(serializers.Serializer):
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)
    table = serializers.IntegerField(min_value=1, max_value=999, required=False)
    seat = serializers.IntegerField(min_value=1, max_value=100, required=False)
    bill = serializers.IntegerField(min_value=1, max_value=2**63-1, required=False)
    method = serializers.ChoiceField(choices=Order.Method.values, required=False)

    def validate(self, attrs):
        if "start" in attrs and "end" in attrs and attrs["start"] > attrs["end"]:
            raise serializers.ValidationError("Check the date range.")
        if any(d.year in (1, 9999) for d in (attrs.get("start"), attrs.get("end")) if d):
            raise serializers.ValidationError("Choose a valid date.")
        return attrs


def apply_filters(qs, request, ledger=False, history_date=None):
    params = checked(BillFilters, request.query_params)
    prefix = "order__" if ledger else ""
    where = {}
    for name, key in (("seat", "seat__number"), ("table", "seat__table__number"), ("bill", "id")):
        if name in params:
            where[prefix + key] = params[name]
    if "method" in params:
        where["method" if ledger else "payments__method"] = params["method"]
    date_field = "closed_at"
    if history_date:
        date_field = history_date
    elif ledger:
        date_field = "collection__created_at"
    elif request.query_params.get("payment") == "partial":
        # A part-paid bill is still open, so use the date its payment was collected.
        date_field = "payments__collection__created_at"
    for field in ("start", "end"):
        if field in params:
            zone = ZoneInfo(request.user.restaurant.time_zone)
            day = datetime.combine(params[field], time.min, zone)
            where[date_field + ("__gte" if field == "start" else "__lt")] = day if field == "start" else day + timedelta(days=1)
    if history_date and "method" in params:
        from django.db.models import Q
        method = where.pop("payments__method")
        qs = qs.filter(Q(payments__method=method) | Q(payments__isnull=True, payment_method=method))
    return qs.filter(**where)


def filter_bills(orders, request, history_date=None):
    return apply_filters(orders, request, history_date=history_date)


def ledger_for(user):
    return Allocation.objects.filter(collection__restaurant_id=user.restaurant_id,
                                     order__seat__table__restaurant_id=user.restaurant_id)


class TransactionRow(serializers.Serializer):
    id = serializers.IntegerField()
    order = serializers.IntegerField()
    collection = serializers.IntegerField()
    operator = serializers.CharField(allow_null=True)
    method = serializers.CharField()
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)
    at = serializers.DateTimeField()
    reference = serializers.CharField()
    terminal = serializers.CharField()
    card_type = serializers.CharField()
    received = serializers.CharField(allow_null=True)
    change = serializers.CharField(allow_null=True)
    status = serializers.CharField()
    verification = serializers.CharField()

    def to_representation(self, instance):
        return allocation_details(instance)


@extend_schema(tags=[openapi.CASHIER_API])
class Payments(generics.ListAPIView):
    serializer_class = TransactionRow
    queryset = Allocation.objects.none()

    @extend_schema(parameters=[BillFilters], summary="List payment allocations with tender references")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        rows = ledger_for(self.request.user)
        if not may(self.request.user, "can_view_totals"):
            rows = rows.filter(collection__actor=self.request.user)
        return apply_filters(rows, self.request, True).select_related("collection__actor", "tender").order_by("-pk")


@extend_schema(tags=[openapi.CASHIER_API])
class Register(APIView):
    @extend_schema(responses=OpenApiTypes.OBJECT, summary="Get register permissions, event cursor and my daily receipts")
    def get(self, request):
        user, shop = request.user, request.user.restaurant
        zone = ZoneInfo(shop.time_zone)
        day = timezone.localdate(timezone=zone)
        start = datetime.combine(day, time.min, zone)
        permissions = {
            key: may(user, "can_" + key)
            for key in ("collect", "cancel", "refund", "transfer", "reprint", "view_totals", "view_tables", "add_products", "add_items")
        }
        permissions["transfer"] = permissions["transfer"] and permissions["view_tables"]
        totals = None
        if permissions["view_totals"]:
            rows = ledger_for(user).filter(collection__actor=user, collection__created_at__gte=start,
                                           collection__created_at__lt=start + timedelta(days=1))
            amounts = {r["method"]: r["total"] for r in rows.values("method").annotate(total=Sum("amount"))}
            totals = {m: format(amounts.get(m, 0), ".2f") for m in Order.Method.values}
        cursor = OrderEvent.objects.filter(restaurant=shop).order_by("-pk").values_list("pk", flat=True).first()
        return Response({"restaurant": RestaurantSerializer(shop).data, "permissions": permissions,
                         "date": day, "totals": totals, "after": cursor or 0})


@extend_schema(tags=[openapi.CASHIER_API])
class Reconcile(APIView):
    def outcome(self, request, request_id, stop):
        user = request.user
        shop = lock_restaurant(user.restaurant_id) if stop else user.restaurant
        receipt = Collection.objects.filter(restaurant=shop, request_id=request_id).first()
        if receipt:
            if receipt.actor_id != user.pk and user.role != "admin":
                raise PermissionDenied("Only the recording cashier or manager may reconcile this request.")
            rows = ledger_for(user).filter(collection=receipt).select_related("tender", "collection__actor")
            return Response({"state": "recorded", "id": receipt.pk, "payments": TransactionRow(rows, many=True).data})
        stopped = StoppedCollection.objects.filter(restaurant=shop, request_id=request_id)
        if stop:
            stopped.get_or_create(restaurant=shop, request_id=request_id, defaults={"actor": user})
        return Response({"state": "stopped" if stopped.exists() else "unknown"})

    @extend_schema(responses=OpenApiTypes.OBJECT, summary="Look up a payment request without retrying")
    def get(self, request, request_id):
        return self.outcome(request, request_id, False)

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT, operation_id="collections_reconcile", summary="Return a committed payment or block a late request")
    @transaction.atomic
    def post(self, request, request_id):
        return self.outcome(request, request_id, True)


@extend_schema(tags=[openapi.CASHIER_API])
class PrintBill(APIView):
    @extend_schema(request=None, responses=OpenApiTypes.OBJECT, summary="Prepare and audit a preliminary bill or receipt")
    @transaction.atomic
    def post(self, request, pk):
        user = request.user
        shop = lock_restaurant(user.restaurant_id)
        order = get_object_or_404(staff_orders(shop.pk).select_related("refund", "seat__table__restaurant").prefetch_related(
            "payments__collection__actor", "payments__tender", "events"), pk=pk)
        if order.status == Order.Status.CANCELLED:
            raise Conflict("This bill was cancelled.")
        final = order.status == Order.Status.PAID
        reprint = final and any(e.action in ("receipt", "reprint") for e in order.events.all())
        if reprint and not may(user, "can_reprint"):
            raise PermissionDenied("Receipt reprinting requires manager permission.")
        last = max(order.payments.all(), key=lambda a: a.pk, default=None)
        details = last.collection.receipt_details if final and last else {}
        record_event(order, ("reprint" if reprint else "receipt") if final else "preliminary", actor=user)
        return Response({"bill": StaffBill(order).data, "reprint": reprint, "issued": timezone.now(),
                         "details": details or receipt_details(shop, order.closed_by or user)})


@extend_schema(tags=[openapi.CASHIER_API])
class UpiCode(APIView):
    @extend_schema(responses=OpenApiTypes.OBJECT, summary="Create a UPI payment instruction for the full outstanding bill")
    def get(self, request, pk):
        shop = request.user.restaurant
        if not may(request.user, "can_collect"):
            raise PermissionDenied()
        if not shop.upi or not shop.upi_address or shop.currency != "INR":
            raise Conflict("A restaurant UPI address and INR currency are required.")
        order = get_object_or_404(staff_orders(shop.pk), pk=pk, status="open")
        due = order.total - order.collected
        if due <= 0 or any(r.status not in ("served", "cancelled") for r in order.rounds.all()):
            raise Conflict("Review all rounds before collecting.")
        params = {"pa": shop.upi_address, "pn": shop.name, "am": format(due, ".2f"),
                  "cu": "INR", "tn": f"Bill {pk}"}
        png = BytesIO()
        qrcode.make("upi://pay?" + urlencode(params, quote_via=quote)).save(png, format="PNG")
        return Response({"amount": params["am"], "png": base64.b64encode(png.getvalue()).decode("ascii")})
