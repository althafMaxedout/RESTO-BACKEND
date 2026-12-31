"""JSON-lines test client for the main-admin Playwright checks. No listening socket."""

import json
import os
from pathlib import Path
import sys

import django
from django.conf import settings
from django.core.management import call_command

from config.environment import database


def main():
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    settings.DATABASES["default"] = dict(database({}, Path.cwd(), False), NAME=":memory:")
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.SECURE_SSL_REDIRECT = False
    settings.DEBUG = False
    django.setup()
    from django.db import connection
    from rest_framework.test import APIClient
    from restaurant.models import User

    if connection.vendor != "sqlite" or connection.settings_dict["NAME"] != ":memory:":
        raise RuntimeError("Browser checks require in-memory SQLite.")
    call_command("migrate", interactive=False, verbosity=0)
    User.objects.create_superuser("platform", password=os.environ.pop("PLATFORM_TEST_SECRET"))
    client = APIClient()
    for line in sys.stdin:
        request = json.loads(line)
        if not request["url"].startswith("/api/main-admin/"):
            raise ValueError("Expected a platform URL")
        result = client.generic(
            request["method"], request["url"], data=request["data"] or "",
            content_type="application/json", HTTP_AUTHORIZATION=request["auth"],
        )
        print(json.dumps({"id": request["id"], "status": result.status_code,
                          "body": result.content.decode("utf8")}), flush=True)


if __name__ == "__main__":
    main()
