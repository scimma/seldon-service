"""Django settings for the SELDON service.

Framework settings, plus the read API's request budget and limits, which are
read per request. The service's other settings are
``SELDON_``-prefixed pydantic settings under ``seldon.config``.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from seldon.config.api import load_api_settings


def resolve_app_version() -> str:
    """Resolve ``APP_VERSION`` from the environment.

    The ``or`` form makes an empty ``APP_VERSION=`` fall back too, so a
    deployment that fails to template the value cannot impersonate a release.

    Returns:
        The value of ``APP_VERSION`` from the environment, or ``local`` when
        unset or empty.
    """
    return os.environ.get("APP_VERSION") or "local"


APP_VERSION = resolve_app_version()


def resolve_site_preview() -> bool:
    """Resolve ``SELDON_SITE_PREVIEW``, which marks the site as a preview.

    A deployment that shows the pages before they are ready for wide use
    sets it to ``true``; the header and the Home page then say so. Unset or
    empty is off, so a deployment that does not set it shows no marker.

    Returns:
        Whether the site is marked as a preview.

    Raises:
        ImproperlyConfigured: The value is neither ``true`` nor ``false``.
    """
    value = (os.environ.get("SELDON_SITE_PREVIEW") or "false").lower()
    if value not in ("true", "false"):
        raise ImproperlyConfigured(
            f"SELDON_SITE_PREVIEW must be true or false, not {value!r}"
        )
    return value == "true"


SITE_PREVIEW = resolve_site_preview()

# The address the pages' "Contact support" link writes to, shared with
# SCiMMA's other services.
SUPPORT_EMAIL = os.environ.get("SELDON_SUPPORT_EMAIL") or "support@scimma.org"

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    "SECRET_KEY", "django-insecure-seldon-local-development-only-not-a-real-key"
)

DEBUG = os.environ.get("DJANGO_DEBUG", "false").lower() == "true"

ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "seldon",
    "seldon.web",
]

# WhiteNoise serves the collected static files, the vendored Plotly.js among
# them, from the image: no CDN and no separate file server.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "seldon_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["seldon.web.context_processors.site"]},
    }
]

STATIC_URL = "static/"

# Outside /app, so the development stack's bind mount of the source over
# /app does not hide the files the image collected at build time.
STATIC_ROOT = Path(os.environ.get("DJANGO_STATIC_ROOT") or "/srv/seldon/static")

# Hashed names let WhiteNoise mark files cacheable forever; compressed copies
# are served to clients that accept them.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

WSGI_APPLICATION = "seldon_project.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ.get("DATABASE_HOST") or "db",
        "PORT": os.environ.get("DATABASE_PORT") or "5432",
        "NAME": os.environ.get("DATABASE_NAME") or "seldon",
        "USER": os.environ.get("DATABASE_USER") or "seldon",
        "PASSWORD": os.environ.get("DATABASE_PASSWORD", ""),
        "TEST": {"NAME": os.environ.get("DATABASE_TEST_NAME") or None},
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "loggers": {
        "seldon": {
            "handlers": ["console"],
            "level": os.environ.get("SELDON_LOG_LEVEL", "INFO"),
        },
    },
}


def resolve_api_budget() -> float:
    """Resolve the read API's per-request time budget from the environment.

    It bounds both each database statement (Postgres's ``statement_timeout``)
    and the request's wall-clock time.

    Returns:
        ``SELDON_API_REQUEST_BUDGET_SECONDS``, or 5 seconds when unset or
        empty.

    Raises:
        ImproperlyConfigured: If the value is not a positive number.
    """
    text = os.environ.get("SELDON_API_REQUEST_BUDGET_SECONDS") or "5"
    try:
        budget = float(text)
    except ValueError:
        budget = 0.0
    if not budget > 0 or budget == float("inf"):
        raise ImproperlyConfigured(
            "SELDON_API_REQUEST_BUDGET_SECONDS must be a positive number of seconds"
        )
    return budget


API_REQUEST_BUDGET_SECONDS = resolve_api_budget()

# The API's and the chat tools' caps, each a SELDON_ variable.
API_LIMITS = load_api_settings()
