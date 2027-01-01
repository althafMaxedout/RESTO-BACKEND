"""Audit refunds that staff have already returned through the original tender."""
import re

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import may
from ..api import checked
from ..models import BillRefund
from ..queries import staff_orders
from ..services import Conflict, lock_restaurant, record_event
from .queries import refund_quote
from .serializers import StaffBill


class RefundRequest(serializers.Serializer):
    reason = serializers.CharField(max_length=300)
    reference = serializers.RegexField(r"^[A-Za-z0-9][A-Za-z0-9_.-]{3,63}$", required=False, allow_blank=True)
    confirmed = serializers.BooleanField()

    def validate_reference(self, value):
        if len(re.sub(r"\D", "", value)) > 12:
            raise serializers.ValidationError("Enter a refund reference, not card or account details.")
        return value.upper()

    def validate_confirmed(self, value):
        if not value:
            raise serializers.ValidationError("Confirm that the full amount was returned.")
        return value


@transaction.atomic
def record_refund(user, order_id, reason, reference=""):
    if not may(user, "can_refund"):
        raise PermissionDenied("Refund recording requires manager permission.")
    shop = lock_restaurant(user.restaurant_id)
    order = get_object_or_404(staff_orders(shop.pk).select_related("seat__table__restaurant", "refund")
                              .prefetch_related("payments__collection__actor", "payments__tender", "events"), pk=order_id)
    existing = getattr(order, "refund", None)
    if existing:
        if (existing.actor_id, existing.reason, existing.reference) != (user.pk, reason, reference):
            raise Conflict("A refund was already recorded for this bill.")
        return order

    quote = refund_quote(order)
    if not quote:
        raise Conflict("A full refund requires a paid bill with an identifiable original payment.")
    order.refund = BillRefund.objects.create(
        order=order, actor=user, operator=user.get_full_name() or user.username,
        reason=reason, reference=reference, **quote,
    )
    record_event(order, "refunded", actor=user)
    return order


@extend_schema(tags=[openapi.CASHIER_API])
class RefundBill(APIView):
    @extend_schema(summary="Record a full refund already returned to the guest", request=RefundRequest,
                   responses={200: StaffBill})
    def post(self, request, pk):
        data = checked(RefundRequest, request.data)
        data.pop("confirmed")
        return Response(StaffBill(record_refund(request.user, pk, **data)).data)
