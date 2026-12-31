from io import BytesIO

from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import IsOwner
from .removal import OwnerRemoval, remove_category, remove_variants
from ..api import ManagedResource, PublicView, checked
from ..models import Addon, AddonGroup, Category, MenuImage, Product, Variant
from ..scheduling import stock_issue
from ..services import lock_restaurant
from ..serializers import resolve_category


class Picture(serializers.Serializer):
    file = serializers.FileField()


class Upload(APIView):
    permission_classes = [IsOwner]
    parser_classes = [MultiPartParser]

    @extend_schema(request=Picture, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        file = checked(Picture, request.data)["file"]
        if file.size > 4 * 1024 * 1024:
            raise serializers.ValidationError("Choose an image under 4 MB.")
        try:
            with Image.open(file, formats=("JPEG", "PNG", "WEBP")) as image:
                if image.width * image.height > 16000000 or image.get_format_mimetype() != file.content_type:
                    raise ValueError
                image.verify()
            file.seek(0)
            with Image.open(file) as image:
                image.thumbnail((1280, 1280))
                output = BytesIO()
                picture = ImageOps.exif_transpose(image)
                # The image endpoint serves JPEG. Keep transparent logos on a white matte.
                if "A" in picture.getbands() or "transparency" in picture.info:
                    rgba = picture.convert("RGBA")
                    picture = Image.new("RGB", picture.size, "white")
                    picture.paste(rgba, mask=rgba.getchannel("A"))
                picture.convert("RGB").save(output, "JPEG", quality=85)
        except (ValueError, SyntaxError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
            raise serializers.ValidationError("Choose a valid JPEG, PNG or WebP under 16 megapixels.")
        pic = MenuImage.objects.create(restaurant=request.user.restaurant, content=output.getvalue())
        return Response({"id": pic.pk, "url": f"/api/images/{pic.pk}/"}, status=201)


class PictureView(PublicView):
    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        image = get_object_or_404(MenuImage, pk=pk)
        return HttpResponse(bytes(image.content), content_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})


class ScheduleSerializer(serializers.ModelSerializer):
    days = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6),
                                 max_length=7, required=False)
    image = serializers.UUIDField(source="image_id", allow_null=True, required=False)

    def validate_days(self, value):
        return sorted(set(value))

    def validate_image(self, value):
        if value and not MenuImage.objects.filter(pk=value, restaurant=self.context["request"].user.restaurant).exists():
            raise serializers.ValidationError("Invalid image.")
        return value

    def validate_name(self, value):
        name = " ".join(value.split())
        if not name:
            raise serializers.ValidationError("Enter a name.")
        return name

    def validate(self, attrs):
        def get(key):
            return attrs.get(key, getattr(self.instance, key, None))
        start, end = get("start_time"), get("end_time")
        if bool(start) != bool(end) or (start and start == end):
            raise serializers.ValidationError("Enter both start and end times, or leave both blank.")
        return attrs


class CategorySerializer(ScheduleSerializer):
    product_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Category
        exclude = ["restaurant"]

    def update(self, instance, validated_data):
        result = super().update(instance, validated_data)
        result.products.filter(restaurant_id=result.restaurant_id).update(category=result.name)
        return result


class VariantSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False, min_value=1)

    class Meta:
        model = Variant
        exclude = ["product", "deleted"]


class OptionSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False, min_value=1)

    class Meta:
        model = Addon
        exclude = ["group"]


def save_choices(manager, rows, variants=False):
    existing = {row.pk: row for row in manager.all()}
    ids = [row["id"] for row in rows if "id" in row]
    # Keep IDs stable for outstanding orders, cancellations and stock corrections.
    if set(ids) != set(existing) or len(ids) != len(existing):
        raise serializers.ValidationError("Options changed. Reopen this editor before saving.")
    if variants:
        if sum(bool(row.get("is_default")) for row in rows) > 1:
            raise serializers.ValidationError("Select at most one default variant.")
        manager.update(is_default=False)
    for data in rows:
        pk = data.pop("id", None)
        if not data.get("name") or "price" not in data:
            raise serializers.ValidationError("Each option needs a name and price.")
        if pk:
            manager.filter(pk=pk).update(**data)
        else:
            manager.create(**data)


class GroupSerializer(serializers.ModelSerializer):
    options = OptionSerializer(many=True, min_length=1, max_length=80)

    class Meta:
        model = AddonGroup
        exclude = ["restaurant"]

    def validate(self, attrs):
        def get(key):
            return attrs.get(key, getattr(self.instance or AddonGroup(), key))
        maximum = get("maximum")
        count = len(attrs["options"]) if "options" in attrs else self.instance.options.count()
        if not 1 <= maximum <= count or get("minimum") > maximum or (not get("multiple") and maximum != 1):
            raise serializers.ValidationError("Check the selection limits and number of options.")
        return attrs

    def create(self, validated_data):
        rows = validated_data.pop("options")
        group = super().create(validated_data)
        save_choices(group.options, rows)
        return group

    def update(self, instance, validated_data):
        if "options" in validated_data:
            save_choices(instance.options, validated_data.pop("options"))
        return super().update(instance, validated_data)


class CatalogProduct(ScheduleSerializer):
    category = serializers.CharField(max_length=80, required=False)
    version = serializers.DateTimeField(required=False, write_only=True)
    category_id = serializers.IntegerField(source="category_record_id", min_value=1, max_value=2**63-1, required=False)
    variants = VariantSerializer(many=True, max_length=80, required=False)
    delete_variant_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=2**63-1), write_only=True,
        required=False, max_length=80, help_text="Explicit removals on edit. Send version and all remaining variants.",
    )
    groups = GroupSerializer(source="addon_groups", many=True, read_only=True)
    group_ids = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=2**63-1),
                                      write_only=True, required=False, max_length=80)
    orderable = serializers.BooleanField(read_only=True)
    stock_issue = serializers.CharField(read_only=True, allow_blank=True,
                                        help_text="Empty when orderable, otherwise manual, product_stock, "
                                                  "variant_stock, variants_disabled or required_addons.")

    class Meta:
        model = Product
        exclude = ["restaurant", "category_record", "addon_groups", "station", "deleted"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        issue = stock_issue(instance)
        data["stock_issue"] = issue
        data["orderable"] = not issue
        return data

    def validate_image_url(self, value):
        if value and not value.lower().startswith(("http://", "https://")):
            raise serializers.ValidationError("Enter an HTTP or HTTPS image URL.")
        return value

    def validate(self, attrs):
        super().validate(attrs)
        version = attrs.pop("version", None)
        if attrs.get("delete_variant_ids") and (not self.instance or not version or "variants" not in attrs):
            raise serializers.ValidationError("Variant removal requires a current product version and remaining variants.")
        if self.instance and version and version != self.instance.updated_at:
            raise serializers.ValidationError("Stock or product details changed. Reopen this product before saving.")
        if not self.instance and not (attrs.get("category") or attrs.get("category_record_id")):
            raise serializers.ValidationError({"category": "Choose a category."})
        if attrs.get("track_quantity", getattr(self.instance, "track_quantity", False)) and (
                attrs.get("quantity", getattr(self.instance, "quantity", None)) is None):
            raise serializers.ValidationError({"quantity": "Enter the stock quantity."})
        if "food_type" in attrs:
            attrs["is_veg"] = attrs["food_type"] == "veg"
        elif "is_veg" in attrs:
            attrs["food_type"] = "veg" if attrs["is_veg"] else "nonveg"
        return attrs

    def save(self, **kwargs):
        shop = self.context["request"].user.restaurant
        attrs = self.validated_data
        group_ids = attrs.pop("group_ids", None)
        variants = attrs.pop("variants", None)
        removed = attrs.pop("delete_variant_ids", [])
        if removed:
            remove_variants(self.instance, removed)
            # A detail lookup prefetches variants. Reload survivors inside this transaction.
            self.instance._prefetched_objects_cache.pop("variants", None)
        resolve_category(shop, attrs)
        product = super().save(**kwargs)
        if group_ids is not None:
            groups = list(AddonGroup.objects.filter(restaurant=shop, pk__in=group_ids))
            if len(groups) != len(group_ids):
                raise serializers.ValidationError({"group_ids": "Invalid groups."})
            product.addon_groups.set(groups)
        if variants is not None:
            save_choices(product.variants, variants, variants=True)
        return product


def menu_queryset(shop):
    groups = AddonGroup.objects.filter(restaurant=shop).prefetch_related("options")
    return (
        Product.objects.filter(restaurant=shop)
        .filter(Q(category_record__isnull=True) | Q(category_record__restaurant=shop))
        .select_related("category_record")
        .prefetch_related("variants", Prefetch("addon_groups", queryset=groups))
        .order_by("category_record__display_order", "category", "display_order", "name", "pk")
    )


class CatalogResource(ManagedResource):
    permission_classes = [IsOwner]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        lock_restaurant(request.user.restaurant_id)
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        lock_restaurant(request.user.restaurant_id)
        return super().update(request, *args, **kwargs)


@extend_schema(tags=[openapi.ADMIN_API])
class Categories(OwnerRemoval, CatalogResource):
    perform_destroy = staticmethod(remove_category)
    serializer_class = CategorySerializer
    queryset = Category.objects.none()

    def get_queryset(self):
        return Category.objects.filter(restaurant=self.request.user.restaurant,
                                       name__icontains=self.request.query_params.get("search", "")).annotate(
            product_count=Count("products", filter=Q(products__archived=False))).order_by("display_order", "name", "id")


class Groups(CatalogResource):
    serializer_class = GroupSerializer
    queryset = AddonGroup.objects.none()

    def get_queryset(self):
        return AddonGroup.objects.filter(restaurant=self.request.user.restaurant).prefetch_related("options")


class ProductFilters(serializers.Serializer):
    sort = serializers.ChoiceField(choices=["name", "-name", "price", "-price"], default="name")
    category_id = serializers.IntegerField(required=False, min_value=1, max_value=2**63-1)
    food_type = serializers.CharField(required=False, max_length=12)
    search = serializers.CharField(required=False, max_length=120)
    state = serializers.ChoiceField(choices=["available", "sold", "hidden", "archived"], required=False)


def catalog_page(request):
    query = checked(ProductFilters, request.query_params)
    state = query.pop("state", "")
    products = menu_queryset(request.user.restaurant).filter(archived=state == "archived")
    search = query.pop("search", "")
    sort = query.pop("sort", "name")
    if search:
        products = products.filter(Q(name__icontains=search) | Q(code__icontains=search))
    if "category_id" in query:
        products = products.filter(category_record_id=query.pop("category_id"))
    if state == "hidden":
        products = products.filter(visible=False)
    if state in ("sold", "available"):
        # Match stock_issue before pagination, including required add-on groups.
        variants = Variant.objects.filter(product_id=OuterRef("pk"))
        missing_choices = AddonGroup.objects.filter(product=OuterRef("pk"), available=True).annotate(
            usable=Count("options", filter=Q(options__available=True))
        ).filter(Q(usable__lt=F("minimum")) | Q(required=True, usable=0))
        products = products.alias(has_variants=Exists(variants),
                                  valid_variant=Exists(variants.filter(available=True).exclude(quantity=0)),
                                  missing_choices=Exists(missing_choices))
        sold = (Q(available=False) | (Q(track_quantity=True) & (Q(quantity=0) | Q(quantity__isnull=True))) |
                Q(has_variants=True, valid_variant=False) | Q(missing_choices=True))
        products = products.filter(sold) if state == "sold" else products.filter(visible=True).exclude(sold)
    return products.filter(**query).order_by(sort, "id")
