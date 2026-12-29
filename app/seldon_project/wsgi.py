"""WSGI config for the SELDON service.

It exposes the WSGI callable as a module-level variable named ``application``.
Only the web server loads this module, so it is where the one setting only the
web server needs is required: the public address used in links. The consumer,
forecasters and scheduled jobs start without it.
"""

import os

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "seldon_project.settings")

if settings.API_LIMITS.public_base_url is None:
    raise ImproperlyConfigured(
        "SELDON_PUBLIC_BASE_URL must be set to the address the web server is "
        "reached at, such as https://seldon.example.org"
    )

application = get_wsgi_application()
