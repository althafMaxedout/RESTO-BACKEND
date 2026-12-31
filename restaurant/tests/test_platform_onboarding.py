from uuid import uuid4

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from restaurant.models import Product, Restaurant, User


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PlatformOnboardingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.password = f"Tea+{uuid4()}"
        self.superuser = User.objects.create_superuser("platform", password=self.password)
        self.api = APIClient()
        self.add = reverse("admin:restaurant_restaurant_add")
        self.details = {
            "name": "New restaurant",
            "address": "Market Street",
            "latitude": "10.123456",
            "longitude": "76.123456",
            "radius_m": 25,
        }

    def onboard(self, **overrides):
        return self.client.post(self.add, {
            **self.details,
            "accepting_orders": "on",
            "owner_email": "New.Owner@EXAMPLE.NET",
            "owner_password": self.password,
            "confirm_password": self.password,
            **overrides,
        })

    def login(self, **identifier):
        return self.api.post("/api/auth/login/", {"password": self.password, **identifier}, format="json")

    def test_main_admin_creates_a_restaurant_and_its_email_login(self):
        existing = Restaurant.objects.create(**{**self.details, "name": "Other restaurant"})
        Product.objects.create(restaurant=existing, name="Tea", category="Drinks", price="10.00")
        platform_login = self.client.post(reverse("admin:login"), {
            "username": self.superuser.username, "password": self.password,
        })
        self.assertEqual(platform_login.status_code, 302)
        index = self.client.get(reverse("admin:index"))
        self.assertContains(index, "Add restaurant and admin")
        self.assertContains(index, "Manage restaurant admin accounts")
        self.assertContains(self.client.get(self.add), "Restaurant admin email")

        result = self.onboard(restaurant_id=existing.pk, is_superuser=True)
        self.assertRedirects(result, reverse("admin:restaurant_restaurant_changelist"))
        owner = User.objects.get(email="new.owner@example.net")
        self.assertEqual(owner.role, User.Role.ADMIN)
        self.assertFalse(owner.is_superuser)
        self.assertFalse(owner.is_staff)
        self.assertNotEqual(owner.restaurant_id, existing.pk)
        self.assertTrue(owner.check_password(self.password))
        self.assertFalse(Token.objects.filter(user=owner).exists())
        self.assertContains(
            self.client.get(reverse("admin:restaurant_user_changelist") + "?role__exact=admin"),
            owner.email,
        )

        signed_in = self.login(email="NEW.OWNER@EXAMPLE.NET", role="admin")
        self.assertEqual(signed_in.status_code, 200, signed_in.data)
        self.api.credentials(HTTP_AUTHORIZATION="Token " + signed_in.data["token"])
        self.assertEqual(self.api.get("/api/me/").data["restaurant"]["id"], owner.restaurant_id)
        self.assertEqual(self.api.get("/api/products/").data["count"], 0)
        self.assertEqual(self.api.get("/api/cashiers/").status_code, 200)

    def test_restaurant_admin_cannot_create_another_admin_account(self):
        restaurant = Restaurant.objects.create(**self.details)
        owner = User.objects.create_user(
            "owner", password=self.password, restaurant=restaurant, role=User.Role.ADMIN,
        )
        self.client.force_login(owner)
        self.assertRedirects(self.client.get(self.add), reverse("admin:login") + f"?next={self.add}")
        self.assertEqual(self.onboard().status_code, 302)
        self.api.force_authenticate(owner)
        self.assertEqual(self.api.post("/api/auth/register-admin/", {}, format="json").status_code, 404)
        result = self.api.post("/api/cashiers/", {
            "username": "till", "password": f"Cashier+{uuid4()}", "role": "admin",
        }, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["role"], User.Role.CASHIER)
        self.assertEqual(Restaurant.objects.count(), 1)
        self.assertEqual(User.objects.filter(role=User.Role.ADMIN).count(), 1)

    def test_platform_requires_superuser_and_csrf(self):
        staff = User.objects.create_user("limited", password=self.password, is_staff=True)
        result = self.client.post(reverse("admin:login"), {
            "username": staff.username, "password": self.password,
        })
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.context["form"].errors)
        self.assertNotIn("_auth_user_id", self.client.session)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.superuser)
        self.assertEqual(csrf_client.post(self.add, self.details).status_code, 403)

    def test_invalid_details_and_duplicate_email_leave_no_orphan_restaurant(self):
        self.client.force_login(self.superuser)
        weak = self.onboard(owner_password="12345678", confirm_password="12345678")
        self.assertIn("owner_password", weak.context["form"].errors)
        invalid = self.onboard(latitude=91)
        self.assertIn("latitude", invalid.context["form"].errors)
        self.assertFalse(Restaurant.objects.exists())
        self.assertEqual(self.onboard().status_code, 302)
        duplicate = self.onboard(owner_email="NEW.OWNER@example.net")
        self.assertIn("owner_email", duplicate.context["form"].errors)
        self.assertEqual(Restaurant.objects.count(), 1)
        self.assertEqual(User.objects.filter(role=User.Role.ADMIN).count(), 1)

    def test_one_admin_per_restaurant_and_existing_username_login(self):
        restaurant = Restaurant.objects.create(**self.details)
        owner = User.objects.create_user(
            "legacy", password=self.password, restaurant=restaurant, role=User.Role.ADMIN,
        )
        cashier = User.objects.create_user(
            "till", email="cashier@example.net", password=self.password, restaurant=restaurant,
            role=User.Role.CASHIER,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("second", restaurant=restaurant, role=User.Role.ADMIN)
        self.assertEqual(self.login(username=owner.username).status_code, 200)
        self.assertEqual(self.login(username=cashier.username).status_code, 200)
        self.assertEqual(self.login(email=cashier.email).status_code, 403)
        self.assertEqual(self.login(username=cashier.username, role="admin").status_code, 403)
        self.assertEqual(self.login(username=owner.username, email=cashier.email).status_code, 400)

    def test_react_platform_api_provisions_owner_and_keeps_roles_separate(self):
        login = self.api.post("/api/main-admin/login/", {
            "username": self.superuser.username, "password": self.password,
        }, format="json")
        self.assertEqual(login.status_code, 200, login.data)
        self.assertEqual(login.data["user"]["role"], "platform")
        self.api.credentials(HTTP_AUTHORIZATION="Token " + login.data["token"])
        self.assertEqual(self.api.get("/api/main-admin/me/").status_code, 200)
        self.assertEqual(self.api.get("/api/restaurant/").status_code, 403)
        result = self.api.post("/api/main-admin/restaurants/", {
            **self.details, "owner_email": "owner@example.net",
            "owner_first_name": " Asha ", "owner_last_name": "Rao", "contact_phone": "+91 00000 00000",
            "owner_password": self.password, "confirm_password": self.password,
            "accepting_orders": True,
        }, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["owner"]["email"], "owner@example.net")
        self.assertEqual(result.data["owner"]["first_name"], "Asha")
        self.assertEqual(result.data["owner"]["last_name"], "Rao")
        self.assertEqual(result.data["contact_phone"], "+91 00000 00000")
        self.assertNotIn("password", result.data["owner"])

        owner_api = APIClient()
        owner_login = owner_api.post("/api/auth/login/", {
            "email": "owner@example.net", "password": self.password, "role": "admin",
        }, format="json")
        self.assertEqual(owner_login.status_code, 200, owner_login.data)
        owner_api.credentials(HTTP_AUTHORIZATION="Token " + owner_login.data["token"])
        self.assertEqual(owner_api.get("/api/main-admin/restaurants/").status_code, 403)
        self.assertEqual(owner_api.get("/api/me/").data["restaurant"]["id"], result.data["id"])

        restaurant_url = f"/api/main-admin/restaurants/{result.data['id']}/"
        details = self.api.patch(restaurant_url, {"contact_phone": "+91 00000 11111"}, format="json")
        self.assertEqual(details.status_code, 200, details.data)

        owner_url = f"/api/main-admin/owners/{result.data['owner']['id']}/"
        updated = self.api.patch(owner_url, {
            "email": "owner@example.net", "is_active": True,
            "first_name": "Anaya",
        }, format="json")
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(owner_api.get("/api/me/").status_code, 200)
        disabled = self.api.patch(owner_url, {"is_active": False}, format="json")
        self.assertEqual(disabled.status_code, 200, disabled.data)
        self.assertEqual(owner_api.get("/api/me/").status_code, 401)
        listed = self.api.get("/api/main-admin/restaurants/").data["results"][0]
        self.assertEqual(listed["contact_phone"], "+91 00000 11111")
        self.assertEqual(listed["owner"]["first_name"], "Anaya")
        self.assertEqual(listed["owner"]["last_name"], "Rao")
        self.assertFalse(listed["owner"]["is_active"])
