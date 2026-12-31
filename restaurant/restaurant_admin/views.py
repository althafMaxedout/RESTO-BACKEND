from uuid import uuid4

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import generics
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi, queries, services
from ..access import IsOwner, IsStaff
from ..api import ManagedResource, checked
from ..models import DiningTable, Feedback, Order, Product, Seat, User
from ..renderers import QRRenderer
from ..serializers import FeedbackSerializer, ProductSerializer, RestaurantSerializer
from .seating import qr_image
from .catalog import CatalogProduct, CatalogResource, ProductFilters, catalog_page, menu_queryset
from .queries import daily_sales, overview
from .serializers import CashierSerializer, OverviewReport, ReportQuery, TableSerializer


@extend_schema(tags=[openapi.ADMIN_API])
class RestaurantSettings(APIView):
    permission_classes = [IsOwner]

    @extend_schema(
        summary="Update restaurant settings and customer menu appearance",
        description="Patch name or individual appearance fields. Upload a logo via POST /api/images/ and send its ID. "
                    "Send null for logo to clear it.",
        request=RestaurantSerializer, responses=RestaurantSerializer,
    )

    def patch(self, request):
        with transaction.atomic():
            restaurant = services.lock_restaurant(request.user.restaurant_id)
            serializer = RestaurantSerializer(restaurant, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response(serializer.data)


@extend_schema(tags=[openapi.ADMIN_API])
@extend_schema_view(
    list=extend_schema(summary="List cashier accounts"),
    retrieve=extend_schema(summary="View a cashier account"),
    create=extend_schema(summary="Add a cashier"),
    partial_update=extend_schema(summary="Update, disable, or reset a cashier account"),
)
class Cashiers(ManagedResource):
    queryset = User.objects.none()
    permission_classes = [IsOwner]
    serializer_class = CashierSerializer

    def get_queryset(self):
        return User.objects.filter(
            restaurant=self.request.user.restaurant, role=User.Role.CASHIER,
            is_staff=False, is_superuser=False,
        ).order_by("username")


@extend_schema(tags=[openapi.ADMIN_API, openapi.CASHIER_API])
@extend_schema_view(
    list=extend_schema(summary="List menu products", parameters=[ProductFilters]),
    retrieve=extend_schema(summary="View a menu product"),
    create=extend_schema(summary="Add a menu product"),
    partial_update=extend_schema(summary="Edit or hide a menu product"),
)
class Products(CatalogResource):
    queryset = Product.objects.none()
    permission_classes = [IsStaff]

    def get_serializer_class(self):
        if getattr(self, "swagger_fake_view", False) or self.request.user.role == User.Role.ADMIN:
            return CatalogProduct
        return ProductSerializer

    def get_queryset(self):
        if self.action == "list":
            return catalog_page(self.request)
        return menu_queryset(self.request.user.restaurant)


@extend_schema_view(
    list=extend_schema(
        tags=[openapi.ADMIN_API, openapi.CASHIER_API], summary="List tables and seat occupancy",
    ),
    retrieve=extend_schema(
        tags=[openapi.ADMIN_API, openapi.CASHIER_API], summary="View a table and its seats",
    ),
    create=extend_schema(tags=[openapi.ADMIN_API], summary="Create a table and numbered seats"),
    partial_update=extend_schema(tags=[openapi.ADMIN_API], summary="Activate or deactivate a table"),
)
class Tables(ManagedResource):
    queryset = DiningTable.objects.none()
    serializer_class = TableSerializer

    def get_permissions(self):
        return [IsStaff()] if self.action in ("list", "retrieve") else [IsOwner()]

    def get_queryset(self):
        return queries.tables_with_occupancy(self.request.user.restaurant_id)


@extend_schema(tags=[openapi.ADMIN_API])
class SeatQR(APIView):
    permission_classes = [IsOwner]
    renderer_classes = [JSONRenderer, QRRenderer]

    @extend_schema(
        summary="Download a seat QR code",
        responses={(200, "image/png"): OpenApiTypes.BINARY},
    )

    def get(self, request, pk):
        seat = get_object_or_404(Seat, pk=pk, table__restaurant_id=request.user.restaurant_id)
        return qr_image(request, seat.code)

    @extend_schema(
        summary="Invalidate and replace a seat QR code", request=None, responses={204: None},
    )
    @transaction.atomic
    def post(self, request, pk):
        services.lock_restaurant(request.user.restaurant_id)
        seat = get_object_or_404(Seat, pk=pk, table__restaurant_id=request.user.restaurant_id)
        if seat.orders.filter(status="open").exists() or Order.objects.filter(origin=seat, status="open").exists():
            raise services.Conflict("Close this bill before rotating the QR code.")
        seat.code = uuid4()
        seat.save(update_fields=["code"])
        return Response(status=204)


@extend_schema(tags=[openapi.ADMIN_API], summary="List customer feedback")
class FeedbackList(generics.ListAPIView):
    queryset = Feedback.objects.none()
    permission_classes = [IsOwner]
    serializer_class = FeedbackSerializer

    def get_queryset(self):
        return Feedback.objects.select_related("seat__table").filter(
            seat__table__restaurant_id=self.request.user.restaurant_id,
        )


@extend_schema(tags=[openapi.ADMIN_API])
class Overview(APIView):
    permission_classes = [IsOwner]

    @extend_schema(
        summary="Get live order, seating and menu totals with 14 days of sales",
        responses=OverviewReport,
    )
    def get(self, request):
        with timezone.override(request.user.restaurant.time_zone):
            data = overview(request.user.restaurant_id, timezone.localdate())
        return Response(data, headers={"Cache-Control": "no-store"})


@extend_schema(tags=[openapi.ADMIN_API])
class Sales(APIView):
    permission_classes = [IsOwner]

    @extend_schema(
        summary="Read daily sales", parameters=[ReportQuery], responses=openapi.sales,
    )

    def get(self, request):
        with timezone.override(request.user.restaurant.time_zone):
            day = checked(ReportQuery, request.query_params).get("date", timezone.localdate())
            return Response(daily_sales(request.user.restaurant_id, day))
