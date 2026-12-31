"""Append a cashier-entered round to an existing customer's bill."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import IsStaff, may
from ..api import checked
from ..customer.pricing import matches, price_lines, selections
from ..customer.serializers import GuestProduct, Selection
from ..models import LineItem, Order, Round
from ..restaurant_admin.catalog import menu_queryset
from ..scheduling import accepting, in_stock, local_now, shown
from ..services import Conflict, lock_restaurant, record_event


class CanAddItems(IsStaff):
    def has_permission(self, request, view):
        return may(request.user, "can_add_items")


class BillSelection(Selection):
    expected_price = serializers.DecimalField(max_digits=9, decimal_places=2)


class AddItems(serializers.Serializer):
    request_id = serializers.UUIDField()
    last_round = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    items = BillSelection(many=True, min_length=1, max_length=100)


def find_order(shop, pk):
    return get_object_or_404(
        Order.objects.select_related("seat__table"), pk=pk, seat__table__restaurant=shop,
    )


def check_open(shop, order):
    if order.status != Order.Status.OPEN:
        raise Conflict("This bill is already closed.")
    if not order.seat.table.active or order.seat.table.state != "available":
        raise Conflict("This table is unavailable.")
    if not accepting(shop, additional=True):
        raise Conflict("Additional orders are currently paused.")


@extend_schema(tags=[openapi.CASHIER_API])
class BillItems(APIView):
    permission_classes = [CanAddItems]

    @extend_schema(summary="List available menu items for an open bill", responses=GuestProduct(many=True))
    def get(self, request, pk):
        shop = request.user.restaurant
        check_open(shop, find_order(shop, pk))
        now = local_now(shop)
        items = [p for p in menu_queryset(shop) if shown(p, now) and in_stock(p)]
        return Response(GuestProduct(items, many=True).data, headers={"Cache-Control": "no-store"})

    @extend_schema(summary="Add a priced round to an open bill (can_add_items)", request=AddItems,
                   responses={204: None})
    @transaction.atomic
    def post(self, request, pk):
        data = checked(AddItems, request.data)
        quantities = selections(data["items"])
        shop = lock_restaurant(request.user.restaurant_id)
        order = find_order(shop, pk)
        previous = order.rounds.filter(request_id=data["request_id"]).first()
        if previous:
            if not (order.events.filter(batch=previous, actor=request.user, action="items_added").exists()
                    and matches(previous, quantities)):
                raise Conflict("This request ID was already used.")
            return Response(status=204)
        check_open(shop, order)
        if order.rounds.order_by("-id").values_list("pk", flat=True).first() != data["last_round"]:
            raise Conflict("The bill changed. Close this panel and review the latest round.")
        lines = price_lines(shop, quantities)
        if any(line.unit_price != row["expected_price"] for line, row in zip(lines, data["items"], strict=True)):
            raise Conflict("A price changed. Reopen the menu to check the new prices.")
        batch = Round.objects.create(order=order, request_id=data["request_id"], status=Round.Status.ACCEPTED)
        for line in lines:
            line.batch = batch
        LineItem.objects.bulk_create(lines)
        record_event(order, "items_added", batch=batch, actor=request.user)
        return Response(status=204)
