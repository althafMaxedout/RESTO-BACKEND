from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import queries
from ..access import IsWaiter
from ..cashier.services import change_round
from ..models import Order, Round
from ..serializers import OrderSerializer
from ..services import Conflict, lock_restaurant, record_event


@extend_schema(tags=["Waiter API"], summary="List this restaurant's open orders")
class OpenOrders(generics.ListAPIView):
    permission_classes = [IsWaiter]
    serializer_class = OrderSerializer

    def get_queryset(self):
        return queries.staff_orders(self.request.user.restaurant_id).filter(status=Order.Status.OPEN)


@extend_schema(tags=["Waiter API"])
class ServeRound(APIView):
    permission_classes = [IsWaiter]

    @extend_schema(request=None, responses=OrderSerializer, summary="Mark a ready round served")
    def post(self, request, pk, batch_id):
        change_round(request.user, pk, batch_id, Round.Status.SERVED)
        order = get_object_or_404(queries.staff_orders(request.user.restaurant_id), pk=pk)
        return Response(OrderSerializer(order).data)


@extend_schema(tags=["Waiter API"])
class Handoff(APIView):
    permission_classes = [IsWaiter]

    @extend_schema(request=None, responses=OrderSerializer, summary="Send an open bill to the cashier")
    @transaction.atomic
    def post(self, request, pk):
        lock_restaurant(request.user.restaurant_id)
        order = get_object_or_404(queries.staff_orders(request.user.restaurant_id), pk=pk)
        if order.status != Order.Status.OPEN:
            raise Conflict("This bill has already closed.")
        if order.rounds.exclude(status__in=[Round.Status.SERVED, Round.Status.CANCELLED]).exists():
            raise Conflict("Serve all active rounds before sending the bill to the cashier.")
        if order.bill_requested_at is None:
            order.bill_requested_at = timezone.now()
            order.save(update_fields=["bill_requested_at"])
            record_event(order, "bill_requested", actor=request.user)
        return Response(OrderSerializer(order).data)
