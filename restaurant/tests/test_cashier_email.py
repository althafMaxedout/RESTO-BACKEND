from uuid import uuid4

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from restaurant.models import Restaurant, User


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CashierEmailTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.password = f"Till+{uuid4()}"
        self.shop = Restaurant.objects.create(
            name="Kitchen", address="Market", latitude=10, longitude=76, radius_m=30,
        )
        self.owner = User.objects.create_user(
            "manager", email="manager@example.net", restaurant=self.shop, role=User.Role.ADMIN,
        )
        self.client.force_authenticate(self.owner)
        self.signin = APIClient()

    def login(self, **identifier):
        return self.signin.post(
            "/api/auth/login/", {"password": self.password, **identifier}, format="json",
        )

    def test_existing_cashier_can_keep_password_and_use_added_email(self):
        cashier = User.objects.create_user(
            "till", password=self.password, restaurant=self.shop, role=User.Role.CASHIER,
        )
        path = f"/api/cashiers/{cashier.pk}/"
        updated = self.client.patch(path, {"email": "TILL@EXAMPLE.NET"}, format="json")
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["email"], "till@example.net")
        self.assertNotIn("password", updated.data)
        self.assertEqual(self.login(username="till", role="cashier").status_code, 200)
        email_login = self.login(email="TILL@EXAMPLE.NET", role="cashier")
        self.assertEqual(email_login.status_code, 200, email_login.data)
        self.assertEqual(email_login.data["user"]["id"], cashier.pk)
        self.assertEqual(email_login.data["user"]["role"], "cashier")
        self.signin.credentials(HTTP_AUTHORIZATION="Token " + email_login.data["token"])
        self.assertEqual(self.signin.get("/api/cashiers/").status_code, 403)

    def test_cashier_email_conflicts_are_case_insensitive_and_scoped_to_cashier_role(self):
        payload = {"username": "till", "email": self.owner.email, "password": self.password}
        created = self.client.post("/api/cashiers/", payload, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["email"], self.owner.email)
        login = self.login(email=self.owner.email, role="cashier")
        self.assertEqual(login.status_code, 200, login.data)
        self.assertEqual(login.data["user"]["id"], created.data["id"])
        self.assertEqual(self.login(email=self.owner.email, role="admin").status_code, 403)

        conflict = self.client.post(
            "/api/cashiers/",
            {**payload, "username": "second-till", "email": self.owner.email.upper()},
            format="json",
        )
        self.assertEqual(conflict.status_code, 409, conflict.data)
        self.assertEqual(User.objects.filter(role=User.Role.CASHIER).count(), 1)
