"""Validate deployment settings before Django opens a database or handles a request."""
import re
from ipaddress import IPv4Address, IPv6Address
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key


def production_mode(env):
    mode = env.get("DJANGO_ENV", "development").strip().lower()
    if mode not in {"development", "production"}:
        raise ImproperlyConfigured("DJANGO_ENV must be development or production.")
    return mode == "production"


def secret_key(env, base_dir, production):
    key = env.get("DJANGO_SECRET_KEY", "")
    if production:
        if len(key.strip()) < 50 or len(set(key)) < 5 or key.startswith("django-insecure-"):
            raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a strong, unique production key.")
        return key
    if key.strip():
        return key
    path = base_dir / ".django-secret"
    if not path.exists():
        with path.open("x", encoding="ascii") as stream:
            stream.write(get_random_secret_key())
    return path.read_text(encoding="ascii").strip()


def _valid_host(host):
    if not host or len(host) > 253:
        return False
    try:
        if ":" in host:
            IPv6Address(host)
        elif re.fullmatch(r"[0-9.]+", host):
            IPv4Address(host)
        else:
            return all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in host.split("."))
    except ValueError:
        return False
    return True


def allowed_hosts(env, production):
    default = "" if production else "localhost,127.0.0.1,[::1]"
    hosts = [value.strip().lower() for value in env.get("DJANGO_ALLOWED_HOSTS", default).split(",")]
    if not all(hosts) or (production and "*" in hosts):
        raise ImproperlyConfigured("Set DJANGO_ALLOWED_HOSTS to a list of permitted hostnames.")
    for host in hosts:
        if host == "*":
            continue
        ipv6 = host.startswith("[") and host.endswith("]") and ":" in host
        if (":" in host and not ipv6) or not _valid_host(host[1:-1] if ipv6 else host.removeprefix(".")):
            raise ImproperlyConfigured("Use hostnames or IP addresses without ports in DJANGO_ALLOWED_HOSTS.")
    return list(dict.fromkeys(hosts))


def menu_origin(value, production):
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in ({"https"} if production else {"https", "http"})
            and _valid_host(parsed.hostname) and parsed.port != 0 and parsed.username is None
            and not parsed.netloc.endswith(":")
            and parsed.path in {"", "/"} and not any(c in value for c in "?#\\")
            and not any(c.isspace() or ord(c) < 32 for c in value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ImproperlyConfigured("MENU_BASE_URL must be a customer origin. Use HTTPS in production.")
    return value.rstrip("/")


def database(env, base_dir, production):
    if not env.get("POSTGRES_DB"):
        if production:
            raise ImproperlyConfigured("Set POSTGRES_DB and PostgreSQL credentials for production.")
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": base_dir / "db.sqlite3",
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 10},
        }
    for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        if not env.get(name, "").strip():
            raise ImproperlyConfigured(f"Set {name} to use PostgreSQL.")
    sslmode = env.get("POSTGRES_SSLMODE", "verify-full" if production else "prefer")
    secure_modes = {"verify-ca", "verify-full", "require"}
    if sslmode not in secure_modes and (production or sslmode not in {"prefer", "allow", "disable"}):
        raise ImproperlyConfigured("Invalid POSTGRES_SSLMODE. Production requires TLS.")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env["POSTGRES_DB"],
        "USER": env["POSTGRES_USER"],
        "PASSWORD": env["POSTGRES_PASSWORD"],
        "HOST": env.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": env.get("POSTGRES_PORT", "5432"),
        "OPTIONS": {"sslmode": sslmode},
    }
