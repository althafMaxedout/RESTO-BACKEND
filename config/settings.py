import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from . import environment

BASE_DIR = Path(__file__).resolve().parent.parent
# Keep shell and deployment settings authoritative. Treat dollar signs in secrets literally.
if not environment.production_mode(os.environ):
    load_dotenv(BASE_DIR / ".env", override=False, interpolate=False, encoding="utf-8-sig")

PRODUCTION = environment.production_mode(os.environ)
DEBUG = not PRODUCTION and os.getenv("DJANGO_DEBUG") == "1"
SECRET_KEY = environment.secret_key(os.environ, BASE_DIR, PRODUCTION)
ALLOWED_HOSTS = environment.allowed_hosts(os.environ, PRODUCTION)
MENU_BASE_URL = environment.menu_origin(os.getenv("MENU_BASE_URL", ""), PRODUCTION)
# Default for loopback requests only, matching customer/vite.config.js.
LOCAL_MENU_BASE_URL = "http://127.0.0.1:5173"
SECURE_SSL_REDIRECT = SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = PRODUCTION
SECURE_HSTS_SECONDS = 3600 if PRODUCTION else 0
SECURE_REFERRER_POLICY = "same-origin"

INSTALLED_APPS = [
    "config.apps.PlatformAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "restaurant",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.private_api_responses",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "restaurant" / "main_admin" / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {
        "context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ],
    },
}]

DATABASES = {"default": environment.database(os.environ, BASE_DIR, PRODUCTION)}

AUTH_USER_MODEL = "restaurant.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + name}
    for name in (
        "UserAttributeSimilarityValidator", "MinimumLengthValidator",
        "CommonPasswordValidator", "NumericPasswordValidator",
    )
]
LANGUAGE_CODE = "en-in"
TIME_ZONE = os.getenv("TIME_ZONE", "Asia/Kolkata")
# Initial currency for new restaurants. Existing restaurants keep their stored currency.
RESTAURANT_CURRENCY = os.getenv("RESTAURANT_CURRENCY", "INR").strip().upper()
if len(RESTAURANT_CURRENCY) != 3 or not RESTAURANT_CURRENCY.isascii() or not RESTAURANT_CURRENCY.isalpha():
    raise ImproperlyConfigured("RESTAURANT_CURRENCY must be a three-letter currency code.")
USE_I18N = USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_AUTHENTICATION_CLASSES": ["restaurant.access.StaffToken"],
    "DEFAULT_PERMISSION_CLASSES": ["restaurant.access.IsStaff"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_THROTTLE_RATES": {"login": "10/minute", "guest": "120/minute"},
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Restaurant API",
    "DESCRIPTION": (
        "Use **POST /api/auth/login/** with a restaurant admin or cashier account. "
        "Copy the returned token. Click **Authorize** and enter `Token <your-token>`. "
        "Test your login with **GET /api/me/**. "
        "Requests here use the current database and can change real data."
    ),
    "VERSION": "1.0.0",
    "TAGS": [
        {"name": "Main admin API", "description": "Sign in as a platform superuser and manage restaurant accounts."},
        {"name": "Staff login", "description": "Sign in, check your role, and sign out."},
        {
            "name": "Admin API",
            "description": "Manage cashier accounts, menu products, tables, table QR codes, and sales.",
        },
        {
            "name": "Cashier API",
            "description": "Manage products, view seat occupancy, process orders, and record payments. "
            "Restaurant admins can also use these operations.",
        },
        {"name": "Customer API", "description": "Scan a table QR code and choose a seat to view the menu and manage a visit."},
    ],
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_AUTHENTICATION": [],
    "SCHEMA_PATH_PREFIX": r"/api/",
    "COMPONENT_SPLIT_REQUEST": True,
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "persistAuthorization": False,
        "validatorUrl": None,
        "defaultModelsExpandDepth": -1,
        "filter": True,
    },
    "ENUM_NAME_OVERRIDES": {
        "BillStatus": "restaurant.models.Order.Status",
        "RoundStatus": "restaurant.models.Round.Status",
        "PaymentMethod": "restaurant.models.Order.Method",
    },
}
