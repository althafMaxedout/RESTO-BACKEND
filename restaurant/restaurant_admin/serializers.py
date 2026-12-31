from uuid import uuid4
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework import serializers
from rest_framework.authtoken.models import Token

from ..models import DiningTable, Order, Seat, User
from ..serializers import StaffSerializer
from ..services import Conflict, lock_restaurant


class CashierSerializer(StaffSerializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=256)
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True)

    class Meta(StaffSerializer.Meta):
        fields = [*StaffSerializer.Meta.fields, "password"]
        read_only_fields = ["role"]

    def validate_email(self, value):
        return value.lower()

    def validate(self, attrs):
        if "password" in attrs:
            identity = User(
                username=attrs.get("username", getattr(self.instance, "username", "")),
                email=attrs.get("email", getattr(self.instance, "email", "")),
            )
            validate_password(attrs["password"], identity)
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(role=User.Role.CASHIER, **validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = User.objects.select_for_update().get(pk=instance.pk)
        if "password" in validated_data:
            instance.set_password(validated_data.pop("password"))
            Token.objects.filter(user=instance).delete()
        if validated_data.get("is_active") is False:
            Token.objects.filter(user=instance).delete()
        return super().update(instance, validated_data)


class SeatSerializer(serializers.ModelSerializer):
    occupied_since = serializers.DateTimeField(read_only=True, default=None)
    last_order = serializers.DateTimeField(read_only=True, default=None)
    unserved = serializers.IntegerField(read_only=True, default=0)
    outstanding = serializers.SerializerMethodField()

    def get_outstanding(self, seat) -> str:
        return format((getattr(seat, "gross", None) or 0) - (getattr(seat, "collected", None) or 0), ".2f")

    open_order_id = serializers.IntegerField(read_only=True, allow_null=True, default=None)
    pending_rounds = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Seat
        fields = ["id", "number", "open_order_id", "pending_rounds", "occupied_since", "last_order", "unserved", "outstanding"]


class TableSerializer(serializers.ModelSerializer):
    joined_to = serializers.IntegerField(source="joined_to_id", min_value=1, max_value=2**63-1,
                                         allow_null=True, required=False)
    active = serializers.BooleanField(default=True)
    seats = SeatSerializer(many=True, read_only=True)

    class Meta:
        model = DiningTable
        fields = ["id", "number", "capacity", "active", "seats", "name", "floor", "section", "waiter", "state", "table_qr", "joined_to"]

    def validate(self, attrs):
        if not self.instance and attrs.get("joined_to_id"):
            raise serializers.ValidationError("Create the table before joining tables.")
        if self.instance and any(
            key in attrs and attrs[key] != getattr(self.instance, key)
            for key in ("number", "capacity")
        ):
            raise serializers.ValidationError("Table numbers and seat layouts are fixed for order history.")
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        table = DiningTable.objects.create(qr_code=uuid4(), **validated_data)
        Seat.objects.bulk_create([Seat(table=table, number=n) for n in range(1, table.capacity + 1)])
        return table

    @transaction.atomic
    def update(self, instance, validated_data):
        lock_restaurant(instance.restaurant_id)
        instance = DiningTable.objects.get(pk=instance.pk)
        target = validated_data.get("joined_to_id", instance.joined_to_id)
        linked = instance.joined_tables.exists()
        if target and (linked or target == instance.pk or not DiningTable.objects.filter(
                pk=target, restaurant=instance.restaurant_id, active=True, state="available", joined_to=None).exists()):
            raise serializers.ValidationError("Choose a separate active primary table in this restaurant.")
        if (target or linked) and (not validated_data.get("active", instance.active)
                                   or validated_data.get("state", instance.state) != "available"):
            raise Conflict("Separate the tables before changing their service status.")
        if not instance.qr_code:
            instance.qr_code = uuid4()
        if (validated_data.get("active") is False or validated_data.get("state", "available") != "available") and (
                Order.objects.filter(status="open", seat__table=instance).exists() or
                Order.objects.filter(status="open", origin__table=instance).exists()):
            raise Conflict("Close open bills before deactivating the table.")
        return super().update(instance, validated_data)


class SalesDay(serializers.Serializer):
    date = serializers.DateField()
    paid_orders = serializers.IntegerField()
    total = serializers.CharField()


class MenuCounts(serializers.Serializer):
    total = serializers.IntegerField()
    available = serializers.IntegerField()


class OverviewReport(serializers.Serializer):
    sales = SalesDay(many=True)
    open_orders = serializers.IntegerField()
    outstanding = serializers.CharField()
    active_seats = serializers.IntegerField()
    products = MenuCounts()
    rounds = serializers.DictField(child=serializers.IntegerField())


class ReportQuery(serializers.Serializer):
    date = serializers.DateField(required=False)

    def validate_date(self, day):
        if not 1 < day.year < 9999:
            raise serializers.ValidationError("Select a date within the supported reporting range.")
        return day
