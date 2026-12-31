from uuid import uuid4

from django.db import transaction
from django.db.models import F
from .billing import post_payment
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rest_framework.exceptions import PermissionDenied

from .. import queries
from ..access import may
from ..models import Order, Round, Product, Variant
from ..services import Conflict, lock_restaurant, record_event


TRANSITIONS = {
    Round.Status.SUBMITTED: {Round.Status.ACCEPTED, Round.Status.CANCELLED},
    Round.Status.ACCEPTED: {Round.Status.PREPARING, Round.Status.CANCELLED},
    Round.Status.PREPARING: {Round.Status.READY, Round.Status.CANCELLED},
    Round.Status.READY: {Round.Status.SERVED, Round.Status.CANCELLED},
}


@transaction.atomic
def change_round(user, order_id, batch_id, status, reason='', rejected=False):
    lock_restaurant(user.restaurant_id)
    order = get_object_or_404(
        Order.objects.select_related("seat__table"),
        pk=order_id, seat__table__restaurant_id=user.restaurant_id,
    )
    batch = get_object_or_404(Round, pk=batch_id, order=order)
    if batch.status == status:
        return
    if order.status != Order.Status.OPEN or status not in TRANSITIONS.get(batch.status, set()):
        raise Conflict("Invalid round status change.")
    if rejected and (batch.status != "submitted" or status != "cancelled" or not reason):
        raise Conflict("Only pending rounds can be rejected with a reason.")
    if status == "cancelled":
        if not may(user, "can_cancel"):
            raise PermissionDenied("Cancellation requires manager permission.")
        batch.reason = reason
        batch.rejected = rejected
        batch.cancelled_by = user
        for line in batch.items.all():
            if line.stock_tracked or line.variant_tracked:
                Product.objects.filter(pk=line.product_id, restaurant=user.restaurant).update(updated_at=timezone.now())
            if line.stock_tracked:
                Product.objects.filter(pk=line.product_id, restaurant=user.restaurant).update(quantity=F("quantity")+line.quantity)
            if line.variant_tracked:
                Variant.objects.filter(pk=line.variant_id, product_id=line.product_id).update(quantity=F("quantity")+line.quantity)
    batch.status = status
    batch.save(update_fields=["status", "reason", "rejected", "cancelled_by"])
    record_event(order, status, batch=batch, actor=user)
    if status == Round.Status.CANCELLED and not order.rounds.exclude(status=status).exists():
        order.status = Order.Status.CANCELLED
        order.closed_at = timezone.now()
        order.closed_by = user
        order.save(update_fields=["status", "closed_at", "closed_by"])


@transaction.atomic
def settle(user, order_id, method, amount):
    shop = lock_restaurant(user.restaurant_id)
    order = get_object_or_404(queries.staff_orders(user.restaurant_id), pk=order_id)
    if order.status == Order.Status.PAID and order.payment_method == method and order.paid_amount == amount:
        return order
    if order.status != Order.Status.OPEN:
        raise Conflict("This bill is already closed.")
    post_payment(shop, user, {order.pk: order},
                 [{"order_id": order.pk, "amount": amount, "outstanding": amount}],
                 [{"method": method, "amount": amount}], uuid4(), "legacy")
    return order
