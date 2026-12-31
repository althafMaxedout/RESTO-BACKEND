"""Query budgets and cross-restaurant invariants for the cashier's busiest paths."""
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from restaurant.cashier.queries import EVENT_PAGE_SIZE
from restaurant.customer.services import submit
from restaurant.models import (
    DiningTable, LineItem, Order, OrderEvent, Product, Restaurant, Round, Seat, User,
)


class CashierReadTests(APITestCase):
    def setUp(self):
        self.shop = Restaurant.objects.create(
            name="Kitchen", address="Market", latitude=10, longitude=76, radius_m=35,
        )
        self.owner = User.objects.create_user("owner", restaurant=self.shop, role=User.Role.ADMIN)
        self.client.force_authenticate(self.owner)
        self.table = DiningTable.objects.create(restaurant=self.shop, number=5, capacity=2)
        self.seat = Seat.objects.create(table=self.table, number=1)
        self.second = Seat.objects.create(table=self.table, number=2)
        self.product = Product.objects.create(
            restaurant=self.shop, name="Tea", category="Drinks", price=Decimal("5.50"),
        )

    def bill(self, rounds):
        order = Order.objects.create(seat=self.seat, visit_hash=uuid4().hex)
        batches = Round.objects.bulk_create([
            Round(order=order, request_id=uuid4(), status=Round.Status.SERVED)
            for _ in range(rounds)
        ])
        LineItem.objects.bulk_create([
            LineItem(batch=batch, product=self.product, name=self.product.name,
                     unit_price=self.product.price, quantity=2)
            for batch in batches
        ])
        return order

    @timezone.override("Asia/Kolkata")
    def test_overview_counts_live_rounds_and_local_sales_for_one_restaurant(self):
        today = timezone.localdate()
        midnight = timezone.make_aware(datetime.combine(today, datetime.min.time()))
        order = self.bill(3)
        order.rounds.filter(pk=order.rounds.first().pk).update(status=Round.Status.CANCELLED)
        order.rounds.filter(pk=order.rounds.last().pk).update(status=Round.Status.READY)
        Product.objects.create(restaurant=self.shop, name="Hidden", category="Tea", price=10, available=False)
        other = Restaurant.objects.create(name="Other", address="Road", latitude=10, longitude=76, radius_m=20)
        table = DiningTable.objects.create(restaurant=other, number=1, capacity=1)
        foreign_seat = Seat.objects.create(table=table, number=1)
        Order.objects.create(seat=foreign_seat, visit_hash=uuid4().hex)
        for seat, closed_at in [
            (self.seat, midnight), (self.second, midnight - timedelta(seconds=1)),
            (self.second, midnight - timedelta(days=14)), (foreign_seat, midnight),
        ]:
            Order.objects.create(
                seat=seat, visit_hash=uuid4().hex, status=Order.Status.PAID,
                closed_at=closed_at, payment_method=Order.Method.CASH, paid_amount=Decimal("12.35"),
            )

        with self.assertNumQueries(5):
            response = self.client.get("/api/reports/overview/")
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["active_seats"], 2)
        self.assertEqual(data["products"], {"total": 2, "available": 1})
        self.assertEqual(data["rounds"], {"ready": 1, "served": 1})
        self.assertEqual(data["open_orders"], 1)
        self.assertEqual(data["outstanding"], "22.00")
        self.assertEqual(len(data["sales"]), 14)
        self.assertEqual(data["sales"][-1], {"date": today.isoformat(), "total": "12.35", "paid_orders": 1})
        self.assertEqual(data["sales"][-2]["total"], "12.35")
        self.assertEqual(sum(day["paid_orders"] for day in data["sales"]), 2)

    def test_empty_overview_and_cashier_permissions(self):
        url = "/api/reports/overview/"
        data = self.client.get(url).json()
        self.assertEqual(data["open_orders"], 0)
        self.assertEqual(data["outstanding"], "0.00")
        self.assertEqual(data["rounds"], {})
        cashier = User.objects.create_user("till", restaurant=self.shop, role=User.Role.CASHIER)
        self.client.force_authenticate(cashier)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_payment_reads_do_not_grow_with_round_count(self):
        reads = []
        for size in (1, 20):
            order = self.bill(size)
            with CaptureQueriesContext(connection) as captured:
                response = self.client.post(
                    f"/api/orders/{order.pk}/payment/",
                    {"method": "cash", "amount": str(11 * size)}, format="json",
                )
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["total"], f"{11 * size}.00")
            self.assertEqual(len(response.json()["rounds"]), size)
            reads.append(sum(q["sql"].lstrip().startswith("SELECT") for q in captured))
        self.assertEqual(reads[0], reads[1])
        self.assertLessEqual(reads[1], 4)

    def test_only_active_seats_contribute_to_pending_counts(self):
        old = self.bill(10)
        old.status = Order.Status.CANCELLED
        old.save()
        old.rounds.update(status=Round.Status.CANCELLED)
        current = self.bill(3)
        current.rounds.filter(pk=current.rounds.first().pk).update(status=Round.Status.SUBMITTED)
        with self.assertNumQueries(2):
            seats = self.client.get(f"/api/tables/{self.table.pk}/").json()["seats"]
        self.assertEqual([(s["open_order_id"], s["pending_rounds"]) for s in seats],
                         [(current.pk, 1), (None, 0)])

    def test_cursor_resumes_without_duplicates_with_interleaved_restaurants(self):
        other = Restaurant.objects.create(
            name="Cafe", address="Road", latitude=10, longitude=76, radius_m=20,
        )
        table = DiningTable.objects.create(restaurant=other, number=5, capacity=1)
        foreign = Order.objects.create(seat=Seat.objects.create(table=table, number=1),
                                       visit_hash=uuid4().hex)
        own = self.bill(1)
        events = []
        for _ in range(EVENT_PAGE_SIZE + 1):
            events.append(OrderEvent(restaurant=self.shop, order=own, action="items_added"))
            events.append(OrderEvent(restaurant=other, order=foreign, action="items_added"))
        OrderEvent.objects.bulk_create(events)
        # A bad stream key must never expose a foreign order.
        OrderEvent.objects.create(restaurant=self.shop, order=foreign, action="items_added")
        with self.assertNumQueries(1):
            first = self.client.get("/api/events/").json()
        self.assertTrue(first["has_more"])
        self.assertEqual(len(first["results"]), EVENT_PAGE_SIZE)
        second = self.client.get("/api/events/", {"after": first["next_after"]}).json()
        self.assertFalse(second["has_more"])
        ids = [row["id"] for row in first["results"] + second["results"]]
        self.assertEqual(ids, [event.pk for event in events[::2]])
        self.assertEqual(second["next_after"], ids[-1])

    @timezone.override("Asia/Kolkata")
    def test_report_uses_local_midnight_and_excludes_next_day(self):
        start = timezone.make_aware(datetime(2026, 12, 10))
        for moment in [start - timedelta(microseconds=1), start,
                       start + timedelta(days=1, microseconds=-1), start + timedelta(days=1)]:
            Order.objects.create(
                seat=self.seat, visit_hash=uuid4().hex, status=Order.Status.PAID,
                closed_at=moment, payment_method=Order.Method.UPI, paid_amount=Decimal("12.35"),
            )
        with self.assertNumQueries(1):
            report = self.client.get("/api/reports/sales/?date=2026-12-10").json()
        self.assertEqual(report["paid_orders"], 2)
        self.assertEqual(report["total"], "24.70")

    def test_event_failure_rolls_back_both_bill_and_round(self):
        data = {
            "latitude": 10, "longitude": 76, "request_id": uuid4(), "note": "",
            "items": [{"product_id": self.product.pk, "quantity": 1}],
        }
        with patch("restaurant.services.record_event", side_effect=RuntimeError("write failed")):
            with self.assertRaises(RuntimeError):
                submit(self.seat.code, str(uuid4()), data)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(Round.objects.exists())
        self.assertFalse(LineItem.objects.exists())
