"""Exercise row locking on PostgreSQL and IMMEDIATE transactions on file SQLite."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from django.db import connection, connections
from django.test import TransactionTestCase

from restaurant.cashier.billing import collect
from restaurant.customer.services import submit
from restaurant.models import Allocation, DiningTable, Order, Product, Restaurant, Seat, User
from restaurant.services import Conflict


class PaymentRaceTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor == "sqlite" and connection.is_in_memory_db():
            self.skipTest("Concurrent SQLite tests need a file-backed test database.")
        shop = Restaurant.objects.create(name="Cafe", address="Road", latitude=1, longitude=1,
                                         requires_location=False, radius_m=50)
        table = DiningTable.objects.create(number=1, capacity=1, restaurant=shop)
        self.seat = Seat.objects.create(table=table, number=1)
        self.user = User.objects.create_user("staff", role="cashier", restaurant=shop)
        product = Product.objects.create(restaurant=shop, name="Tea", price="12.50", category="Drinks",
                                         track_quantity=True, quantity=2)
        self.data = dict(request_id=uuid4(), note="", items=[dict(product_id=product.pk, quantity=1)])

    def race(self, operation, ids):
        barrier = Barrier(2, timeout=15)

        def run(key):
            try:
                barrier.wait()
                operation(key)
                return "ok"
            except Conflict:
                return "conflict"
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            return sorted(pool.map(run, ids))

    def test_simultaneous_payment(self):
        pk, _ = submit(self.seat.code, str(uuid4()), self.data)
        order = Order.objects.get(pk=pk)
        order.rounds.update(status="served")
        amount = Decimal("6.25")

        def tender(key):
            collect(self.user, key, [dict(order_id=pk, outstanding=Decimal("12.50"), amount=amount)],
                    [dict(method="cash", amount=amount)])

        self.assertEqual(self.race(tender, [uuid4(), uuid4()]), ["conflict", "ok"])
        self.assertEqual(Allocation.objects.get().amount, amount)
        order.refresh_from_db()
        self.assertEqual(order.collected, amount)

    def test_simultaneous_retry(self):
        visit = str(uuid4())
        self.assertEqual(self.race(lambda key: submit(self.seat.code, key, self.data), [visit, visit]), ["ok", "ok"])
        self.assertEqual(Product.objects.get().quantity, 1)
        self.assertEqual(Order.objects.get().rounds.count(), 1)
