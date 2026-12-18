"""URL patterns for organization Web Shell settings."""

from django.urls import include, path

from . import views

app_name = "webshell"


def get_api_urls(api_views=views):
    def get_view(name):
        return getattr(api_views, name, getattr(views, name))

    return [
        path(
            "webshell/",
            include(
                [
                    path(
                        "organization/<uuid:organization_pk>/settings/",
                        get_view("organization_settings"),
                        name="organization_settings",
                    ),
                ]
            ),
        ),
    ]


urlpatterns = get_api_urls()
