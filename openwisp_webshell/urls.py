"""Register the Web Shell API and support downstream view overrides."""

from django.urls import include, path

from .api import views as api_views
from .api.urls import get_api_urls


def get_urls(api_views=api_views):
    return [
        path(
            "api/v1/",
            include((get_api_urls(api_views), "webshell"), namespace="webshell"),
        ),
    ]


urlpatterns = get_urls()
