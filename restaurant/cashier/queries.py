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
