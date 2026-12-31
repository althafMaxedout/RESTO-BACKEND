from datetime import datetime
from decimal import Decimal
from importlib import import_module
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from PIL import Image
import qrcode
from rest_framework.test import APITestCase, APIClient

from restaurant.models import (
    Allocation, Category, Collection, DiningTable, Order, Product, Restaurant, Seat, User,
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
        self.table = self.post("tables/", {"number": 1, "capacity": 2, "table_qr": True}, 201)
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

    def served(self, seat):
        order = self.send(seat)
        path = f'orders/{order["id"]}/rounds/{order["rounds"][0]["id"]}/'
        for stage in ("accepted", "preparing", "ready", "served"):
            self.patch(path, {"status": stage})
        return order

    @override_settings(PRODUCTION=False, MENU_BASE_URL="", ALLOWED_HOSTS=["127.0.0.1", "localhost", "api.example"])
    def test_local_table_and_seat_qrs_open_the_customer_app(self):
        table = self.seat.table
        for kind, pk, code in (("tables", table.pk, table.qr_code), ("seats", self.seat.pk, self.seat.code)):
            with self.subTest(kind=kind), patch("qrcode.make", wraps=qrcode.make) as make:
                response = self.client.get(f"/api/{kind}/{pk}/qr/", HTTP_HOST="127.0.0.1:8000", HTTP_ACCEPT="image/png")
                self.assertEqual(response.status_code, 200)
                make.assert_called_once_with(f"http://127.0.0.1:5173/?code={code}")

    @override_settings(PRODUCTION=False, MENU_BASE_URL="", ALLOWED_HOSTS=["localhost", "api.example"])
    def test_qr_respects_explicit_origin_and_limits_local_default_to_development(self):
        path = f"/api/seats/{self.seat.pk}/qr/"
        with patch("qrcode.make", wraps=qrcode.make) as make:
            with self.settings(MENU_BASE_URL="https://menu.example"):
                self.client.get(path, HTTP_HOST="localhost:8000")
                make.assert_called_with(f"https://menu.example/?code={self.seat.code}")
            self.client.get(path, HTTP_HOST="api.example", secure=True)
            make.assert_called_with(f"https://api.example/api/menu/{self.seat.code}/")
            with self.settings(PRODUCTION=True):
                self.client.get(path, HTTP_HOST="localhost:8000")
                make.assert_called_with(f"http://localhost:8000/api/menu/{self.seat.code}/")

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
