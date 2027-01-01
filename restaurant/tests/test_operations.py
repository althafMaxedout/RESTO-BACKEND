from datetime import datetime, timedelta
from decimal import Decimal
from importlib import import_module
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from PIL import Image
import qrcode
from rest_framework.test import APITestCase, APIClient

from restaurant.models import (
    Allocation, BillRefund, Category, Collection, DiningTable, Order, OrderEvent, Product, Restaurant, Seat, User,
)
from restaurant.customer.pricing import ProductChoices
from restaurant.scheduling import open_hours


class OperationsTests(APITestCase):
    def setUp(self):
        self.shop = Restaurant.objects.create(name="Kitchen", address="Market", latitude=0, longitude=0,
                                              radius_m=50, requires_location=False)
        self.owner = User.objects.create_user("manager", role="admin", restaurant=self.shop)
        self.cashier = User.objects.create_user("cashier", role="cashier", restaurant=self.shop)
        other = Restaurant.objects.create(name="Other", address="Market", latitude=0, longitude=0, radius_m=50)
        self.other = User.objects.create_user("other", role="admin", restaurant=other)
        self.client.force_authenticate(self.owner)
        self.guest = APIClient()
        self.visit = str(uuid4())
        self.table = self.post("tables/", {"number": 1, "capacity": 2}, 201)
        self.seat, self.second = Seat.objects.filter(table_id=self.table["id"])
        self.category = self.post("categories/", {"name": "Breakfast"}, 201)
        self.group = self.post("addon-groups/", {
            "name": "Extras", "required": True, "allow_quantity": True,
            "options": [{"name": "Jam", "price": "1.05"}]}, 201)
        self.product = self.post("products/", {
            "name": "Toast", "category_id": self.category["id"], "price": "5.00",
            "cost": "2.00", "track_quantity": True, "quantity": 10,
            "group_ids": [self.group["id"]],
            "variants": [{"name": "Large", "price": "9.50", "quantity": 8},
                         {"name": "Small", "price": "3.50"}]}, 201)
        self.selection = {
            "product_id": self.product["id"], "quantity": 2, "variant_id": self.product["variants"][0]["id"],
            "addons": [{"id": self.group["options"][0]["id"], "quantity": 2}], "unit_price": "0.01",
        }

    def post(self, path, data, expected=200):
        result = self.client.post("/api/" + path, data, format="json")
        self.assertEqual(result.status_code, expected, result.content)
        return result.json() if result.content else None

    def patch(self, path, data, expected=200):
        result = self.client.patch("/api/" + path, data, format="json")
        self.assertEqual(result.status_code, expected, result.content)
        return result.json()

    def send(self, seat=None, expected=201, request=None, items=None):
        seat = seat or self.seat
        response = self.guest.post(f"/api/menu/{seat.code}/order/",
                                   {"request_id": request or str(uuid4()), "items": items or [self.selection]},
                                   HTTP_X_VISIT_ID=self.visit, format="json")
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def test_record_full_refund_and_include_cancelled_bills_in_history(self):
        bill = self.served(self.seat)
        cancelled = self.send(self.second)
        round_id = cancelled["rounds"][0]["id"]
        self.patch(f'orders/{cancelled["id"]}/rounds/{round_id}/', {"status": "cancelled", "reason": "Duplicate order"})
        self.post("collections/", {
            "request_id": str(uuid4()),
            "bills": [{"order_id": bill["id"], "outstanding": "23.20", "amount": "23.20"}],
            "payments": [
                {"method": "cash", "amount": "10.00", "cash_received": "20.00"},
                {"method": "upi", "amount": "13.20", "reference": "payment-42"},
            ],
        })
        account = f"cashiers/{self.cashier.pk}/"
        path = f'orders/{bill["id"]}/refund/'
        request = {"reason": "Guest requested return", "reference": "return-42", "confirmed": True}
        self.client.force_authenticate(self.cashier)
        self.post(path, request, 403)
        self.client.force_authenticate(self.other)
        self.post(path, request, 404)
        self.client.force_authenticate(self.owner)
        self.patch(account, {"can_refund": True})
        self.cashier.refresh_from_db()
        self.client.force_authenticate(self.cashier)
        self.assertTrue(self.client.get("/api/register/").json()["permissions"]["refund"])
        self.post(path, dict(request, confirmed=False), 400)
        self.post(f'orders/{cancelled["id"]}/refund/', request, 409)

        initial = self.client.get(f'/api/orders/{bill["id"]}/').json()
        self.assertEqual(initial["refund_quote"]["amount"], "23.20")
        self.assertIsNone(initial["refund"])
        refund = self.post(path, request)["refund"]
        self.assertEqual(refund["amount"], "23.20")
        self.assertEqual(refund["methods"], [
            {"method": "cash", "amount": "10.00"}, {"method": "upi", "amount": "13.20"},
        ])
        self.assertEqual(refund["operator"], self.cashier.username)
        self.assertEqual(refund["reference"], "RETURN-42")
        self.assertEqual(self.post(path, request)["refund"]["id"], refund["id"])
        self.post(path, dict(request, reason="Different refund"), 409)
        self.assertEqual(BillRefund.objects.count(), 1)
        self.assertEqual(Allocation.objects.filter(order_id=bill["id"]).count(), 2)
        self.assertEqual(OrderEvent.objects.filter(order_id=bill["id"], action="refunded").count(), 1)
        self.assertEqual(Order.objects.get(pk=bill["id"]).status, Order.Status.PAID)

        def history(kind):
            return self.client.get(f"/api/orders/?history={kind}").json()["results"]

        self.assertEqual({row["id"] for row in history("all")}, {bill["id"], cancelled["id"]})
        self.assertEqual(history("paid"), [])
        self.assertEqual([row["id"] for row in history("refunded")], [bill["id"]])
        self.assertEqual([row["id"] for row in history("cancelled")], [cancelled["id"]])
        self.assertEqual(self.client.get("/api/orders/?status=paid").json()["count"], 1)
        self.assertEqual(self.post(f'orders/{bill["id"]}/receipt/', {})["bill"]["refund"]["id"], refund["id"])

    def test_register_tools_are_independent_and_scoped(self):
        account = f"cashiers/{self.cashier.pk}/"
        order = self.send()
        items = f'orders/{order["id"]}/items/'
        menu = {"name": "New product", "price": "2.00", "category": "Breakfast"}
        self.client.force_authenticate(self.other)
        self.patch(account, {"can_add_products": True}, 404)
        self.assertEqual(self.client.get("/api/" + items).status_code, 404)
        self.client.force_authenticate(self.owner)
        self.patch(account, {"can_view_tables": False, "can_transfer": True})
        self.cashier.refresh_from_db()
        self.client.force_authenticate(self.cashier)
        permissions = self.client.get("/api/register/").json()["permissions"]
        for key in ("view_tables", "transfer", "add_products", "add_items"):
            self.assertFalse(permissions[key])
        for path in ["tables/", f"tables/{self.seat.table_id}/", items]:
            self.assertEqual(self.client.get("/api/" + path).status_code, 403)
        self.post(f'orders/{order["id"]}/transfer/', {"seat_id": self.second.pk}, 403)
        self.post("products/", menu, 403)
        self.patch(f'products/{self.product["id"]}/', {"price": "0.05"}, 403)
        self.patch(account, {"can_add_items": True}, 403)
        self.assertEqual(self.client.get("/api/orders/").json()["count"], 1)
        self.client.force_authenticate(self.owner)
        self.patch(account, {"can_add_products": True, "can_view_tables": True})
        self.cashier.refresh_from_db()
        self.client.force_authenticate(self.cashier)
        self.post("products/", menu, 201)
        self.post(items, {}, 403)
        self.assertEqual(self.client.get("/api/tables/").status_code, 200)

    def test_cashier_round_uses_existing_bill_prices_stock_and_request_id(self):
        order = self.served(self.seat)
        path = f'orders/{order["id"]}/items/'
        self.patch(f"cashiers/{self.cashier.pk}/", {"can_add_items": True, "can_view_tables": False})
        self.cashier.refresh_from_db()
        self.client.force_authenticate(self.cashier)
        self.post("products/", {}, 403)
        menu = self.client.get("/api/" + path).json()
        self.assertEqual([item["id"] for item in menu], [self.product["id"]])
        selection = {**self.selection, "expected_price": "11.60"}
        payload = {"request_id": str(uuid4()), "last_round": order["rounds"][0]["id"], "items": [selection]}
        self.post(path, {**payload, "items": [{**selection, "expected_price": "0.01"}]}, 409)
        self.post(path, {**payload, "items": [{**selection, "quantity": 9}]}, 400)
        self.post(path, payload, 204)
        self.post(path, payload, 204)
        self.post(path, {**payload, "items": [{**selection, "quantity": 1}]}, 409)
        self.post(path, {**payload, "request_id": str(uuid4())}, 409)
        self.assertEqual(Product.objects.get(pk=self.product["id"]).quantity, 6)
        bill = self.client.get(f'/api/orders/{order["id"]}/').json()
        self.assertEqual(len(bill["rounds"]), 2)
        self.assertEqual(bill["rounds"][-1]["status"], "accepted")
        self.assertEqual(bill["total"], "46.40")
        self.assertEqual(bill["events"][-1]["actor_id"], self.cashier.pk)
        self.post(f'orders/{order["id"]}/payment/', {"method":"cash", "amount":"46.40"}, 409)

    def served(self, seat):
        order = self.send(seat)
        path = f'orders/{order["id"]}/rounds/{order["rounds"][0]["id"]}/'
        for stage in ("accepted", "preparing", "ready", "served"):
            self.patch(path, {"status": stage})
        return order

    @override_settings(PRODUCTION=False, MENU_BASE_URL="", ALLOWED_HOSTS=["127.0.0.1", "localhost", "api.example"])
    def test_one_qr_per_table_opens_seat_selection(self):
        table = self.seat.table
        with patch("qrcode.make", wraps=qrcode.make) as make:
            response = self.client.get(f"/api/tables/{table.pk}/qr/", HTTP_HOST="127.0.0.1:8000", HTTP_ACCEPT="image/png")
            self.assertEqual(response.status_code, 200)
            make.assert_called_once_with(f"http://127.0.0.1:5173/?code={table.qr_code}")
        self.assertEqual(self.client.get(f"/api/seats/{self.seat.pk}/qr/", HTTP_HOST="localhost").status_code, 404)
        menu = self.guest.get(f"/api/menu/{table.qr_code}/", HTTP_HOST="localhost").json()
        self.assertEqual([s["code"] for s in menu["seats"]], [str(self.seat.code), str(self.second.code)])

    @override_settings(PRODUCTION=False, MENU_BASE_URL="", ALLOWED_HOSTS=["localhost", "api.example"])
    def test_qr_respects_explicit_origin_and_limits_local_default_to_development(self):
        path = f"/api/tables/{self.seat.table_id}/qr/"
        with patch("qrcode.make", wraps=qrcode.make) as make:
            with self.settings(MENU_BASE_URL="https://menu.example"):
                self.client.get(path, HTTP_HOST="localhost:8000")
                make.assert_called_with(f"https://menu.example/?code={self.seat.table.qr_code}")
            self.client.get(path, HTTP_HOST="api.example", secure=True)
            make.assert_called_with(f"https://api.example/api/menu/{self.seat.table.qr_code}/")
            with self.settings(PRODUCTION=True):
                self.client.get(path, HTTP_HOST="localhost:8000")
                make.assert_called_with(f"http://localhost:8000/api/menu/{self.seat.table.qr_code}/")

    def test_empty_restaurant_and_currency_are_backed_by_the_tenant(self):
        self.client.force_authenticate(self.other)
        data = self.client.get("/api/reports/analytics/").json()
        self.assertEqual((data["collected"], data["opened"], data["methods"], data["products"]),
                         ("0.00", 0, [], []))
        self.assertEqual(self.client.get("/api/products/").json()["count"], 0)
        self.assertEqual(self.client.get("/api/orders/").json()["count"], 0)
        self.shop.currency = "EUR"
        self.shop.save(update_fields=["currency"])
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get("/api/me/").json()["restaurant"]["currency"], "EUR")
        self.assertEqual(self.guest.get(f"/api/menu/{self.seat.code}/").json()["currency"], "EUR")
        self.assertEqual(self.client.get("/api/reports/analytics/").json()["currency"], "EUR")
        self.assertEqual(self.product["food_type"], "unspecified")
        self.assertFalse(self.product["is_veg"])

    def test_api_responses_are_private_even_for_denied_requests(self):
        for response in (
            self.client.get("/api/me/"),
            self.client.get("/api/orders/"),
            self.guest.get("/api/me/"),
            self.guest.get(f"/api/menu/{self.seat.code}/"),
        ):
            self.assertIn("private", response["Cache-Control"])
            self.assertIn("no-store", response["Cache-Control"])

    def test_foreign_choices_are_excluded_from_the_menu_and_checkout(self):
        self.client.force_authenticate(self.other)
        foreign = self.post("addon-groups/", {
            "name": "Foreign add-ons", "options": [{"name": "Foreign option", "price": "1.00"}],
        }, 201)
        product = Product.objects.get(pk=self.product["id"])
        # A stale database relationship must not grant access to another restaurant.
        product.addon_groups.add(foreign["id"])
        menu = self.guest.get(f"/api/menu/{self.seat.code}/products/").json()
        self.assertEqual([group["id"] for group in menu[0]["groups"]], [self.group["id"]])
        extras = [*self.selection["addons"], {"id": foreign["options"][0]["id"]}]
        self.send(items=[dict(self.selection, addons=extras)], expected=400)
        product.refresh_from_db()
        self.assertEqual(product.quantity, 10)
        self.assertFalse(Order.objects.exists())

    def test_one_index_per_product_with_shared_stock_and_multiple_selections(self):
        other = dict(self.selection, addons=[{"id": self.group["options"][0]["id"], "quantity": 1}])
        with patch("restaurant.customer.pricing.ProductChoices", wraps=ProductChoices) as build:
            self.send(items=[self.selection, other])
            self.assertEqual(build.call_count, 1)
        product = Product.objects.get(pk=self.product["id"])
        self.assertEqual(product.quantity, 6)
        self.assertEqual(product.variants.get(pk=self.selection["variant_id"]).quantity, 4)
        self.send(items=[self.selection, dict(other, quantity=3)], expected=400)
        product.refresh_from_db()
        self.assertEqual(product.quantity, 6)
        self.assertEqual(product.variants.get(pk=self.selection["variant_id"]).quantity, 4)

    def test_private_pricing_retry_and_whole_round_service(self):
        menu = self.guest.post(f"/api/menu/{self.seat.code}/", {}, format="json").json()
        self.assertNotIn("cost", str(menu))
        request = str(uuid4())
        extra = dict(self.selection, variant_id=self.product["variants"][1]["id"])
        order = self.send(request=request, items=[self.selection, extra])
        self.assertEqual(order["total"], "34.40")
        self.assertEqual(self.send(request=request, items=[self.selection, extra], expected=200), order)
        self.send(request=request, expected=409)
        self.assertEqual(Product.objects.get().quantity, 6)
        line = order["rounds"][0]["items"][0]
        self.assertEqual((line["variant_name"], line["base_price"]), ("Large", "9.50"))
        self.assertFalse({"station", "ready", "prep_minutes"} & line.keys())
        self.assertNotIn("station", self.product)
        self.assertNotIn("delayed", self.client.get("/api/reports/analytics/").json())
        self.assertEqual(self.client.get("/api/orders/?stage=kitchen").status_code, 400)
        path = f'orders/{order["id"]}/rounds/{order["rounds"][0]["id"]}/'
        self.patch(path, {"status": "accepted"})
        self.patch(path, {"status": "preparing"})
        self.patch(path, {"status": "ready", "item_id": line["id"]}, 400)
        self.assertEqual(Order.objects.get().rounds.get().status, "preparing")
        ready = self.patch(path, {"status": "ready"})
        self.assertEqual(ready["rounds"][0]["status"], "ready")
        self.patch(path, {"status": "cancelled", "reason": "Returned"})
        self.patch(path, {"status": "cancelled"})
        self.assertEqual(Product.objects.get().quantity, 10)
        self.assertEqual(Product.objects.get().variants.first().quantity, 8)

    def test_availability_and_tenant_checks(self):
        self.post("categories/", {"name": "BREAKFAST"}, 409)
        self.send(items=[dict(self.selection, addons=[])], expected=400)
        self.send(items=[dict(self.selection, quantity=9)], expected=400)
        path = f'products/{self.product["id"]}/'
        menu = f"/api/menu/{self.seat.code}/"
        self.patch(path, {"available": False})
        self.assertFalse(self.guest.post(menu, {}).json()[0]["available"])
        self.patch(path, {"visible": False})
        self.assertEqual(self.guest.post(menu, {}).json(), [])
        self.client.force_authenticate(self.other)
        self.post("products/", {"name": "Other", "category_id": self.category["id"], "price": "3"}, 404)
        self.post("products/", {"name": "Other", "category": "New", "price": "3",
                                 "group_ids": [self.group["id"]]}, 400)
        self.assertEqual(self.client.get("/api/categories/").json()["count"], 0)
        self.assertEqual(self.client.get("/api/reports/analytics/").json()["sold_out"], [])
        self.client.force_authenticate(self.cashier)
        self.post("categories/", {"name": "New"}, 403)
        self.assertEqual(self.client.get("/api/reports/analytics/").status_code, 403)

    def delete(self, path, expected=204):
        response = self.client.delete("/api/" + path)
        self.assertEqual(response.status_code, expected, response.content)

    def test_area_assignment_rename_and_delete_preserve_tables_and_qrs(self):
        floor = self.post("areas/", {"kind": "floor", "name": "Upper"}, 201)
        area = self.post("areas/", {"kind": "area", "name": "Garden"}, 201)
        self.post("areas/", {"kind": "area", "name": "  GARDEN  "}, 409)
        path = f'tables/{self.table["id"]}/'
        original = self.seat.table.qr_code
        self.patch(path, {"area_id": floor["id"]}, 400)
        self.patch(path, {"floor_id": area["id"]}, 400)
        self.patch(f'areas/{area["id"]}/', {"kind": "floor"}, 400)
        table = self.patch(path, {"floor_id": floor["id"], "area_id": area["id"]})
        self.assertEqual((table["floor"], table["section"]), ("Upper", "Garden"))
        self.patch(f'areas/{area["id"]}/', {"name": "Terrace"})
        self.assertEqual(self.client.get("/api/" + path).json()["section"], "Terrace")
        self.send()
        self.delete(f'areas/{area["id"]}/')
        self.delete(f'areas/{floor["id"]}/')
        table = self.client.get("/api/" + path).json()
        self.assertIsNone(table["area_id"])
        self.assertIsNone(table["floor_id"])
        self.assertEqual(table["section"], "")
        self.assertTrue(table["seats"][0]["open_order_id"])
        self.assertEqual(DiningTable.objects.get().qr_code, original)

    def test_deletion_is_owner_only_and_tenant_scoped(self):
        area = self.post("areas/", {"kind": "area", "name": "Patio"}, 201)
        paths = [f'areas/{area["id"]}/', f'tables/{self.table["id"]}/', f'products/{self.product["id"]}/',
                 f'categories/{self.category["id"]}/', f'variants/{self.selection["variant_id"]}/']
        for user, status in [(self.cashier, 403), (self.other, 404)]:
            self.client.force_authenticate(user)
            for path in paths:
                self.delete(path, status)
        self.assertEqual(self.client.get("/api/areas/").json()["count"], 0)
        self.post("tables/", {"number": 1, "capacity": 2, "area_id": area["id"]}, 400)
        self.client.force_authenticate(self.cashier)
        self.post("areas/", {"kind": "area", "name": "Private"}, 403)

    def test_variant_removal_must_be_explicit_and_atomic(self):
        path = f'products/{self.product["id"]}/'
        first, second = self.product["variants"]
        update = {"version": self.product["updated_at"], "variants": [second]}
        self.patch(path, update, 400)
        self.patch(path, dict(update, delete_variant_ids=[first["id"]], variants=[]), 400)
        self.assertEqual(Product.objects.get().variants.count(), 2)
        result = self.patch(path, dict(update, delete_variant_ids=[first["id"]]))
        self.assertEqual([v["id"] for v in result["variants"]], [second["id"]])
        self.delete(f'variants/{first["id"]}/', 404)
        self.delete(f'variants/{second["id"]}/')
        self.assertEqual(self.client.get("/api/" + path).json()["variants"], [])
        self.patch(path, {"variants": [{"name": first["name"], "price": first["price"]}]})

    def test_removal_preserves_closed_bills_and_releases_names_and_numbers(self):
        table = self.seat.table
        product = f'products/{self.product["id"]}/'
        category = f'categories/{self.category["id"]}/'
        variant = f'variants/{self.selection["variant_id"]}/'
        table_path = f'tables/{table.pk}/'
        order = self.served(self.seat)
        for path in [product, variant, table_path, category]:
            self.delete(path, 409)
        self.post("collections/", {"request_id": str(uuid4()), "payments": [{"method": "cash", "amount": "23.20"}],
                                   "bills": [{"order_id": order["id"], "amount": "23.20", "outstanding": "23.20"}]})
        self.delete(variant)
        self.patch(product, {"archived": True})
        self.delete(category, 409)
        self.delete(product)
        self.delete(category)
        self.delete(table_path)
        self.assertEqual(self.client.get("/api/products/?state=archived").json()["count"], 0)
        self.assertEqual(self.client.get("/api/tables/").json()["count"], 0)
        self.assertEqual(self.client.get("/api/" + table_path + "qr/").status_code, 404)
        for code in (table.qr_code, self.seat.code):
            self.assertEqual(self.guest.get(f"/api/menu/{code}/").status_code, 404)
        history = self.client.get("/api/orders/?status=paid").json()["results"][0]
        self.assertEqual(history["table"], table.number)
        self.assertEqual(history["rounds"][0]["items"][0]["variant_name"], "Large")
        self.assertEqual(self.client.get("/api/reports/analytics/").json()["collected"], "23.20")
        self.post("tables/", {"number": table.number, "capacity": 4}, 201)
        self.post("products/", {"name": self.product["name"], "category": self.category["name"], "price": "6"}, 201)
        self.assertNotEqual(DiningTable.objects.get().qr_code, table.qr_code)

    def test_joined_and_transferred_table_protection(self):
        second = self.post("tables/", {"number": 2, "capacity": 1}, 201)
        path = f'tables/{self.table["id"]}/'
        second_path = f'tables/{second["id"]}/'
        self.patch(second_path, {"joined_to": self.table["id"]})
        self.delete(path, 409)
        self.delete(second_path, 409)
        self.patch(second_path, {"joined_to": None})
        order = self.send()
        self.post(f'orders/{order["id"]}/transfer/', {"seat_id": second["seats"][0]["id"]}, 204)
        for url in [path, second_path]:
            self.delete(url, 409)
            self.post(url + "qr/", {}, 409)

    def test_pos_cash_change_history_and_reconciliation(self):
        order = self.served(self.seat)
        self.client.force_authenticate(self.cashier)
        key = str(uuid4())
        path = f'collections/{key}/'
        self.assertEqual(self.client.get("/api/" + path).json()["state"], "unknown")
        payload = {"request_id": key, "bills": [{"order_id": order["id"], "outstanding": "23.20",
                   "amount": "23.20", "last_round": order["rounds"][0]["id"]}],
                   "payments": [{"method": "cash", "amount": "23.20", "cash_received": "23.00"}]}
        self.post("collections/", payload, 409)
        payload["payments"][0]["cash_received"] = "30.00"
        self.post("collections/", payload)
        self.post("collections/", payload)
        self.assertEqual(self.post(path, {})["state"], "recorded")
        self.assertEqual(Allocation.objects.count(), 1)
        row = self.client.get("/api/payments/?method=cash&seat=1").json()["results"][0]
        self.assertEqual((row["amount"], row["received"], row["change"]), ("23.20", "30.00", "6.80"))
        self.assertEqual(self.client.get("/api/register/").json()["totals"]["cash"], "23.20")
        self.shop.name = "Renamed"
        self.shop.save()
        receipt = f'orders/{order["id"]}/receipt/'
        printed = self.post(receipt, {})
        self.assertEqual(printed["details"]["name"], "Kitchen")
        self.assertFalse(printed["reprint"])
        self.assertTrue(self.post(receipt, {})["reprint"])
        self.cashier.can_reprint = self.cashier.can_view_totals = False
        self.cashier.save()
        self.post(receipt, {}, 403)
        self.assertIsNone(self.client.get("/api/register/").json()["totals"])
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get("/api/payments/").json()["count"], 0)
        self.assertEqual(self.client.get("/api/" + path).json()["state"], "unknown")
        self.post(receipt, {}, 404)

    def test_pos_late_request_rejection_external_recording_and_access(self):
        first = self.served(self.seat)
        second = self.served(self.second)
        self.client.force_authenticate(self.cashier)
        payload = {"request_id": str(uuid4()), "bills": [{"order_id": first["id"], "outstanding": "23.20",
                   "amount": "23.20"}], "payments": [{"method": "upi", "amount": "23.20", "reference": "txn-1234"}]}
        self.assertEqual(self.post("collections/" + payload["request_id"] + "/", {})["state"], "stopped")
        self.post("collections/", payload, 409)
        payload["request_id"] = str(uuid4())
        self.cashier.can_collect = False
        self.cashier.save()
        self.post("collections/", payload, 403)
        self.cashier.can_collect = True
        self.cashier.save()
        self.shop.upi_address = "store@bank"
        self.shop.currency = "INR"
        self.shop.save()
        self.assertEqual(self.client.get(f'/api/orders/{first["id"]}/upi-qr/').json()["amount"], "23.20")
        self.post("collections/", payload)
        payload["request_id"] = str(uuid4())
        payload["bills"][0]["order_id"] = second["id"]
        self.post("collections/", payload, 409)
        payload["payments"][0].update(method="card", card_type="debit", terminal="POS1", reference="card-123")
        self.post("collections/", payload)
        rows = self.client.get("/api/payments/").json()["results"]
        self.assertEqual([(r["method"], r["verification"]) for r in rows], [("card", "manual"), ("upi", "manual")])
        self.assertEqual(rows[0]["terminal"], "POS1")
        self.assertEqual(rows[1]["reference"], "TXN-1234")
        self.assertEqual(self.client.get("/api/orders/?method=upi&status=paid").json()["count"], 1)

    def test_pos_requires_fresh_round_even_after_cancel(self):
        order = self.served(self.seat)
        extra = self.send()
        self.patch(f'orders/{order["id"]}/rounds/{extra["rounds"][-1]["id"]}/', {"status": "cancelled", "reason": "Guest changed order"})
        self.post("collections/", {"request_id": str(uuid4()), "bills": [{"order_id": order["id"],
                  "outstanding": "23.20", "amount": "23.20", "last_round": order["rounds"][0]["id"]}],
                  "payments": [{"method": "cash", "amount": "23.20"}]}, 409)
        self.assertFalse(Allocation.objects.exists())

    def test_combined_partial_and_duplicate_payments(self):
        a, b = self.served(self.seat), self.served(self.second)
        self.client.force_authenticate(self.cashier)
        share = {"order_id": a["id"], "amount": "11.60", "outstanding": "23.20",
                 "items": [{"id": a["rounds"][0]["items"][0]["id"], "quantity": 1}]}
        payload = {"request_id": str(uuid4()), "bills": [share], "payments": [{"method": "cash", "amount": "11.60"}]}
        for _ in range(2):
            self.assertEqual(self.post("collections/", payload)[0]["outstanding"], "11.60")
        self.post("collections/", dict(payload, request_id=str(uuid4())), 409)
        self.post("collections/", dict(payload, payments=[{"method": "upi", "amount": "11.60"}]), 409)
        self.assertEqual(Collection.objects.count(), 1)
        self.assertEqual(self.client.get("/api/orders/?payable=1").json()["count"], 2)
        day = Collection.objects.get().created_at.astimezone(ZoneInfo(self.shop.time_zone)).date()
        partial_history = "/api/orders/?status=open&payment=partial&method=cash"
        rows = self.client.get(f"{partial_history}&start={day}&end={day}").json()["results"]
        self.assertEqual([(row["id"], row["payment_status"]) for row in rows], [(a["id"], "partial")])
        self.assertEqual([(payment["method"], payment["amount"]) for payment in rows[0]["payments"]],
                         [("cash", "11.60")])
        self.assertEqual(self.client.get(f"{partial_history}&start={day + timedelta(days=1)}").json()["count"], 0)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get("/api/reports/overview/").json()["outstanding"], "34.80")
        self.assertEqual(self.client.get("/api/tables/").json()["results"][0]["seats"][0]["outstanding"], "11.60")
        analytics = self.client.get("/api/reports/analytics/").json()
        self.assertEqual((analytics["collected"], analytics["outstanding"]), ("11.60", "34.80"))
        payload = {"request_id": str(uuid4()), "bills": [dict(share, outstanding="11.60"),
                   {"order_id": b["id"], "amount": "23.20", "outstanding": "23.20"}],
                   "payments": [{"method": "cash", "amount": "10"}, {"method": "upi", "amount": "24.80"}]}
        self.client.force_authenticate(self.other)
        self.post("collections/", payload, 409)
        self.client.force_authenticate(self.owner)
        self.post("collections/", payload)
        self.assertEqual(Order.objects.filter(status="paid").count(), 2)
        data = self.client.get("/api/reports/analytics/").json()
        self.assertEqual((data["gross"], data["collected"], data["completed"]), ("46.40", "46.40", 2))
        self.assertEqual(data["products"][0]["amount"], "46.40")
        self.assertEqual(self.client.get("/api/reports/sales/").json()["by_method"], {"cash": "21.60", "upi": "24.80"})
        self.assertEqual(data["methods"][0], {"label": "upi", "amount": "24.80"})
        self.assertEqual(self.client.get("/api/orders/?status=paid").json()["results"][0]["events"][-1]["action"], "paid")

    def test_overrides_qr_and_transfer(self):
        table = DiningTable.objects.get()
        self.assertEqual(len(self.guest.get(f"/api/menu/{table.qr_code}/").json()["seats"]), 2)
        order = self.send()
        self.patch("restaurant/", {"accepting_orders": False, "allow_additional": True})
        self.send(self.second, expected=409)
        self.post(f'orders/{order["id"]}/transfer/', {"seat_id": self.second.id}, 204)
        self.assertEqual(self.send()["seat_number"], 2)
        self.assertEqual(self.guest.get(f"/api/menu/{self.second.code}/order/",
                                       HTTP_X_VISIT_ID=str(uuid4())).status_code, 404)
        shop = self.shop
        shop.automatic_hours = True
        shop.hours = [dict(day=0, start="22:00", end="02:00")]
        self.assertTrue(open_hours(shop, datetime(2026, 1, 6, 1)))
        self.assertFalse(open_hours(shop, datetime(2026, 1, 6, 2)))
        self.patch("restaurant/", {"time_zone": "invalid"}, 400)
        self.patch("restaurant/", {"hours": shop.hours, "automatic_hours": True, "time_zone": "Asia/Kolkata"})

    def test_join_and_separate_without_mixing_visits(self):
        first = self.send()
        subject = self.post("tables/", {"number": 2, "capacity": 2}, 201)
        url = f'tables/{subject["id"]}/'
        self.patch(url, {"joined_to": self.table["id"]})
        self.patch(f'tables/{self.table["id"]}/', {"joined_to": subject["id"]}, 400)
        second = self.send(Seat.objects.get(table_id=subject["id"], number=1))
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual([o["service_table"] for o in self.client.get("/api/orders/").json()["results"]], [1, 1])
        self.patch(url, {"joined_to": None})
        self.assertEqual(self.client.get("/api/orders/").json()["results"][0]["service_table"], 2)
        self.patch(url, {"joined_to": 2**60}, 400)

    def test_stock_reasons_match_admin_filters_and_customer_availability(self):
        product = Product.objects.get(pk=self.product["id"])

        def check(issue):
            row = self.client.get("/api/products/").json()["results"][0]
            self.assertEqual(row["stock_issue"], issue)
            self.assertEqual(row["orderable"], not issue)
            for state, expected in (("available", not issue), ("sold", bool(issue))):
                result = self.client.get("/api/products/", {"state": state}).json()
                self.assertEqual(result["count"], int(expected))
            guest = self.guest.get(f"/api/menu/{self.seat.code}/products/").json()[0]
            self.assertEqual(guest["available"], not issue)
            self.assertNotIn("stock_issue", guest)

        product.track_quantity = False
        product.quantity = None
        product.save()
        product.variants.update(quantity=0)
        check("variant_stock")
        variant = product.variants.first()
        variant.quantity = None
        variant.save()
        check("")
        product.variants.update(available=False)
        check("variants_disabled")
        product.variants.update(available=True, quantity=1)
        check("")
        product.addon_groups.first().options.update(available=False)
        check("required_addons")
        product.track_quantity = True
        product.quantity = 0
        product.save()
        check("product_stock")
        product.available = False
        product.save()
        check("manual")

    def test_product_edit_round_trip_and_stale_stock(self):
        path = f'products/{self.product["id"]}/'
        body = dict(self.product, version=self.product["updated_at"], group_ids=[self.group["id"]])
        body["variants"][0]["price"] = "14.99"
        self.send()
        self.patch(path, body, 400)
        fresh = self.client.get("/api/" + path).json()
        body.update(version=fresh["updated_at"], quantity=8)
        body["variants"][0]["quantity"] = 6
        self.assertEqual(self.patch(path, body)["variants"][0]["price"], "14.99")
        self.assertEqual(Order.objects.get().total, Decimal("23.20"))
        self.patch(path, {"archived": True})
        self.assertEqual(self.client.get("/api/products/").json()["count"], 0)
        self.patch(path, {"archived": False})
        self.assertEqual(self.client.get("/api/products/?state=available").json()["count"], 1)

    def test_ledger_is_atomic_for_stale_and_disabled_payments(self):
        first, second = self.served(self.seat), self.served(self.second)
        bills = [{"order_id": first["id"], "amount": "23.20", "outstanding": "23.20"},
                 {"order_id": second["id"], "amount": "23.20", "outstanding": "23.21"}]
        payload = {"request_id": str(uuid4()), "payments": [{"amount": "46.40", "method": "upi"}], "bills": bills}
        self.post("collections/", payload, 409)
        self.assertFalse(Allocation.objects.exists())
        self.assertFalse(Order.objects.filter(collected__gt=0).exists())
        settings = self.patch("restaurant/", {"upi": False})
        self.assertEqual(settings["payment_methods"], ["cash", "card"])
        self.assertNotIn("prep_minutes", settings)
        bills[1]["outstanding"] = "23.20"
        self.post("collections/", payload, 409)
        self.assertFalse(Collection.objects.exists())

    def test_default_menu_read_is_location_aware_and_never_creates_a_bill(self):
        path = f"/api/menu/{self.seat.code}/products/"
        for _ in range(2):
            result = self.guest.get(path, HTTP_X_VISIT_ID=self.visit)
            self.assertEqual(result.status_code, 200)
            self.assertEqual([item["id"] for item in result.json()], [self.product["id"]])
        self.assertEqual(self.guest.post(path, {}, format="json").status_code, 405)
        self.patch("restaurant/", {"requires_location": True})
        self.assertEqual(self.guest.get(path).status_code, 400)
        self.patch("restaurant/", {"requires_location": False, "accepting_orders": False})
        self.assertEqual(self.guest.get(path).status_code, 409)
        self.assertFalse(Order.objects.exists())

    def test_default_menu_and_restoring_it_are_independent_of_the_catalog_and_bills(self):
        defaults = self.client.get("/api/me/").json()["restaurant"]["default_appearance"]
        self.assertEqual(defaults, dict(theme="forest", font="classic", layout="cards", title="", logo=None, accent=""))
        menu = f"/api/menu/{self.seat.code}/"
        self.assertEqual(self.guest.get(menu).json()["appearance"], defaults)
        products = self.guest.post(menu, {}, format="json").json()
        order = self.send()
        self.patch("restaurant/", {"appearance": {"title": "Lunch", "theme": "clay", "layout": "list"}})
        self.assertEqual(self.guest.get(menu).json()["appearance"]["theme"], "clay")

        self.client.force_authenticate(self.other)
        profile = self.client.get("/api/me/").json()["restaurant"]
        self.assertEqual(profile["appearance"], defaults)
        self.assertEqual(self.client.get("/api/products/").json()["count"], 0)
        self.patch("restaurant/", {"appearance": {"theme": "berry"}})
        self.client.force_authenticate(self.owner)
        restored = self.patch("restaurant/", {"appearance": defaults})
        self.assertEqual(restored["appearance"], defaults)
        self.assertEqual(restored["name"], self.shop.name)
        self.assertEqual(self.guest.get(menu).json()["appearance"], defaults)
        self.assertEqual(self.guest.post(menu, {}, format="json").json(), products)
        self.assertEqual(self.guest.get(menu + "order/", HTTP_X_VISIT_ID=self.visit).json()["id"], order["id"])
        self.other.restaurant.refresh_from_db()
        self.assertEqual(self.other.restaurant.menu_theme, "berry")

    def test_menu_appearance_for_table_and_seat_is_scoped_to_the_restaurant(self):
        png = BytesIO()
        Image.new("RGBA", (16, 16), (0, 0, 0, 0)).save(png, "PNG")
        upload = self.client.post("/api/images/", {"file": SimpleUploadedFile("logo.png", png.getvalue(), "image/png")})
        self.assertEqual(upload.status_code, 201)
        logo = upload.json()["id"]
        jpeg = self.guest.get(upload.json()["url"])
        self.assertEqual(Image.open(BytesIO(jpeg.content)).getpixel((0, 0)), (255, 255, 255))
        appearance = dict(title="Lunch", theme="midnight", font="modern", layout="list", accent="#43BCD2", logo=logo)
        saved = self.patch("restaurant/", {"name": "New name", "appearance": appearance})
        self.assertEqual(saved["appearance"], appearance)
        # force_authenticate reuses the same user and its cached restaurant between requests.
        self.owner.refresh_from_db()
        self.assertEqual(self.client.get("/api/me/").json()["restaurant"]["appearance"], appearance)
        for code in [self.seat.table.qr_code, self.seat.code]:
            label = self.guest.get(f"/api/menu/{code}/").json()
            self.assertEqual(label["restaurant"], "New name")
            self.assertEqual(label["appearance"], appearance)
            self.assertNotIn("email", label)

        self.client.force_authenticate(self.other)
        self.patch("restaurant/", {"name": "Different", "appearance": {"logo": logo}}, 400)
        other = self.client.get("/api/me/").json()["restaurant"]
        self.assertEqual(other["name"], self.other.restaurant.name)
        self.assertIsNone(other["appearance"]["logo"])
        self.assertEqual(other["appearance"]["theme"], "forest")

        self.client.force_authenticate(self.cashier)
        self.patch("restaurant/", {"appearance": {"logo": None}}, 403)
        self.client.force_authenticate(self.owner)
        changed = self.patch("restaurant/", {"appearance": {"logo": None, "accent": ""}})
        self.assertEqual(changed["appearance"], {**appearance, "logo": None, "accent": ""})

    def test_invalid_menu_style_is_rejected_without_changing_the_name(self):
        for field, invalid in (("theme", "other"), ("font", "missing"), ("layout", "missing"),
                               ("accent", "url(example)"), ("accent", "#ff0"), ("title", "a" * 81)):
            with self.subTest(field=field):
                self.patch("restaurant/", {"name": "Changed", "appearance": {field: invalid}}, 400)
        self.shop.refresh_from_db()
        self.assertNotEqual(self.shop.name, "Changed")

    def test_images(self):
        image = BytesIO()
        Image.new("RGB", (10, 10)).save(image, "PNG")
        for content, status in [(b"invalid", 400), (image.getvalue(), 201)]:
            result = self.client.post("/api/images/", {"file": SimpleUploadedFile("test.png", content, "image/png")})
            self.assertEqual(result.status_code, status, result.content)
        photo = self.guest.get(result.data["url"])
        self.assertEqual(photo.get("Content-Type"), "image/jpeg")
        self.assertIn("public", photo["Cache-Control"])

    def test_backfill(self):
        product = Product.objects.create(restaurant=self.shop, category="  Cold   Drinks ", name="Water", price=2)
        other = Product.objects.create(restaurant=self.shop, category="cold drinks", name="Soda", price=2, available=False)
        # Only legacy products are present during the migration.
        Category.objects.filter(restaurant=self.shop).update(name="Original")
        Order.objects.create(seat=self.seat, visit_hash=uuid4().hex, status="paid", paid_amount=Decimal("5.50"),
                             payment_method="cash")
        module = import_module("restaurant.migrations.0011_preserve_catalog_and_bills")
        module.backfill(apps, type("Schema", (), {"connection": connection}))
        product.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(product.category_record_id, other.category_record_id)
        self.assertFalse(other.visible)
        self.assertEqual(Allocation.objects.get().amount, Decimal("5.50"))
