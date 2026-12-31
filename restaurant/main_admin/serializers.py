from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema_field
from drf_spectacular.utils import inline_serializer
from rest_framework import serializers
from rest_framework.authtoken.models import Token

from ..models import User
from ..serializers import RestaurantSerializer


class PlatformCredentials(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)


class PlatformUser(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "role"]

    def get_role(self, user) -> str:
        return "platform"


platform_session = inline_serializer(
    name="PlatformSession",
    fields={
        "token": serializers.CharField(),
        "expires_at": serializers.DateTimeField(),
        "user": PlatformUser(),
    },
)


class OwnerAccount(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True, required=False)

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "is_active", "password"]
        read_only_fields = ["id", "username"]

    def validate_email(self, email):
        return email.lower()

    def validate(self, attrs):
        password = attrs.get("password")
        if password:
            identity = User(username=self.instance.username, email=attrs.get("email", self.instance.email))
            validate_password(password, identity)
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        locked = get_object_or_404(User.objects.select_for_update(), pk=instance.pk, role=User.Role.ADMIN)
        password = validated_data.pop("password", None)
        access_changed = any(
            field in validated_data and validated_data[field] != getattr(locked, field)
            for field in ("email", "is_active")
        )
        if password:
            locked.set_password(password)
        updated = super().update(locked, validated_data)
        if password or access_changed:
            Token.objects.filter(user=updated).delete()
        return updated


class PlatformRestaurantDetails(RestaurantSerializer):
    class Meta(RestaurantSerializer.Meta):
        fields = [field for field in RestaurantSerializer.Meta.fields if field not in {"appearance", "default_appearance"}]


class PlatformRestaurant(PlatformRestaurantDetails):
    registered_at = serializers.DateTimeField(read_only=True, allow_null=True)
    owner = serializers.SerializerMethodField()

    class Meta(PlatformRestaurantDetails.Meta):
        fields = [*PlatformRestaurantDetails.Meta.fields, "owner", "registered_at"]

    @extend_schema_field(OwnerAccount(allow_null=True))
    def get_owner(self, restaurant):
        owner = next(iter(restaurant.owner_accounts), None)
        return OwnerAccount(owner).data if owner else None


class ProvisionRequest(PlatformRestaurantDetails):
    owner_email = serializers.EmailField(max_length=254)
    owner_first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    owner_last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    owner_password = serializers.CharField(max_length=256, write_only=True)
    confirm_password = serializers.CharField(max_length=256, write_only=True)

    class Meta(PlatformRestaurantDetails.Meta):
        fields = [
            *[field for field in PlatformRestaurantDetails.Meta.fields if field != "requires_location"],
            "owner_email", "owner_first_name", "owner_last_name", "owner_password", "confirm_password",
        ]


class DirectoryFilters(serializers.Serializer):
    search = serializers.CharField(max_length=150, required=False, allow_blank=True)
    ordering = serializers.ChoiceField(choices=["open", "paused"], required=False)
    access = serializers.ChoiceField(choices=["assigned", "unassigned", "active", "disabled"], required=False)
    sort = serializers.ChoiceField(choices=["name", "-name", "recent", "oldest"], required=False)


class PlatformOverview(serializers.Serializer):
    total = serializers.IntegerField()
    enabled = serializers.IntegerField()
    active = serializers.IntegerField()
    disabled = serializers.IntegerField()
    today = serializers.DateField()
    coverage = serializers.IntegerField()
    registrations = serializers.DictField(child=serializers.IntegerField())
    recent = PlatformRestaurant(many=True)
