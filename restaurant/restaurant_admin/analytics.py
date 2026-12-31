from collections import Counter
from datetime import datetime, time, timedelta

from django.db.models import Count, Sum
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from ..access import IsOwner
from ..models import Allocation, DiningTable, LineItem, Order, OrderEvent
from ..scheduling import in_stock, local_now, shown
from .catalog import menu_queryset
from .queries import open_totals


class Range(serializers.Serializer):
    period = serializers.ChoiceField(default="today", choices=[
        "today", "yesterday", "7", "30", "week", "last_week", "month", "last_month", "custom",
    ])
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)
    method = serializers.ChoiceField(choices=Order.Method.choices, required=False)
    cashier = serializers.CharField(required=False, max_length=150)
    product = serializers.CharField(required=False, max_length=120)
    category = serializers.CharField(required=False, max_length=80)

    def dates(self, today):
        params = self.validated_data
        week = today - timedelta(days=today.weekday())
        month = today.replace(day=1)
        last = month - timedelta(days=1)
        start, end = {
            "yesterday": (today - timedelta(days=1),) * 2,
            "7": (today - timedelta(days=6), today), "30": (today - timedelta(days=29), today),
            "week": (week, today), "last_week": (week - timedelta(days=7), week - timedelta(days=1)),
            "month": (month, today), "last_month": (last.replace(day=1), last),
            "custom": (params.get("start"), params.get("end")),
        }.get(params["period"], (today, today))
        if not start or not end or not 1 < start.year <= end.year < 9999 or not 0 <= (end-start).days < 366:
            raise serializers.ValidationError("Choose a date range of up to 366 days.")
        return start, end


def money(n):
    return format(n, ".2f")


def breakdown(counter):
    return [{"label": k, "amount": money(v)} for k, v in counter.most_common()]


def analytics(shop, query):
    now = local_now(shop)
    start, end = query.dates(now.date())
    filters = query.validated_data
    lower = datetime.combine(start, time.min, tzinfo=now.tzinfo)
    upper = datetime.combine(end + timedelta(days=1), time.min, tzinfo=now.tzinfo)
    orders = Order.objects.filter(seat__table__restaurant=shop)
    paid = orders.filter(status="paid", closed_at__gte=lower, closed_at__lt=upper)
    opened = orders.filter(opened_at__gte=lower, opened_at__lt=upper)
    ledger = Allocation.objects.filter(collection__restaurant=shop, order__in=orders,
                                       collection__created_at__gte=lower, collection__created_at__lt=upper)
    if "method" in filters:
        ledger = ledger.filter(method=filters["method"])
    if "cashier" in filters:
        ledger = ledger.filter(collection__actor__username__icontains=filters["cashier"])
    methods, staff, by_day, hours, counts = (Counter() for _ in range(5))
    for amount, method, actor, at in ledger.values_list(
            "amount", "method", "collection__actor__username", "collection__created_at").iterator():
        methods[method] += amount
        staff[actor or "Unassigned"] += amount
        by_day[at.astimezone(now.tzinfo).date()] += amount
    for at in opened.values_list("opened_at", flat=True).iterator():
        local = at.astimezone(now.tzinfo)
        hours[local.strftime("%H:00")] += 1
        counts[local.date()] += 1
    lines = LineItem.objects.filter(batch__order__in=paid).exclude(batch__status="cancelled")
    if "product" in filters:
        lines = lines.filter(name__icontains=filters["product"])
    if "category" in filters:
        lines = lines.filter(category__icontains=filters["category"])
    products, categories = Counter(), Counter()
    for row in lines.values("name", "variant_name", "category", "addons", "quantity", "unit_price").iterator():
        label = row["name"] + (" · " + row["variant_name"] if row["variant_name"] else "")
        for option in row["addons"]:
            label += f' + {option["quantity"]} × {option["name"]}'
        amount = row["quantity"] * row["unit_price"]
        products[label] += amount
        categories[row["category"] or "Uncategorized"] += amount
    completed = paid.aggregate(gross=Sum("paid_amount", default=0), count=Count("pk"))
    busy = orders.filter(status="open")
    tables = DiningTable.objects.filter(restaurant=shop, active=True)
    occupied = tables.filter(seats__orders__status="open").distinct().count()
    sold = [p.name for p in menu_queryset(shop).filter(archived=False, visible=True)
            if shown(p, now) and not in_stock(p)]
    dates = [start + timedelta(days=i) for i in range((end-start).days+1)]
    return {
        "outstanding": money(open_totals(busy)["amount"]),
        "start": start, "end": end, "timezone": shop.time_zone, "currency": shop.currency,
        "collected": money(sum(methods.values())), "completed": completed["count"],
        "gross": money(completed["gross"]),
        "average": money(completed["gross"] / completed["count"]) if completed["count"] else None,
        "opened": sum(counts.values()),
        "cancelled": orders.filter(status="cancelled", closed_at__gte=lower, closed_at__lt=upper).count(),
        "payment_methods": Order.Method.values,
        "methods": breakdown(methods), "cashiers": breakdown(staff), "products": breakdown(products),
        "categories": breakdown(categories), "hours": dict(sorted(hours.items())),
        "days": [{"date": day, "total": money(by_day[day]), "orders": counts[day]} for day in dates],
        "occupied": occupied, "available": tables.filter(state="available").count() - occupied,
        "awaiting": busy.exclude(rounds__status__in=["accepted", "submitted", "preparing", "ready"]).count(),
        "sold_out": sold,
        "activity": list(OrderEvent.objects.filter(restaurant=shop, order__in=orders).order_by("-id").values(
            "id", "action", "order_id", "created_at")[:6]),
    }


class Analytics(APIView):
    permission_classes = [IsOwner]

    @extend_schema(parameters=[Range], responses=OpenApiTypes.OBJECT)
    def get(self, request):
        query = Range(data=request.query_params)
        query.is_valid(raise_exception=True)
        return Response(analytics(request.user.restaurant, query), headers={"Cache-Control": "no-store"})
