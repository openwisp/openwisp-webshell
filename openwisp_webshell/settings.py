"""Web Shell settings and their defaults."""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

KNOWN_HOSTS_FILE = getattr(settings, "OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE", None)
CONFIGURED = getattr(settings, "OPENWISP_WEBSHELL_CONFIGURED", True)
ENABLED = getattr(settings, "OPENWISP_WEBSHELL_ENABLED", False)

if ENABLED and not CONFIGURED:
    raise ImproperlyConfigured(
        "OPENWISP_WEBSHELL_CONFIGURED must be True when "
        "OPENWISP_WEBSHELL_ENABLED is True."
    )
