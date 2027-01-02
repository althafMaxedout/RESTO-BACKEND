import io
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APITestCase

from restaurant.models import DiningTable, Feedback, Order, OrderEvent, Product, Restaurant, Round, Seat, User


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class RestaurantTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.coords = {"latitude": "10.123456", "longitude": "76.500000"}
        self.shop = Restaurant.objects.create(name="Kitchen", address="Main St", radius_m=50, **self.coords)
        self.other = Restaurant.objects.create(name="Cafe", address="West St", radius_m=50, **self.coords)
        self.owner = User.objects.create_user("manager", restaurant=self.shop, role=User.Role.ADMIN)
        self.cashier = User.objects.create_user("till", restaurant=self.shop, role=User.Role.CASHIER)
        self.foreign = User.objects.create_user("other", restaurant=self.other, role=User.Role.ADMIN)
        self.table = DiningTable.objects.create(restaurant=self.shop, number=7, capacity=2)
        self.seat = Seat.objects.create(table=self.table, number=1)
        self.second = Seat.objects.create(table=self.table, number=2)
        self.food = Product.objects.create(restaurant=self.shop, category="Tea", name="Chai", price="12.50")
        self.visit = str(uuid4())
        self.guest = APIClient()
        self.client.force_authenticate(self.cashier)

    def test_cashier_bill_photo_uses_menu_but_price_stays_on_the_order(self):
        order = self.send()
        self.food.image_url = "https://example.org/tea.jpg"
        self.food.price = "18.00"
        self.food.save(update_fields=["image_url", "price"])
        bill = self.client.get(f"/api/orders/{order['id']}/").json()
        line = bill["rounds"][0]["items"][0]
        self.assertEqual(line["image_url"], self.food.image_url)
        self.assertEqual(line["line_total"], "25.00")
        self.assertNotIn("image_url", order["rounds"][0]["items"][0])

    def payload(self):
        return {
            **self.coords, "request_id": str(uuid4()), "note": "Less sugar",
            "items": [{"product_id": self.food.pk, "quantity": 2, "unit_price": "0.01"}],
        }

    def send(self, payload=None, seat=None, visit=None, status=201):
        url = f"/api/menu/{(seat or self.seat).code}/order/"
        response = self.guest.post(url, payload or self.payload(), format="json",
                                   HTTP_X_VISIT_ID=visit or self.visit)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def transition(self, order, state, index=0, expected=200):
        url = f"/api/orders/{order['id']}/rounds/{order['rounds'][index]['id']}/"
        response = self.client.patch(url, {"status": state}, format="json")
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def test_waiter_service_handoff_and_visit_bill(self):
        self.client.force_authenticate(self.owner)
        waiter_data = {"username": "server", "password": "StillRiver-56-Test", "email": "server@example.com"}
        created = self.client.post("/api/waiters/", waiter_data, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()["role"], "waiter")
        self.assertEqual(self.client.get("/api/cashiers/").json()["count"], 1)

        waiter = APIClient()
        login = waiter.post("/api/auth/login/", {
            "email": waiter_data["email"], "password": waiter_data["password"], "role": "waiter",
        }, format="json")
        self.assertEqual(login.status_code, 200, login.content)
        waiter.credentials(HTTP_AUTHORIZATION="Token " + login.json()["token"])
        self.assertEqual(waiter.get("/api/me/").json()["user"]["role"], "waiter")
        for path in ("orders/", "payments/", "register/", "waiters/"):
            self.assertEqual(waiter.get("/api/" + path).status_code, 403)

        order = self.send()
        bill_id = order["id"]
        round_id = order["rounds"][0]["id"]
        order_path = f"/api/waiter/orders/{bill_id}/"
        self.assertEqual(waiter.get("/api/waiter/orders/").json()["count"], 1)
        self.assertEqual(waiter.post(order_path + f"rounds/{round_id}/serve/").status_code, 409)
        self.assertEqual(waiter.post(order_path + "handoff/").status_code, 409)
        other_waiter = APIClient()
        other_waiter.force_authenticate(User.objects.create_user("other-waiter", role="waiter", restaurant=self.other))
        self.assertEqual(other_waiter.get("/api/waiter/orders/").json()["count"], 0)
        self.assertEqual(other_waiter.post(order_path + "handoff/").status_code, 404)

        self.client.force_authenticate(self.cashier)
        self.assertEqual(self.client.get("/api/waiter/orders/").status_code, 403)
        for status in ("accepted", "preparing", "ready"):
            self.transition(order, status)
        served = waiter.post(order_path + f"rounds/{round_id}/serve/")
        self.assertEqual(served.status_code, 200, served.content)
        self.assertEqual(served.json()["rounds"][0]["status"], "served")
        first = waiter.post(order_path + "handoff/")
        second = waiter.post(order_path + "handoff/")
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(second.json()["bill_requested_at"], first.json()["bill_requested_at"])
        self.assertEqual(OrderEvent.objects.filter(order_id=bill_id, action="bill_requested").count(), 1)

        self.assertEqual(self.client.get("/api/orders/?status=open&search=chai").json()["results"][0]["id"], bill_id)
        guest_path = f"/api/menu/{self.seat.code}/order/"
        bill = self.guest.get(guest_path, HTTP_X_VISIT_ID=self.visit).json()
        self.assertEqual(bill["bill_requested_at"], first.json()["bill_requested_at"])
        self.assertEqual(bill["rounds"][0]["items"][0]["line_total"], "25.00")
        self.assertEqual(bill["outstanding"], "25.00")
        self.assertEqual(self.guest.get(guest_path, HTTP_X_VISIT_ID=str(uuid4())).status_code, 404)

    def test_price_snapshots_retries_and_separate_seats(self):
        payload = self.payload()
        order = self.send(payload)
        self.assertEqual(order["total"], "25.00")
        self.assertNotIn("visit_hash", order)
        self.assertNotIn("request_id", order["rounds"][0])
        self.assertEqual(self.send(payload, status=200), order)
        self.send({**payload, "note": "Different"}, status=409)
        self.send(visit=str(uuid4()), status=409)
        second = self.send(seat=self.second, visit=str(uuid4()))
        self.assertNotEqual(order["id"], second["id"])
        self.cashier.can_add_products = True
        self.cashier.save(update_fields=["can_add_products"])
        res = self.client.patch(f"/api/products/{self.food.pk}/", {"price": "15.00"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        more = self.send()
        self.assertEqual(more["id"], order["id"])
        self.assertEqual(more["total"], "55.00")
        self.assertEqual(len(more["rounds"]), 2)
        seats = self.client.get(f"/api/tables/{self.table.pk}/").json()["seats"]
        self.assertEqual([s["open_order_id"] for s in seats], [order["id"], second["id"]])
        self.assertEqual([s["pending_rounds"] for s in seats], [2, 1])
        self.assertNotIn("code", seats[0])
        events = self.client.get("/api/events/").json()
        self.assertEqual([e["action"] for e in events["results"]], ["order_opened", "order_opened", "items_added"])
        self.assertEqual(self.client.get("/api/events/", {"after": events["next_after"]}).json()["results"], [])

    def test_status_payment_report_and_seat_release(self):
        order = self.send()
        self.transition(order, "served", expected=409)
        url = f"/api/orders/{order['id']}/payment/"
        payment = {"method": "cash", "amount": "25.00"}
        self.assertEqual(self.client.post(url, payment).status_code, 409)
        for state in ("accepted", "preparing", "ready", "served"):
            self.transition(order, state)
        more = self.send()
        self.assertEqual(self.client.post(url, payment).status_code, 409)
        self.transition(more, "cancelled", index=1)
        self.assertEqual(self.client.post(url, {**payment, "amount": "10.00"}).status_code, 409)
        for _ in range(2):
            result = self.client.post(url, payment)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["status"], "paid")
        self.assertEqual(OrderEvent.objects.filter(action="paid").count(), 1)
        self.assertEqual(Order.objects.get().closed_by, self.cashier)
        self.send(status=409)
        self.send(visit=str(uuid4()))
        self.assertEqual(self.client.get("/api/reports/sales/").status_code, 403)
        self.client.force_authenticate(self.owner)
        report = self.client.get("/api/reports/sales/").json()
        self.assertEqual(report["total"], "25.00")
        self.assertEqual(report["paid_orders"], 1)
        self.assertEqual(report["by_method"], {"cash": "25.00"})

    def test_wrong_restaurant_cannot_read_or_change_data(self):
        order = self.send()
        self.client.force_authenticate(self.foreign)
        for url in ("orders", "tables", "cashiers", "products"):
            self.assertEqual(self.client.get(f"/api/{url}/").json()["count"], 0)
        self.assertEqual(self.client.get("/api/events/").json()["results"], [])
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}/").status_code, 404)
        self.transition(order, "accepted", expected=404)
        self.assertEqual(self.client.patch(f"/api/products/{self.food.pk}/", {"price": "1"}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/tables/{self.table.pk}/qr/").status_code, 404)
        self.assertEqual(self.client.post(f"/api/orders/{order['id']}/payment/",
                                         {"method": "upi", "amount": "25"}).status_code, 404)
        self.assertEqual(self.client.patch(f"/api/cashiers/{self.cashier.pk}/",
                                          {"is_active": False}, format="json").status_code, 404)

    def test_private_bill_and_geofence(self):
        url = f"/api/menu/{self.seat.code}/"
        self.assertEqual(self.guest.get(url).json()["seat_number"], 1)
        self.assertEqual(self.guest.post(url, self.coords).json()[0]["name"], self.food.name)
        self.assertEqual(self.guest.post(url, {}).status_code, 400)
        self.assertEqual(self.guest.post(url, {**self.coords, "latitude": 11}).status_code, 403)
        self.send({**self.payload(), "longitude": 0}, status=403)
        self.send(visit="bad", status=400)
        self.assertEqual(Order.objects.count(), 0)
        order = self.send()
        self.assertEqual(self.guest.get(url + "order/", HTTP_X_VISIT_ID=str(uuid4())).status_code, 404)
        self.assertEqual(self.guest.get(url + "order/", HTTP_X_VISIT_ID=self.visit).json(), order)
        self.assertEqual(self.guest.get("/api/orders/").status_code, 401)
        self.send({**self.payload(), "longitude": 0}, status=403)
        self.shop.accepting_orders = False
        self.shop.save()
        self.send(status=409)
        self.assertEqual(Round.objects.count(), 1)

    def test_owner_can_disable_location_checks_for_their_restaurant(self):
        url = f"/api/menu/{self.seat.code}/"
        order_payload = {
            "request_id": str(uuid4()),
            "items": [{"product_id": self.food.pk, "quantity": 2}],
        }
        setting = {"requires_location": False}
        self.assertTrue(self.guest.get(url).json()["requires_location"])
        self.send(order_payload, status=400)
        self.assertEqual(self.client.patch("/api/restaurant/", setting, format="json").status_code, 403)

        self.client.force_authenticate(self.owner)
        saved = self.client.patch("/api/restaurant/", setting, format="json")
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertFalse(self.guest.get(url).json()["requires_location"])
        self.other.refresh_from_db()
        self.assertTrue(self.other.requires_location)

        products = self.guest.post(url, {}, format="json")
        self.assertEqual(products.status_code, 200, products.content)
        self.assertEqual([product["id"] for product in products.json()], [self.food.pk])
        first = self.send(order_payload)
        second = self.send({**order_payload, "request_id": str(uuid4())})
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(second["rounds"]), 2)
        self.client.force_authenticate(self.cashier)
        bill = self.client.get(f"/api/orders/{first['id']}/")
        self.assertEqual(bill.json()["total"], "50.00")

        self.shop.accepting_orders = False
        self.shop.save(update_fields=["accepting_orders"])
        self.assertEqual(self.guest.post(url, {}, format="json").status_code, 409)
        self.send({**order_payload, "request_id": str(uuid4())}, status=409)

    def test_feedback_is_private_and_independent_per_visit_and_seat(self):
        url = f"/api/menu/{self.seat.code}/feedback/"
        data = {"rating": 4, "comment": "  Great chai  ", "seat": self.second.pk}
        first = self.guest.post(url, data, format="json", HTTP_X_VISIT_ID=self.visit)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.data["comment"], "Great chai")
        self.assertEqual(first.data["seat_number"], 1)
        self.assertNotIn("visit_hash", first.data)
        other = self.guest.post(url, {"rating": 3}, format="json", HTTP_X_VISIT_ID=str(uuid4()))
        self.assertEqual(other.status_code, 201)
        update = self.guest.post(url, {"rating": 5}, format="json", HTTP_X_VISIT_ID=self.visit)
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.data["id"], first.data["id"])
        self.assertEqual(update.data["comment"], "")
        second = self.guest.post(f"/api/menu/{self.second.code}/feedback/", data,
                                 format="json", HTTP_X_VISIT_ID=self.visit)
        self.assertEqual(second.status_code, 201)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.guest.get(url).status_code, 405)
        self.assertEqual(self.guest.get("/api/feedback/").status_code, 401)
        self.assertEqual(self.client.get("/api/feedback/").status_code, 403)
        self.client.force_authenticate(self.foreign)
        self.assertEqual(self.client.get("/api/feedback/").data["count"], 0)
        self.client.force_authenticate(self.owner)
        entries = self.client.get("/api/feedback/").data["results"]
        self.assertCountEqual([(entry["seat_number"], entry["rating"]) for entry in entries],
                              [(1, 5), (1, 3), (2, 4)])
        self.assertNotIn("visit_hash", entries[0])

    def test_feedback_requires_a_valid_seat_visit_and_rating(self):
        url = f"/api/menu/{self.seat.code}/feedback/"
        self.assertEqual(self.guest.post(url, {"rating": 4}).status_code, 400)
        for data in ({}, {"rating": 0}, {"rating": 6}, {"rating": 3.5},
                     {"rating": 5, "comment": "x" * 501}):
            with self.subTest(data=data):
                result = self.guest.post(url, data, format="json", HTTP_X_VISIT_ID=self.visit)
                self.assertEqual(result.status_code, 400)
        self.table.active = False
        self.table.save()
        result = self.guest.post(url, {"rating": 4}, format="json", HTTP_X_VISIT_ID=self.visit)
        self.assertEqual(result.status_code, 404)
        self.assertFalse(Feedback.objects.exists())

    def test_invalid_items_do_not_leave_partial_orders(self):
        outside = Product.objects.create(restaurant=self.other, name="Bread", category="Snacks", price="12")
        for items in ([], [{"quantity": 0, "product_id": self.food.pk}],
                      self.payload()["items"] * 2,
                      self.payload()["items"] + [{"quantity": 1, "product_id": outside.pk}]):
            self.send({**self.payload(), "items": items}, status=400)
        self.food.available = False
        self.food.save()
        self.send(status=400)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderEvent.objects.count(), 0)

    def test_admin_manages_seats_and_rotates_code(self):
        data = {"number": 9, "capacity": 6}
        self.assertEqual(self.client.post("/api/tables/", data).status_code, 403)
        qr = f"/api/tables/{self.table.pk}/qr/"
        self.assertEqual(self.client.get(qr).status_code, 403)
        self.client.force_authenticate(self.owner)
        result = self.client.post("/api/tables/", data)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(len(result.json()["seats"]), 6)
        self.assertEqual(self.client.post("/api/tables/", data).status_code, 409)
        self.assertTrue(self.client.get(qr).content.startswith(b"\x89PNG"))
        order = self.send()
        self.assertEqual(self.client.post(qr).status_code, 409)
        table = f"/api/tables/{self.table.pk}/"
        self.assertEqual(self.client.patch(table, {"active": False}, format="json").status_code, 409)
        self.assertEqual(self.transition(order, "cancelled")["status"], "cancelled")
        self.assertEqual(self.client.post(qr).status_code, 204)
        self.send(status=404)
        self.seat.refresh_from_db()
        self.assertEqual(self.client.patch(table, {"active": False}, format="json").status_code, 200)
        self.send(status=404)

    def test_account_permissions_token_and_revocation(self):
        self.assertEqual(self.client.get("/api/cashiers/").status_code, 403)
        self.assertEqual(self.client.patch("/api/restaurant/", {"name": "Stock"}).status_code, 403)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.patch("/api/restaurant/", {"radius_m": 0}).status_code, 400)
        self.assertEqual(self.client.patch("/api/restaurant/", {"radius_m": 20}).status_code, 200)
        login = {"username": "second-cashier", "password": str(uuid4())}
        created = self.client.post("/api/cashiers/", {**login, "role": "admin", "is_superuser": True})
        self.assertEqual(created.status_code, 201, created.content)
        self.assertNotIn("password", created.json())
        self.assertTrue(created.json()["is_active"])
        self.assertEqual(created.json()["role"], User.Role.CASHIER)
        url = "/api/auth/login/"
        session = self.guest.post(url, login).json()
        header = "Token " + session["token"]
        self.guest.credentials(HTTP_AUTHORIZATION=header)
        self.assertEqual(self.guest.get("/api/me/").status_code, 200)
        self.assertEqual(self.guest.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(self.guest.get("/api/me/").status_code, 401)
        session = self.guest.post(url, login).json()
        self.guest.credentials(HTTP_AUTHORIZATION="Token " + session["token"])
        Token.objects.filter(key=session["token"]).update(created=timezone.now() - timedelta(hours=15))
        self.assertEqual(self.guest.get("/api/me/").status_code, 401)
        session = self.guest.post(url, login).json()
        self.guest.credentials(HTTP_AUTHORIZATION="Token " + session["token"])
        self.client.patch(f"/api/cashiers/{created.json()['id']}/", {"is_active": False}, format="json")
        self.assertEqual(self.guest.get("/api/me/").status_code, 401)
        self.assertEqual(self.guest.post(url, login).status_code, 403)

    def test_interactive_setup_provisions_real_owner(self):
        password = str(uuid4())
        inputs = ["Bistro", "Market", "10.1", "76.1", "20", "new-owner"]
        with patch("builtins.input", side_effect=inputs), patch(
            "restaurant.management.commands.create_restaurant.getpass", return_value=password
        ):
            call_command("create_restaurant", stdout=io.StringIO())
        owner = User.objects.get(username="new-owner")
        self.assertTrue(owner.check_password(password))
        self.assertEqual(owner.role, User.Role.ADMIN)
        self.assertFalse(owner.is_staff)
        self.assertEqual(owner.restaurant.name, "Bistro")
