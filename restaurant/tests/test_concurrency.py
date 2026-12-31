from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from uuid import uuid4

from django.db import connection, connections
from django.test import TransactionTestCase

from restaurant.models import DiningTable, Order, OrderEvent, Product, Restaurant, Round, Seat
from restaurant.customer.services import submit
from restaurant.services import Conflict


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
class ConcurrentVisits(TransactionTestCase):
    def setUp(self):
        restaurant = Restaurant.objects.create(
            name="Test", address="Test", radius_m=40, latitude=10, longitude=76,
        )
        table = DiningTable.objects.create(restaurant=restaurant, number=1, capacity=1)
        self.code = Seat.objects.create(table=table, number=1).code
        product = Product.objects.create(restaurant=restaurant, name="Coffee", price="60", category="Drinks")
        self.data = {
            "request_id": uuid4(), "latitude": 10, "longitude": 76, "note": "",
            "items": [{"product_id": product.id, "quantity": 1}],
        }

    def race(self, visits):
        gate = Barrier(2, timeout=15)

        def send(visit):
            try:
                gate.wait()
                _, created = submit(self.code, visit, self.data)
                return "created" if created else "replay"
            except Conflict:
                return "occupied"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(send, visits))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Round.objects.count(), 1)
        self.assertEqual(OrderEvent.objects.count(), 1)
        return results

    def test_two_customers_claiming_one_seat(self):
        self.assertCountEqual(self.race([str(uuid4()), str(uuid4())]), ["created", "occupied"])

    def test_same_request_arrives_twice(self):
        self.assertCountEqual(self.race([str(uuid4())] * 2), ["created", "replay"])
