from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application
from django.urls import re_path

django_asgi_app = get_asgi_application()

from openwisp_controller.routing import get_routes  # noqa: E402
from openwisp_webshell.channels.routing import (  # noqa: E402
    get_routes as get_webshell_routes,
)

application = ProtocolTypeRouter(
    {
        "websocket": URLRouter(
            get_webshell_routes()
            + [
                re_path(
                    r"^",
                    AllowedHostsOriginValidator(
                        AuthMiddlewareStack(URLRouter(get_routes()))
                    ),
                ),
            ]
        ),
        "http": django_asgi_app,
    }
)
