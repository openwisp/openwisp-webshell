"""Use Django host validation and authentication for terminal WebSockets."""

from threading import BoundedSemaphore

from channels.auth import AuthMiddlewareStack
from channels.routing import URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.urls import path, re_path

from .consumers import CLOSE_BUSY, TerminalConsumer

SESSION_LIMIT = 8


def limit_sessions(application):
    slots = BoundedSemaphore(SESSION_LIMIT)

    async def limited(scope, receive, send):
        if not slots.acquire(blocking=False):
            event = await receive()
            if event["type"] == "websocket.connect":
                # This response is independent of device existence and user identity.
                await send({"type": "websocket.accept"})
                await send(
                    {
                        "type": "websocket.send",
                        "text": '{"status":"error","reason":"busy"}',
                    }
                )
                await send({"type": "websocket.close", "code": CLOSE_BUSY})
            return
        try:
            await application(scope, receive, send)
        finally:
            slots.release()

    return limited


def terminal_application():
    return AllowedHostsOriginValidator(
        limit_sessions(
            AuthMiddlewareStack(
                URLRouter([path("<uuid:device_id>/", TerminalConsumer.as_asgi())])
            )
        )
    )


def get_routes():
    # Keep the wrappers around this route when combined with other modules.
    return [re_path(r"^ws/webshell/", terminal_application())]
