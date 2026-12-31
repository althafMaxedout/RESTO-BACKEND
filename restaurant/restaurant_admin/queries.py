from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, F, Q, Sum, Value, IntegerField, DecimalField, CharField
from django.db.models.functions import TruncDate
from django.utils import timezone

from ..models import Allocation, Order, Product, Round, Seat


def payment_days(restaurant_id, start, end):
    # Combine independent cash-flow and bill-closure facts in one query. Never
    # join every payment to every line of a bill. A paid order created outside
    # checkout can still have no allocations (legacy direct ORM imports).
    ledger = Allocation.objects.filter(
        collection__restaurant_id=restaurant_id, order__seat__table__restaurant_id=restaurant_id,
        collection__created_at__gte=start, collection__created_at__lt=end,
    ).order_by().values(day=TruncDate("collection__created_at"), tender_method=F("method")).annotate(
        amount=Sum("amount"), closed=Value(0, output_field=IntegerField()))
    orders = Order.objects.filter(seat__table__restaurant_id=restaurant_id, status="paid",
                                  closed_at__gte=start, closed_at__lt=end).order_by()
    legacy = orders.filter(payments__isnull=True).values(
        day=TruncDate("closed_at"), tender_method=F("payment_method")).annotate(
            amount=Sum("paid_amount"), closed=Value(0, output_field=IntegerField()))
    closures = orders.values(day=TruncDate("closed_at")).annotate(
        tender_method=Value("", output_field=CharField()),
        amount=Value(Decimal("0.00"), output_field=DecimalField(max_digits=16, decimal_places=2)),
        closed=Count("pk"))
    return ledger.union(legacy, closures, all=True)


def daily_sales(restaurant_id, day):
    start = timezone.make_aware(datetime.combine(day, time.min))
    rows = list(payment_days(restaurant_id, start, start + timedelta(days=1)))
    methods = {}
    for row in rows:
        if row["tender_method"]:
            methods[row["tender_method"]] = methods.get(row["tender_method"], Decimal(0)) + row["amount"]
    return {
        "date": day, "total": format(sum(methods.values()), ".2f"),
        "paid_orders": sum(row["closed"] for row in rows),
        "by_method": {k: format(v, ".2f") for k, v in methods.items()},
    }


def sales_history(restaurant_id, today):
    first = today - timedelta(days=13)
    start = timezone.make_aware(datetime.combine(first, time.min))
    rows = payment_days(restaurant_id, start, start + timedelta(days=14))
    by_date = {}
    for i in range(14):
        day = first + timedelta(days=i)
        by_date[day] = {"date": day, "total": Decimal("0.00"), "paid_orders": 0}
    for row in rows:
        by_date[row["day"]]["total"] += row["amount"]
        by_date[row["day"]]["paid_orders"] += row["closed"]
    return [dict(row, total=format(row["total"], ".2f")) for row in by_date.values()]


def open_totals(bills):
    # Compute one balance per bill before summing. Joining an allocation onto
    # every item would subtract the same amount more than once.
    balances = bills.annotate(gross=Sum(
        F("rounds__items__unit_price") * F("rounds__items__quantity"),
        filter=~Q(rounds__status=Round.Status.CANCELLED), default=Decimal("0.00")))
    return balances.aggregate(count=Count("pk"), amount=Sum(
        F("gross") - F("collected"), default=Decimal("0.00")))


def overview(restaurant_id, today):
    seats = Seat.objects.filter(table__restaurant_id=restaurant_id, table__active=True)
    products = Product.objects.filter(restaurant_id=restaurant_id, archived=False).aggregate(
        total=Count("pk"), available=Count("pk", filter=Q(available=True)),
    )
    bills = Order.objects.filter(seat__table__restaurant_id=restaurant_id, status=Order.Status.OPEN)
    totals = open_totals(bills)
    stages = (
        Round.objects.filter(order__in=bills)
        .exclude(status=Round.Status.CANCELLED)
        .order_by()
        .values("status")
        .annotate(count=Count("id"))
    )
    return {
        "sales": sales_history(restaurant_id, today),
        "open_orders": totals["count"],
        "outstanding": format(totals["amount"], ".2f"),
        "active_seats": seats.count(),
        "products": products,
        "rounds": {row["status"]: row["count"] for row in stages},
    }
