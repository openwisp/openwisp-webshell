"""Web Shell settings and their defaults."""

from django.conf import settings

KNOWN_HOSTS_FILE = getattr(settings, "OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE", None)
