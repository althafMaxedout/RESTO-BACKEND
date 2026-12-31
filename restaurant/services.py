"""Order transactions share the restaurant lock and the event stream."""

from rest_framework.exceptions import APIException

from .models import OrderEvent, Restaurant


class Conflict(APIException):
    status_code = 409
    default_detail = "This operation conflicts with the current order."


def lock_restaurant(pk):
    # Serialize event writers per restaurant so a polling cursor cannot skip a late commit.
    return Restaurant.objects.select_for_update().get(pk=pk)


def record_event(order, action, *, batch=None, actor=None):
    # Derive the stream from the seat. Never accept a client-supplied restaurant.
    OrderEvent.objects.create(
        restaurant_id=order.seat.table.restaurant_id, order=order, batch=batch,
        action=action, actor=actor,
    )
