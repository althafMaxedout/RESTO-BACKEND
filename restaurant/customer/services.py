import hashlib
import math
from uuid import UUID

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError

from .. import services as domain
from ..models import LineItem, Order, Round, Seat
from ..scheduling import accepting
from .pricing import matches, price_lines, selections
from ..services import Conflict, lock_restaurant


def seat_for(code):
    return get_object_or_404(
        Seat.objects.select_related("table__restaurant"),
        code=code, table__active=True,
    )


def verify_ordering(restaurant, data, additional=False):
    if not accepting(restaurant, additional):
        raise Conflict("This restaurant has paused ordering.")
    if not restaurant.requires_location:
        return
    if "latitude" not in data or "longitude" not in data:
        raise ValidationError("Share your location to order at this restaurant.")
    lat1, lat2 = math.radians(restaurant.latitude), math.radians(data["latitude"])
    delta_lon = math.radians(data["longitude"] - restaurant.longitude)
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2)
    distance = 2 * 6371000 * math.asin(math.sqrt(min(1.0, max(0.0, a))))
    if distance > restaurant.radius_m:
        raise PermissionDenied("Please order from inside the restaurant area.")


def visit_hash(seat, value):
    try:
        visit = UUID(value or "")
        if visit.version != 4:
            raise ValueError
    except ValueError:
        raise ValidationError({"X-Visit-ID": "A private random UUID v4 is required."})
    return hashlib.sha256(f"{seat.pk}:{visit}".encode()).hexdigest()


@transaction.atomic
def submit(code, visit_id, data):
    quantities = selections(data["items"])
    restaurant_id = get_object_or_404(Seat.objects.values("table__restaurant_id"), code=code)
    restaurant = lock_restaurant(restaurant_id["table__restaurant_id"])
    seat = seat_for(code)
    visit = visit_hash(seat, visit_id)
    order = Order.objects.select_related("seat__table").filter(visit_hash=visit, seat__table__restaurant=restaurant).first()
    if order:
        previous = order.rounds.filter(request_id=data["request_id"]).first()
        if previous:
            if (previous.note != data["note"] or
                    not matches(previous, quantities)):
                raise Conflict("This request ID was already used for different items.")
            return order.pk, False
        if order.status != Order.Status.OPEN:
            raise Conflict("This bill is closed. Start a new visit.")
    elif seat.orders.filter(status=Order.Status.OPEN).exists():
        raise Conflict("This seat already has an open bill. Ask the cashier for help.")

    if (order.seat.table if order else seat.table).state != "available":
        raise Conflict("This table is unavailable.")
    verify_ordering(restaurant, data, additional=bool(order))
    if data["note"] and not restaurant.instructions:
        raise ValidationError("Special instructions are disabled.")
    lines = price_lines(restaurant, quantities)
    is_new = order is None
    if is_new:
        order = Order.objects.create(seat=seat, origin=seat, visit_hash=visit)
    batch = Round.objects.create(order=order, request_id=data["request_id"], note=data["note"],
                                 status=Round.Status.ACCEPTED if restaurant.auto_accept else Round.Status.SUBMITTED)
    for line in lines:
        line.batch = batch
    LineItem.objects.bulk_create(lines)
    domain.record_event(order, "order_opened" if is_new else "items_added", batch=batch)
    return order.pk, True
