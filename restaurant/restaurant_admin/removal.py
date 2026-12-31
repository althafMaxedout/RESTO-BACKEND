"""Owner-only removal, serialized with order submission and catalog edits."""
from uuid import uuid4

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import IsOwner
from ..api import ManagedResource
from ..models import LineItem, Order, Product, Variant
from ..services import Conflict, lock_restaurant


def require_closed_table(table):
    if Order.objects.filter(Q(seat__table=table) | Q(origin__table=table), status=Order.Status.OPEN).exists():
        raise Conflict("Close all bills for this table first, including transferred orders.")


def remove_table(table):
    require_closed_table(table)
    if table.joined_to_id or table.joined_tables.exists():
        raise Conflict("Separate joined tables before deleting them.")
    table.deleted = True
    table.active = False
    table.area = table.floor_ref = None
    table.qr_code = uuid4()
    table.save(update_fields=["deleted", "active", "area", "floor_ref", "qr_code"])


def remove_product(product):
    if LineItem.objects.filter(product=product, batch__order__status=Order.Status.OPEN).exists():
        raise Conflict("Close the open bills containing this product before deleting it.")
    product.variants.update(deleted=True, available=False, is_default=False)
    product.addon_groups.clear()
    product.category_record = None
    product.deleted = product.archived = True
    product.available = False
    product.save(update_fields=["deleted", "archived", "available", "category_record", "updated_at"])


def remove_category(category):
    if category.products.exists():
        raise Conflict("Move or delete this category’s products first, including archived products.")
    category.delete()


class OwnerRemoval:
    http_method_names = [*ManagedResource.http_method_names, "delete"]

    def get_permissions(self):
        if self.action == "destroy":
            return [IsOwner()]
        return super().get_permissions()

    @extend_schema(tags=[openapi.ADMIN_API], responses={204: None})
    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        lock_restaurant(request.user.restaurant_id)
        self.perform_destroy(self.get_object())
        return Response(status=204)

    def perform_destroy(self, instance):
        instance.delete()


def remove_variants(product, ids):
    variants = Variant.objects.filter(product=product, pk__in=ids)
    if variants.count() != len(ids):
        raise Conflict("The variants changed. Reopen the product and try again.")
    if LineItem.objects.filter(variant__in=variants, batch__order__status=Order.Status.OPEN).exists():
        raise Conflict("Close the open bills containing this variant before deleting it.")
    variants.update(deleted=True, available=False, is_default=False)


class RemoveVariant(APIView):
    permission_classes = [IsOwner]

    @extend_schema(tags=[openapi.ADMIN_API], summary="Delete a product variant", responses={204: None})
    @transaction.atomic
    def delete(self, request, pk):
        shop = lock_restaurant(request.user.restaurant_id)
        variant = get_object_or_404(Variant, pk=pk, product__restaurant=shop, product__deleted=False)
        remove_variants(variant.product, [pk])
        # Invalidate already-open product editors, including stock changes.
        Product.objects.filter(pk=variant.product_id).update(updated_at=timezone.now())
        return Response(status=204)
