"""Expose terminal WebSocket routes for the project's ASGI application."""

from django.urls import path

from .consumers import TerminalConsumer


def get_routes():
    return [
        path("ws/webshell/<uuid:device_id>/", TerminalConsumer.as_asgi()),
    ]
