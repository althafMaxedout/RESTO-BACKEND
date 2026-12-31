"""OpenAPI descriptions for response dictionaries and visit headers."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, inline_serializer
from rest_framework import serializers

from .cashier.serializers import EventSerializer
from .serializers import MenuAppearanceSerializer, RestaurantSerializer, StaffSerializer


STAFF_LOGIN = "Staff login"
MAIN_ADMIN_API = "Main admin API"
ADMIN_API = "Admin API"
CASHIER_API = "Cashier API"
CUSTOMER_API = "Customer API"

login_response = inline_serializer(
    name="LoginResponse",
    fields={
        "token": serializers.CharField(),
        "expires_at": serializers.DateTimeField(),
        "user": StaffSerializer(),
        "restaurant_id": serializers.IntegerField(),
    },
)

profile = inline_serializer(
    name="StaffProfile",
    fields={"user": StaffSerializer(), "restaurant": RestaurantSerializer()},
)

seat_label = inline_serializer(
    name="SeatLabel",
    fields={
        "restaurant": serializers.CharField(),
        "table": serializers.IntegerField(),
        "appearance": MenuAppearanceSerializer(),
        "seats": inline_serializer(name="TableSeat", many=True, required=False, fields={
            "number": serializers.IntegerField(), "code": serializers.UUIDField(),
        }),
        "seat_number": serializers.IntegerField(required=False),
        "currency": serializers.CharField(required=False),
        "max_quantity": serializers.IntegerField(required=False),
        "instructions": serializers.BooleanField(required=False),
        "allow_additional": serializers.BooleanField(required=False),
        "accepting_orders": serializers.BooleanField(required=False),
        "requires_location": serializers.BooleanField(required=False),
    },
)

event_page = inline_serializer(
    name="EventPage",
    fields={
        "results": EventSerializer(many=True),
        "next_after": serializers.IntegerField(),
        "has_more": serializers.BooleanField(),
    },
)

sales = inline_serializer(
    name="DailySales",
    fields={
        "date": serializers.DateField(),
        "total": serializers.CharField(),
        "paid_orders": serializers.IntegerField(),
        "by_method": serializers.DictField(child=serializers.CharField()),
    },
)

optional_visit_id = OpenApiParameter(
    name="X-Visit-ID", type=OpenApiTypes.UUID, location=OpenApiParameter.HEADER, required=False,
    description="Existing visit ID to check whether additional orders are available.",
)

visit_id = OpenApiParameter(
    name="X-Visit-ID",
    type=OpenApiTypes.UUID,
    location=OpenApiParameter.HEADER,
    required=True,
    description="Generate a private random UUID v4. Reuse it for this guest's visit to the same seat.",
)
