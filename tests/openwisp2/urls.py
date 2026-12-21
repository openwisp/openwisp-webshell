import os

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path, reverse_lazy
from django.views.generic import RedirectView

from openwisp_users.api.urls import get_api_urls
from openwisp_webshell.urls import get_urls as get_webshell_urls

from .sample_webshell.api import views as webshell_api_views

redirect_view = RedirectView.as_view(url=reverse_lazy("admin:index"))

if os.environ.get("SAMPLE_APP"):
    webshell_urls = get_webshell_urls(webshell_api_views)
else:
    webshell_urls = "openwisp_webshell.urls"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", redirect_view, name="index"),
    path("", include("openwisp_controller.urls")),
    path("api/v1/", include((get_api_urls(), "users"), namespace="users")),
    path("api/v1/", include("openwisp_utils.api.urls")),
    path("", include(webshell_urls)),
]
urlpatterns += staticfiles_urlpatterns()
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG and "debug_toolbar" in settings.INSTALLED_APPS:
    import debug_toolbar

    urlpatterns.append(path("__debug__/", include(debug_toolbar.urls)))
