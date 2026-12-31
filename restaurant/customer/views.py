from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from .. import openapi, queries
from ..api import PublicView, checked
from ..models import DiningTable, Feedback, Order
from ..restaurant_admin.catalog import menu_queryset
from ..scheduling import accepting, local_now, shown
from ..serializers import FeedbackSerializer, MenuAppearanceSerializer, OrderSerializer
from . import services
from .serializers import Coordinates, GuestProduct, Submission


@extend_schema(tags=[openapi.CUSTOMER_API])
class Menu(PublicView):
    @extend_schema(summary="Identify a table or seat and load its restaurant’s menu appearance", responses=openapi.seat_label)
    def get(self, request, code):
        table = DiningTable.objects.filter(qr_code=code, table_qr=True, active=True).select_related("restaurant").first()
        if table:
            return Response({"restaurant": table.restaurant.name, "table": table.number,
                             "appearance": MenuAppearanceSerializer(table.restaurant).data,
                             "seats": list(table.seats.values("number", "code"))})
        seat = services.seat_for(code)
        restaurant = seat.table.restaurant
        return Response({
            "restaurant": restaurant.name, "table": seat.table.number, "seat_number": seat.number,
            "currency": restaurant.currency, "appearance": MenuAppearanceSerializer(restaurant).data,
            "accepting_orders": accepting(restaurant), "allow_additional": accepting(restaurant, True),
            "instructions": restaurant.instructions, "max_quantity": restaurant.max_quantity, "requires_location": restaurant.requires_location,
        })

    @extend_schema(
        summary="Load available products for this seat",
        description="Send latitude and longitude when this seat requires a location check.",
        request=Coordinates, responses={200: GuestProduct(many=True)},
    )
    def post(self, request, code):
        return menu_products(request, code, checked(Coordinates, request.data))


@extend_schema(tags=[openapi.CUSTOMER_API])
class MenuProducts(PublicView):
    @extend_schema(
        summary="Read menu products for a seat without a location requirement",
        description="Uses the same opening hours and location checks as the location-aware menu.",
        parameters=[openapi.optional_visit_id], responses={200: GuestProduct(many=True)},
    )
    def get(self, request, code):
        return menu_products(request, code, {})


def menu_products(request, code, coordinates):
    seat = services.seat_for(code)
    restaurant = seat.table.restaurant
    visit = request.headers.get("X-Visit-ID")
    additional = bool(visit) and Order.objects.filter(
        visit_hash=services.visit_hash(seat, visit), status="open", seat__table__restaurant=restaurant).exists()
    services.verify_ordering(restaurant, coordinates, additional)
    now = local_now(restaurant)
    products = [p for p in menu_queryset(restaurant) if shown(p, now)]
    return Response(GuestProduct(products, many=True).data, headers={"Cache-Control": "no-store"})


@extend_schema(tags=[openapi.CUSTOMER_API])
class GuestFeedback(PublicView):
    @extend_schema(
        summary="Submit or update guest feedback", parameters=[openapi.visit_id],
        request=FeedbackSerializer,
        responses={200: FeedbackSerializer, 201: FeedbackSerializer},
    )
    def post(self, request, code):
        seat = services.seat_for(code)
        visit = services.visit_hash(seat, request.headers.get("X-Visit-ID"))
        data = checked(FeedbackSerializer, request.data)
        feedback, created = Feedback.objects.update_or_create(
            seat=seat, visit_hash=visit, defaults=data,
        )
        return Response(FeedbackSerializer(feedback).data, status=201 if created else 200,
                        headers={"Cache-Control": "no-store"})


@extend_schema(tags=[openapi.CUSTOMER_API])
class GuestOrder(PublicView):
    @extend_schema(
        summary="Get this visit's bill", parameters=[openapi.visit_id], responses=OrderSerializer,
    )
    def get(self, request, code):
        seat = services.seat_for(code)
        visit = services.visit_hash(seat, request.headers.get("X-Visit-ID"))
        order = get_object_or_404(queries.detailed_orders(), seat__table__restaurant=seat.table.restaurant, visit_hash=visit)
        return Response(OrderSerializer(order).data, headers={"Cache-Control": "no-store"})

    @extend_schema(
        summary="Place an order or add a round", parameters=[openapi.visit_id],
        description=(
            "Use a new request_id for each round. Reuse it only when retrying that round. "
            "Send latitude and longitude when this seat requires a location check."
        ),
        request=Submission, responses={200: OrderSerializer, 201: OrderSerializer},
    )
    def post(self, request, code):
        data = checked(Submission, request.data)
        pk, added = services.submit(code, request.headers.get("X-Visit-ID"), data)
        order = queries.detailed_orders().get(pk=pk)
        return Response(OrderSerializer(order).data, status=201 if added else 200)
