from django.contrib import admin
from django.urls import path

from . import views

app_name = "webshell"

urlpatterns = [
    path(
        "config/device/<uuid:device_id>/webshell/",
        admin.site.admin_view(views.open_terminal),
        name="open_terminal",
    ),
]
