from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from .scheduling import accepting

from .models import Feedback, LineItem, MenuImage, Order, Product, Restaurant, Round, User


class StaffSerializer(serializers.ModelSerializer):
    is_active = serializers.BooleanField(default=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "is_active"]
        read_only_fields = ["email", "role"]


class Period(serializers.Serializer):
    day = serializers.IntegerField(min_value=0, max_value=6)
    start = serializers.RegexField(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end = serializers.RegexField(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class MenuAppearanceSerializer(serializers.Serializer):
    title = serializers.CharField(source="menu_title", allow_blank=True, max_length=80)
    logo = serializers.UUIDField(source="menu_logo_id", allow_null=True)
    theme = serializers.ChoiceField(source="menu_theme", choices=Restaurant.Theme.choices)
    font = serializers.ChoiceField(source="menu_font", choices=Restaurant.Font.choices)
    layout = serializers.ChoiceField(source="menu_layout", choices=Restaurant.Layout.choices)
    accent = serializers.RegexField(r"^#[0-9a-fA-F]{6}$", source="menu_accent", allow_blank=True,
                                    help_text="Hex colour #RRGGBB, or blank for the theme colour.")

    def validate_logo(self, value):
        shop = self.root.instance
        if value and (not shop or not MenuImage.objects.filter(pk=value, restaurant=shop).exists()):
            raise serializers.ValidationError("Choose an image uploaded by this restaurant.")
        return value


class RestaurantSerializer(serializers.ModelSerializer):
    appearance = MenuAppearanceSerializer(source="*", required=False)
    default_appearance = serializers.SerializerMethodField()
    hours = Period(many=True, required=False, max_length=42)
    holidays = serializers.ListField(child=serializers.DateField(), max_length=366, required=False)
    open_now = serializers.SerializerMethodField()
    payment_methods = serializers.SerializerMethodField()

    @extend_schema_field(MenuAppearanceSerializer())
    def get_default_appearance(self, shop):
        # Use the same defaults as a newly provisioned restaurant, without saving a row.
        return MenuAppearanceSerializer(Restaurant()).data

    def get_payment_methods(self, shop) -> list[str]:
        return [method for method in Order.Method.values if getattr(shop, method)]

    def get_open_now(self, shop) -> bool:
        return accepting(shop)

    upi_address = serializers.RegexField(r"^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9.-]{2,32}$",
                                         allow_blank=True, required=False)

    def validate_holidays(self, days):
        return [d.isoformat() for d in days]

    def validate_time_zone(self, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise serializers.ValidationError("Use a valid IANA time zone.")
        return value

    def validate(self, attrs):
        shop = self.instance or Restaurant()
        if not any(attrs.get(k, getattr(shop, k)) for k in Order.Method.values):
            raise serializers.ValidationError("Enable at least one payment method.")
        if attrs.get("automatic_hours", shop.automatic_hours) and not attrs.get("hours", shop.hours):
            raise serializers.ValidationError("Add opening hours before enabling automatic ordering.")
        return attrs

    class Meta:
        model = Restaurant
        fields = [
            "id", "name", "address", "latitude", "longitude", "radius_m",
            "accepting_orders", "requires_location", "allow_additional", "open_now", "contact_phone",
            "time_zone", "currency", "description", "email", "whatsapp", "city", "state", "postal_code", "country",
            "hours", "automatic_hours", "holidays", "auto_accept", "instructions",
            "max_quantity", "cash", "upi", "card", "payment_methods", "partial_payments", "split_payments",
            "appearance", "default_appearance", "upi_address", "receipt_registration", "receipt_footer",
        ]


def resolve_category(shop, attrs):
    """Link legacy category names under the existing restaurant write lock."""
    from .models import Category
    from django.shortcuts import get_object_or_404

    if "category_record_id" in attrs:
        category = get_object_or_404(Category, restaurant=shop, pk=attrs["category_record_id"])
        attrs["category"] = category.name
    elif "category" in attrs:
        name = " ".join(attrs["category"].split())
        category, _ = Category.objects.get_or_create(
            restaurant=shop, name__iexact=name, defaults={"name": name})
        attrs.update(category_record=category, category=category.name)


class ProductSerializer(serializers.ModelSerializer):
    """Compatibility surface for cashiers. Keep the original editable fields."""

    def save(self, **kwargs):
        attrs = self.validated_data
        if "is_veg" in attrs:
            attrs["food_type"] = "veg" if attrs["is_veg"] else "nonveg"
        resolve_category(self.context["request"].user.restaurant, attrs)
        return super().save(**kwargs)

    available = serializers.BooleanField(default=True)
    is_veg = serializers.BooleanField(required=False)

    class Meta:
        model = Product
        fields = ["id", "name", "description", "category", "image_url", "price", "is_veg", "food_type", "available"]
        read_only_fields = ["food_type"]


class FeedbackSerializer(serializers.ModelSerializer):
    table = serializers.IntegerField(source="seat.table.number", read_only=True)
    seat_number = serializers.IntegerField(source="seat.number", read_only=True)
    comment = serializers.CharField(max_length=500, allow_blank=True, default="")

    class Meta:
        model = Feedback
        fields = ["id", "table", "seat_number", "rating", "comment", "updated_at"]


class ItemSerializer(serializers.ModelSerializer):
    line_total = serializers.SerializerMethodField()

    def get_line_total(self, item) -> str:
        return format(item.unit_price * item.quantity, ".2f")

    class Meta:
        model = LineItem
        fields = ["id", "product_id", "name", "unit_price", "quantity", "variant_name", "addons",
                  "settled_quantity", "base_price", "line_total"]


class RoundSerializer(serializers.ModelSerializer):
    items = ItemSerializer(many=True)

    class Meta:
        model = Round
        fields = ["id", "status", "created_at", "note", "items", "reason", "rejected"]


class OrderSerializer(serializers.ModelSerializer):
    table = serializers.IntegerField(source="seat.table.number")
    seat_number = serializers.IntegerField(source="seat.number")
    total = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    rounds = RoundSerializer(many=True)
    payment_status = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()

    def get_payment_status(self, order) -> str:
        if order.status == "paid":
            return "paid"
        return "partial" if order.collected else "unpaid"


    def get_outstanding(self, order) -> str:
        return format(order.total - order.collected, ".2f")

    class Meta:
        model = Order
        fields = [
            "id", "table", "seat_number", "status", "opened_at", "closed_at", "rounds",
            "total", "payment_method", "paid_amount", "collected", "outstanding", "payment_status", "bill_requested_at",
        ]
