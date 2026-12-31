from rest_framework import serializers

from ..models import Product
from ..restaurant_admin.catalog import GroupSerializer
from ..scheduling import in_stock


class Coordinates(serializers.Serializer):
    latitude = serializers.DecimalField(max_digits=23, decimal_places=20, min_value=-90, max_value=90, required=False)
    longitude = serializers.DecimalField(max_digits=23, decimal_places=20, min_value=-180, max_value=180, required=False)


class Extra(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    quantity = serializers.IntegerField(min_value=1, max_value=99, default=1)


class Selection(serializers.Serializer):
    variant_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False, allow_null=True)
    addons = Extra(many=True, required=False, max_length=100)
    product_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    quantity = serializers.IntegerField(min_value=1, max_value=99)


class Submission(Coordinates):
    request_id = serializers.UUIDField()
    note = serializers.CharField(max_length=500, allow_blank=True, default="")
    items = Selection(many=True, min_length=1, max_length=100)


class GuestProduct(serializers.ModelSerializer):
    variants = serializers.SerializerMethodField()
    groups = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = ["id", "name", "description", "category", "image_url", "price", "is_veg", "available",
                  "variants", "groups", "recommended", "food_type", "prep_minutes", "allergens", "spice", "serving"]

    def get_image_url(self, product) -> str:
        return f"/api/images/{product.image_id}/" if product.image_id else product.image_url

    def get_available(self, product) -> bool:
        return in_stock(product)

    def get_variants(self, product) -> list[dict]:
        return [dict(id=v.pk, name=v.name, price=str(v.price), is_default=v.is_default,
                     available=v.available and v.quantity != 0) for v in product.variants.all()]

    def get_groups(self, product) -> list[dict]:
        return GroupSerializer([g for g in product.addon_groups.all() if g.available], many=True).data
