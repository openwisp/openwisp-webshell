"""Register the Web Shell module with Django."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class WebshellConfig(AppConfig):
    name = "openwisp_webshell"
    label = "webshell"
    verbose_name = _("Web Shell")
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        from .admin import register_device_admin
        from .receivers import register_authorization_receivers

        register_device_admin()
        register_authorization_receivers()
