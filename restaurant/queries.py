"""Database queries shared across roles."""

from django.db.models import Count, F, FilteredRelation, Prefetch, Q, Max, Sum
from django.db.models.functions import Lower

from .models import DiningTable, Order, Round, Seat, User


def staff_with_email(email, role):
    return User.objects.alias(login_email=Lower("email")).filter(
        role=role, login_email=email,
    ).exclude(email="")


def detailed_orders():
    """Use one query each for bills, rounds and items, including multi-bill pages."""
    return Order.objects.select_related("seat__table__joined_to").prefetch_related("rounds__items")


def staff_orders(restaurant_id):
    return detailed_orders().filter(seat__table__restaurant_id=restaurant_id)


def tables_with_occupancy(restaurant_id):
    # one_open_bill_per_seat guarantees at most one matching order per seat.
    # Keep the predicate on the outer join so free seats still appear.
    seats = (
        Seat.objects.alias(
            current_bill=FilteredRelation("orders", condition=Q(orders__status=Order.Status.OPEN))
        )
        .annotate(
            open_order_id=F("current_bill__id"),
            occupied_since=F("current_bill__opened_at"),
            last_order=Max("current_bill__rounds__created_at"),
            collected=F("current_bill__collected"),
            gross=Sum(F("current_bill__rounds__items__unit_price") * F("current_bill__rounds__items__quantity"),
                      filter=~Q(current_bill__rounds__status="cancelled")),
            unserved=Count("current_bill__rounds", distinct=True,
                           filter=~Q(current_bill__rounds__status__in=["cancelled", "served"])),
            pending_rounds=Count(
                "current_bill__rounds", distinct=True,
                filter=Q(current_bill__rounds__status=Round.Status.SUBMITTED),
            ),
        )
        .order_by("number")
    )
    return DiningTable.objects.filter(restaurant_id=restaurant_id).select_related("floor_ref", "area").prefetch_related(
        Prefetch("seats", queryset=seats)
    )
