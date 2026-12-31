from pathlib import Path
from secrets import token_urlsafe

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config import environment


class EnvironmentTests(SimpleTestCase):
    def test_development_defaults_and_normalization(self):
        self.assertFalse(environment.production_mode({}))
        self.assertEqual(environment.allowed_hosts({}, False), ["localhost", "127.0.0.1", "[::1]"])
        hosts = {"DJANGO_ALLOWED_HOSTS": " Cafe.Example, cafe.example , .staff.example, [::1]"}
        self.assertEqual(environment.allowed_hosts(hosts, True), ["cafe.example", ".staff.example", "[::1]"])
        self.assertEqual(environment.menu_origin("http://127.0.0.1:5173/", False), "http://127.0.0.1:5173")
        self.assertEqual(environment.menu_origin("https://menu.example/", True), "https://menu.example")
        self.assertEqual(environment.database({}, Path("."), False)["NAME"], Path("db.sqlite3"))

    def test_production_configuration_fails_closed(self):
        self.assertTrue(environment.production_mode({"DJANGO_ENV": " PRODUCTION "}))
        with self.assertRaises(ImproperlyConfigured):
            environment.production_mode({"DJANGO_ENV": "prodution"})
        for key in ("", "too short", "django-insecure-" + token_urlsafe(48)):
            with self.assertRaises(ImproperlyConfigured):
                environment.secret_key({"DJANGO_SECRET_KEY": key}, Path("."), True)
        for host in ("", "*", "example.com,*", "localhost:8000", "https://api.example"):
            with self.subTest(host=host), self.assertRaises(ImproperlyConfigured):
                environment.allowed_hosts({"DJANGO_ALLOWED_HOSTS": host}, True)
        for origin in ("http://menu.example", "https://user@menu.example", "https://menu.example/menu",
                       "https://menu.example?x=1", "https://menu.example:bad", "https://menu.example#qr"):
            with self.subTest(origin=origin), self.assertRaises(ImproperlyConfigured):
                environment.menu_origin(origin, True)

    def test_postgres_requires_credentials_and_production_tls(self):
        configured = {"POSTGRES_DB": "orders", "POSTGRES_USER": "app", "POSTGRES_PASSWORD": token_urlsafe()}
        for key in configured:
            with self.subTest(missing=key), self.assertRaises(ImproperlyConfigured):
                environment.database({**configured, key: ""}, Path("."), True)
        self.assertEqual(environment.database(configured, Path("."), True)["OPTIONS"]["sslmode"], "verify-full")
        with self.assertRaises(ImproperlyConfigured):
            environment.database({**configured, "POSTGRES_SSLMODE": "prefer"}, Path("."), True)
