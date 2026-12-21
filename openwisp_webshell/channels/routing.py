"""Expose terminal WebSocket routes for the project's ASGI application."""

from django.urls import path

from .. import settings as app_settings
from .consumers import TerminalConsumer


def get_routes():
    if not app_settings.CONFIGURED:
        return []
    return [
        path("ws/webshell/<uuid:device_id>/", TerminalConsumer.as_asgi()),
    ]
