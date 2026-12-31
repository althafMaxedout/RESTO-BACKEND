from uuid import uuid4

from django.core.cache import cache
from drf_spectacular.generators import SchemaGenerator
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from restaurant.models import DiningTable, Restaurant, Seat, User


class SwaggerTests(APITestCase):
    def test_admin_signin_does_not_revoke_a_cashiers_existing_login(self):
        cache.clear()
        shop = Restaurant.objects.create(
            name="Test", address="Test", latitude=10, longitude=76, radius_m=30,
        )
        password = str(uuid4())
        cashier = User.objects.create_user(
            "till", password=password, restaurant=shop, role=User.Role.CASHIER,
        )
        token = Token.objects.create(user=cashier)
        response = self.client.post(
            "/api/auth/login/",
            {"username": cashier.username, "password": password, "role": "admin"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Token.objects.get(user=cashier).key, token.key)
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token.key)
        self.assertEqual(self.client.get("/api/me/").json()["user"]["role"], "cashier")
        self.assertEqual(self.client.get("/api/cashiers/").status_code, 403)

    def test_schema_matches_login_orders_and_guest_headers(self):
        schema = SchemaGenerator().get_schema(request=None, public=True)
        paths = schema["paths"]
        security = schema["components"]["securitySchemes"]["tokenAuth"]
        self.assertEqual(security["name"], "Authorization")
        self.assertEqual(security["in"], "header")
        self.assertIn({"tokenAuth": []}, paths["/api/me/"]["get"]["security"])
        login = paths["/api/auth/login/"]["post"]
        self.assertNotIn({"tokenAuth": []}, login.get("security", []))
        fields = login["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        credentials = schema["components"]["schemas"][fields.split("/")[-1]]
        self.assertEqual(credentials["required"], ["password"])
        self.assertIn("username", credentials["properties"])
        self.assertEqual(credentials["properties"]["email"]["format"], "email")
        guest = paths["/api/menu/{code}/order/"]["post"]
        self.assertTrue(any(p["name"] == "X-Visit-ID" and p["required"] for p in guest["parameters"]))
        self.assertIn("200", guest["responses"])
        self.assertIn("201", guest["responses"])
        self.assertIn("200", paths["/api/orders/{id}/payment/"]["post"]["responses"])

    def test_schema_groups_operations_by_role(self):
        schema = SchemaGenerator().get_schema(request=None, public=True)
        admin = "Admin API"
        cashier = "Cashier API"
        self.assertEqual(
            [tag["name"] for tag in schema["tags"]],
            ["Main admin API", "Staff login", admin, cashier, "Customer API"],
        )
        grouped_operations = {
            ("/api/main-admin/restaurants/", "post"): ["Main admin API"],
            ("/api/auth/login/", "post"): ["Staff login"],
            ("/api/restaurant/", "patch"): [admin],
            ("/api/cashiers/", "post"): [admin],
            ("/api/cashiers/{id}/", "patch"): [admin],
            ("/api/products/", "get"): [admin, cashier],
            ("/api/products/", "post"): [admin, cashier],
            ("/api/products/{id}/", "patch"): [admin, cashier],
            ("/api/tables/", "get"): [admin, cashier],
            ("/api/tables/", "post"): [admin],
            ("/api/tables/{id}/", "patch"): [admin],
            ("/api/tables/{id}/qr/", "get"): [admin],
            ("/api/areas/", "post"): [admin],
            ("/api/areas/{id}/", "delete"): [admin],
            ("/api/tables/{id}/", "delete"): [admin],
            ("/api/products/{id}/", "delete"): [admin],
            ("/api/categories/{id}/", "delete"): [admin],
            ("/api/variants/{id}/", "delete"): [admin],
            ("/api/reports/sales/", "get"): [admin],
            ("/api/orders/", "get"): [cashier],
            ("/api/orders/{id}/rounds/{batch_id}/", "patch"): [cashier],
            ("/api/orders/{id}/payment/", "post"): [cashier],
            ("/api/events/", "get"): [cashier],
            ("/api/menu/{code}/", "post"): ["Customer API"],
            ("/api/menu/{code}/products/", "get"): ["Customer API"],
        }
        for (path, method), expected_tags in grouped_operations.items():
            with self.subTest(path=path, method=method):
                self.assertEqual(schema["paths"][path][method]["tags"], expected_tags)

    def test_authorize_and_download_qr(self):
        cache.clear()
        shop = Restaurant.objects.create(
            name="Test", address="Test", latitude=10, longitude=76, radius_m=30,
        )
        secret = str(uuid4())
        owner = User.objects.create_user("owner", password=secret, restaurant=shop, role=User.Role.ADMIN)
        table = DiningTable.objects.create(restaurant=shop, number=1, capacity=1)
        Seat.objects.create(table=table, number=1)
        login = self.client.post(
            "/api/auth/login/", {"username": owner.username, "password": secret}, format="json",
        )
        self.assertEqual(login.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Token " + login.json()["token"])
        self.assertEqual(self.client.get("/api/me/").json()["user"]["role"], "admin")
        response = self.client.get(f"/api/tables/{table.pk}/qr/", HTTP_ACCEPT="image/png")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG"))
