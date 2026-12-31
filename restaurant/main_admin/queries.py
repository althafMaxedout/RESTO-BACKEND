from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, Count, Exists, F, Min, OuterRef, Prefetch, Q, Subquery, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from ..models import Restaurant, User


def restaurants_with_owners():
    return Restaurant.objects.order_by("name", "id").prefetch_related(
        Prefetch(
            "user_set",
            queryset=User.objects.filter(role=User.Role.ADMIN),
            to_attr="owner_accounts",
        )
    )


def registrations():
    # Legacy restaurants may have no creation event. Never substitute an owner's join date.
    return LogEntry.objects.filter(
        content_type_id=ContentType.objects.get_for_model(Restaurant).pk,
        action_flag=ADDITION,
    ).order_by()


def directory(*, search="", access="", ordering="", sort="name"):
    added = registrations().filter(object_id=Cast(OuterRef("pk"), CharField()))
    owners = User.objects.filter(role=User.Role.ADMIN, restaurant_id=OuterRef("pk"))
    items = restaurants_with_owners().annotate(
        registered_at=Subquery(added.order_by("action_time").values("action_time")[:1]),
    )
    if search:
        matching = owners.annotate(
            full_name=Concat("first_name", Value(" "), "last_name")
        ).filter(Q(email__icontains=search) | Q(full_name__icontains=search))
        items = items.filter(
            Q(name__icontains=search) | Q(address__icontains=search)
            | Q(contact_phone__icontains=search) | Exists(matching)
        )
    if access in ("active", "disabled"):
        items = items.filter(Exists(owners.filter(is_active=access == "active")))
    elif access:
        items = items.filter(Exists(owners) if access == "assigned" else ~Exists(owners))
    if ordering:
        items = items.filter(accepting_orders=ordering == "open")
    order = {
        "name": "name", "-name": "-name",
        "recent": F("registered_at").desc(nulls_last=True),
        "oldest": F("registered_at").asc(nulls_last=True),
    }
    return items.order_by(order[sort], "id")


def overview():
    today = timezone.localdate()
    # Twelve calendar months, including this month.
    start = today.replace(day=1, month=1) if today.month == 12 else today.replace(
        year=today.year - 1, month=today.month + 1, day=1,
    )
    totals = Restaurant.objects.aggregate(
        total=Count("pk"), enabled=Count("pk", filter=Q(accepting_orders=True)),
    )
    admins = User.objects.filter(role=User.Role.ADMIN, restaurant__isnull=False).aggregate(
        active=Count("pk", filter=Q(is_active=True)), disabled=Count("pk", filter=Q(is_active=False)),
    )
    ids = Restaurant.objects.annotate(ref=Cast("pk", CharField())).values("ref")
    entries = registrations().filter(object_id__in=ids).values("object_id").annotate(first=Min("action_time"))
    # Stream one timestamp per restaurant, keeping only daily counts and the
    # five newest IDs. Avoid a correlated log lookup for every restaurant.
    by_day = {}
    latest = {}
    coverage = 0
    for entry in entries.order_by("-first", "object_id").iterator(chunk_size=1000):
        date = timezone.localdate(entry["first"])
        if date > today:
            continue
        coverage += 1
        if len(latest) < 5:
            latest[int(entry["object_id"])] = entry["first"]
        if date >= start:
            key = date.isoformat()
            by_day[key] = by_day.get(key, 0) + 1
    if latest:
        records = restaurants_with_owners().in_bulk(latest)
        recent = []
        for pk, registered_at in latest.items():
            if pk in records:
                records[pk].registered_at = registered_at
                recent.append(records[pk])
    else:
        recent = restaurants_with_owners()[:5]
    return {
        **totals, **admins, "today": today, "coverage": coverage,
        "registrations": by_day, "recent": recent,
    }
