from django.db.models import Prefetch
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi, queries
from ..api import checked
from ..models import Order, Product, Round
from .history import BillFilters, filter_bills
from ..serializers import OrderSerializer
from . import services
from .queries import events_after
from .serializers import StaffBill, EventQuery, EventSerializer, Payment as PaymentDetails, StatusChange


@extend_schema(tags=[openapi.CASHIER_API])
@extend_schema_view(
    list=extend_schema(
        summary="List bills", parameters=[BillFilters, OpenApiParameter("status", str, enum=Order.Status.values),
            OpenApiParameter("search", str), OpenApiParameter("stage", str, enum=[*Round.Status.values, "rejected"]), OpenApiParameter("payable", bool),
            OpenApiParameter("payment", str, enum=["paid", "partial", "unpaid"])],
    ),
    retrieve=extend_schema(summary="View a bill and its rounds"),
)
class Orders(viewsets.ReadOnlyModelViewSet):
    queryset = Order.objects.none()
    serializer_class = StaffBill
    lookup_value_regex = r"[0-9]{1,18}"

    def get_queryset(self):
        orders = filter_bills(queries.staff_orders(self.request.user.restaurant_id), self.request)
        status = self.request.query_params.get("status")
        if status is not None:
            if status not in Order.Status.values:
                raise ValidationError({"status": "Expected open, paid or cancelled."})
            orders = orders.filter(status=status)
        params = self.request.query_params
        stage = params.get("stage")
        if stage == "rejected":
            orders = orders.filter(rounds__rejected=True)
        elif stage:
            if stage not in Round.Status.values:
                raise ValidationError({"stage": "Choose a valid round status."})
            orders = orders.filter(rounds__status=stage)
        payment = params.get("payment")
        if payment == "partial":
            orders = orders.filter(status="open", collected__gt=0)
        elif payment == "unpaid":
            orders = orders.filter(status="open", collected=0)
        elif payment == "paid":
            orders = orders.filter(status="paid")
        elif payment:
            raise ValidationError({"payment": "Choose paid, partial or unpaid."})
        if params.get("search"):
            from django.db.models import Q
            value = params["search"].strip().lstrip("#")
            if value.isascii() and value.isdigit() and len(value) <= 18:
                orders = orders.filter(Q(pk=value) | Q(seat__table__number=value) | Q(seat__number=value))
            else:
                orders = orders.filter(rounds__items__name__icontains=value[:120])
        if params.get("payable") in ("true", "1"):
            orders = orders.filter(status="open").exclude(
                rounds__status__in=["submitted", "accepted", "preparing", "ready"])
        photos = Product.objects.filter(restaurant_id=self.request.user.restaurant_id).only("image_id", "image_url")
        return orders.distinct().prefetch_related(
            "payments__collection__actor", "payments__tender", "events",
            Prefetch("rounds__items__product", queryset=photos, to_attr="menu_product"),
        )


@extend_schema(tags=[openapi.CASHIER_API])
class RoundUpdate(APIView):
    @extend_schema(
        summary="Update the service status of an order round",
        request=StatusChange, responses=OrderSerializer,
    )
    def patch(self, request, pk, batch_id):
        data = checked(StatusChange, request.data)
        services.change_round(request.user, pk, batch_id, **data)
        order = queries.staff_orders(request.user.restaurant_id).get(pk=pk)
        return Response(OrderSerializer(order).data)


@extend_schema(tags=[openapi.CASHIER_API])
class Payment(APIView):
    @extend_schema(
        summary="Record a payment already received and close the bill",
        request=PaymentDetails, responses={200: OrderSerializer},
    )
    def post(self, request, pk):
        data = checked(PaymentDetails, request.data)
        order = services.settle(request.user, pk, **data)
        return Response(OrderSerializer(order).data)


@extend_schema(tags=[openapi.CASHIER_API])
class Events(APIView):
    @extend_schema(
        summary="Read cashier notifications", parameters=[EventQuery], responses=openapi.event_page,
    )
    def get(self, request):
        after = checked(EventQuery, request.query_params)["after"]
        page = events_after(request.user.restaurant_id, after)
        return Response({
            "results": EventSerializer(page.results, many=True).data,
            "next_after": page.next_after,
            "has_more": page.has_more,
        }, headers={"Cache-Control": "no-store"})
