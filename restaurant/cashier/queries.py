from dataclasses import dataclass

from ..models import OrderEvent


EVENT_PAGE_SIZE = 100


@dataclass(frozen=True)
class EventPage:
    results: list[OrderEvent]
    next_after: int
    has_more: bool


def events_after(restaurant_id, after):
    # Fetch one extra row to detect a following page without counting the backlog.
    events = list(
        OrderEvent.objects.filter(
            restaurant_id=restaurant_id,
            order__seat__table__restaurant_id=restaurant_id,
            id__gt=after,
        )
        .select_related("order__seat__table")
        .order_by("id")[: EVENT_PAGE_SIZE + 1]
    )
    page = events[:EVENT_PAGE_SIZE]
    return EventPage(
        results=page,
        next_after=page[-1].pk if page else after,
        has_more=len(events) > EVENT_PAGE_SIZE,
    )

def refund_quote(order):
    """Return the original tender amounts for a full bill refund."""
    from decimal import Decimal
    from ..models import Order

    if order.status != Order.Status.PAID or not order.paid_amount:
        return None
    amounts = {}
    currencies = set()
    for payment in order.payments.all():
        if payment.method not in Order.Method.values:
            return None
        amounts[payment.method] = amounts.get(payment.method, Decimal("0.00")) + payment.amount
        currency = payment.collection.receipt_details.get("currency")
        if currency:
            currencies.add(currency)
    if not amounts and order.payment_method in Order.Method.values:
        amounts[order.payment_method] = order.paid_amount
    if sum(amounts.values()) != order.paid_amount or len(currencies) > 1:
        return None
    return {
        "amount": order.paid_amount,
        "currency": next(iter(currencies)) if currencies else order.seat.table.restaurant.currency,
        "methods": [{"method": method, "amount": format(amount, ".2f")} for method, amount in sorted(amounts.items())],
    }
