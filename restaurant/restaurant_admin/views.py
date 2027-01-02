from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi, queries, services
from ..access import CanManageProducts, CanViewTables, IsOwner, IsStaff
from ..api import ManagedResource, checked
from ..models import DiningArea, DiningTable, Feedback, Product, User
from .removal import OwnerRemoval, remove_product, remove_table
from ..serializers import FeedbackSerializer, ProductSerializer, RestaurantSerializer
from .catalog import CatalogProduct, CatalogResource, ProductFilters, catalog_page, menu_queryset
from .queries import daily_sales, overview
from .serializers import AreaSerializer, CashierSerializer, OverviewReport, ReportQuery, TableSerializer, WaiterSerializer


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
            restaurant=self.request.user.restaurant, role=self.serializer_class.staff_role,
            is_staff=False, is_superuser=False,
        ).order_by("username")


@extend_schema(tags=[openapi.ADMIN_API])
@extend_schema_view(
    list=extend_schema(summary="List waiter accounts"),
    retrieve=extend_schema(summary="View a waiter account"),
    create=extend_schema(summary="Add a waiter"),
    partial_update=extend_schema(summary="Update, disable, or reset a waiter account"),
)
class Waiters(Cashiers):
    serializer_class = WaiterSerializer


@extend_schema(tags=[openapi.ADMIN_API, openapi.CASHIER_API])
@extend_schema_view(
    list=extend_schema(summary="List menu products", parameters=[ProductFilters]),
    retrieve=extend_schema(summary="View a menu product"),
    create=extend_schema(summary="Add a menu product", description=(
        "Restaurant owner or cashier with can_add_products. Cashiers submit name, category, price, "
        "and optionally description, image_url, is_veg and available."
    )),
    partial_update=extend_schema(summary="Edit or hide a menu product (owner or can_add_products)"),
)
class Products(OwnerRemoval, CatalogResource):
    perform_destroy = staticmethod(remove_product)
    queryset = Product.objects.none()
    permission_classes = [IsStaff]

    def get_permissions(self):
        if self.action in ("create", "partial_update", "update"):
            return [CanManageProducts()]
        return super().get_permissions()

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
        tags=[openapi.ADMIN_API, openapi.CASHIER_API], summary="List tables and seat occupancy (owner or can_view_tables)",
    ),
    retrieve=extend_schema(
        tags=[openapi.ADMIN_API, openapi.CASHIER_API], summary="View a table and its seats",
    ),
    create=extend_schema(tags=[openapi.ADMIN_API], summary="Create a table and numbered seats"),
    partial_update=extend_schema(tags=[openapi.ADMIN_API], summary="Update table service, floor, area or grouping"),
)
class Tables(OwnerRemoval, CatalogResource):
    perform_destroy = staticmethod(remove_table)
    queryset = DiningTable.objects.none()
    serializer_class = TableSerializer

    def get_permissions(self):
        return [CanViewTables()] if self.action in ("list", "retrieve") else [IsOwner()]

    def get_queryset(self):
        return queries.tables_with_occupancy(self.request.user.restaurant_id)


@extend_schema(tags=[openapi.ADMIN_API])
class Areas(OwnerRemoval, CatalogResource):
    serializer_class = AreaSerializer
    queryset = DiningArea.objects.none()

    def get_queryset(self):
        return DiningArea.objects.filter(restaurant_id=self.request.user.restaurant_id)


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
