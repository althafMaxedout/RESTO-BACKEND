from urllib.parse import urlsplit
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
import qrcode
from rest_framework import serializers
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import CanTransfer, IsOwner
from .removal import require_closed_table
from ..api import checked
from ..models import DiningTable, Order, Seat
from ..renderers import QRRenderer
from ..services import Conflict, lock_restaurant, record_event


def qr_image(request, code):
    base = settings.MENU_BASE_URL
    if not base and not settings.PRODUCTION:
        host = urlsplit(request.build_absolute_uri("/")).hostname
        if host in {"localhost", "127.0.0.1", "::1"}:
            base = settings.LOCAL_MENU_BASE_URL
    link = f"{base}/?code={code}" if base else request.build_absolute_uri(reverse("menu", args=[code]))
    response = HttpResponse(content_type="image/png", headers={"Cache-Control": "no-store"})
    qrcode.make(link).save(response, format="PNG")
    return response


@extend_schema(tags=[openapi.ADMIN_API])
class TableQR(APIView):
    permission_classes = [IsOwner]
    renderer_classes = [JSONRenderer, QRRenderer]

    @extend_schema(summary="Download the shared table QR code", responses={(200, "image/png"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        table = get_object_or_404(DiningTable, restaurant=request.user.restaurant, pk=pk)
        return qr_image(request, table.qr_code)

    @extend_schema(summary="Replace the table QR and invalidate its previous links", request=None, responses={204: None})
    @transaction.atomic
    def post(self, request, pk):
        shop = lock_restaurant(request.user.restaurant_id)
        table = get_object_or_404(DiningTable, restaurant=shop, pk=pk)
        require_closed_table(table)
        seats = list(table.seats.all())
        for seat in seats:
            seat.code = uuid4()
        Seat.objects.bulk_update(seats, ["code"])
        table.qr_code = uuid4()
        table.save(update_fields=["qr_code"])
        return Response(status=204)


class Destination(serializers.Serializer):
    seat_id = serializers.IntegerField(min_value=1, max_value=2**63-1)


@extend_schema(tags=[openapi.ADMIN_API, openapi.CASHIER_API])
class Transfer(APIView):
    permission_classes = [CanTransfer]

    @extend_schema(request=Destination, responses={204: None})
    @transaction.atomic
    def post(self, request, pk):
        shop = lock_restaurant(request.user.restaurant_id)
        order = get_object_or_404(Order, pk=pk, seat__table__restaurant=shop, status="open")
        seat = get_object_or_404(Seat.objects.select_related("table"), pk=checked(Destination, request.data)["seat_id"],
                                 table__restaurant=shop, table__active=True, table__state="available")
        if seat.orders.filter(status="open").exists():
            raise Conflict("Choose an empty seat.")
        order.seat = seat
        order.save(update_fields=["seat"])
        record_event(order, "transferred", actor=request.user)
        return Response(status=204)
