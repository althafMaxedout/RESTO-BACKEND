from django.contrib.admin.models import ADDITION, LogEntry
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from restaurant.models import Restaurant, User


class OverviewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.actor = User.objects.create_superuser("platform")
        self.client.force_authenticate(self.actor)
        self.url = "/api/main-admin/"
        self.listing = self.url + "restaurants/"

    def restaurant(self, name, **fields):
        return Restaurant.objects.create(name=name, address="North", latitude=0, longitude=0, radius_m=20, **fields)

    def test_whole_platform_and_real_dates(self):
        first = self.restaurant("A", accepting_orders=False)
        other = self.restaurant("B")
        User.objects.create_user("admin", restaurant=first, role="admin", is_active=False)
        User.objects.create_user("owner", restaurant=other, role="admin", email="owner@example.org",
                                 first_name="Ada", last_name="Rao")
        User.objects.create_user("till", restaurant=other, role="cashier", email="till@example.org")
        for _ in range(2):
            LogEntry.objects.log_actions(user_id=self.actor.pk, queryset=[other], action_flag=ADDITION)
        for i in range(50):
            self.restaurant(f"Venue {i}")
        summary = self.client.get(self.url + "overview/").json()
        self.assertEqual(summary["total"], 52)
        self.assertEqual(summary["enabled"], 51)
        self.assertEqual(summary["active"], 1)
        self.assertEqual(summary["disabled"], 1)
        self.assertEqual(summary["coverage"], 1)
        self.assertEqual(summary["registrations"], {timezone.localdate().isoformat(): 1})
        self.assertEqual([r["id"] for r in summary["recent"]], [other.pk])
        self.assertTrue(summary["recent"][0]["registered_at"])
        self.assertEqual(self.client.get(self.listing, {"sort": "recent", "page_size": 1}).data["results"][0]["id"], other.pk)
        self.assertIsNone(self.client.get(self.listing).data["results"][0]["registered_at"])
        for query, count in [({"search": "Ada Rao"}, 1), ({"search": "OWNER@"}, 1), ({"search": "till@"}, 0), ({"access": "unassigned"}, 50),
                             ({"access": "disabled", "ordering": "paused"}, 1), ({"access": "assigned"}, 2)]:
            self.assertEqual(self.client.get(self.listing, query).data["count"], count)
        self.assertEqual(self.client.get(self.listing, {"access": "invalid"}).status_code, 400)

    def test_access_and_missing_history(self):
        self.assertEqual(self.client.get(self.url + "overview/").data["total"], 0)
        restaurant = self.restaurant("Legacy", contact_phone="12345")
        self.assertEqual(self.client.get(self.listing, {"search": "345"}).data["count"], 1)
        summary = self.client.get(self.url + "overview/").data
        self.assertEqual(summary["coverage"], 0)
        self.assertFalse(summary["registrations"])
        self.assertIsNone(summary["recent"][0]["registered_at"])
        owner = User.objects.create_user("admin", role="admin", restaurant=restaurant)
        self.client.force_authenticate(owner)
        self.assertEqual(self.client.get(self.url + "overview/").status_code, 403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url + "overview/").status_code, 401)
