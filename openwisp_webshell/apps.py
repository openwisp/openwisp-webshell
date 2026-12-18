"""Register the Web Shell module with Django."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class WebshellConfig(AppConfig):
    name = "openwisp_webshell"
    label = "webshell"
    verbose_name = _("Web Shell")
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        from django.db.models.signals import post_save
        from swapper import load_model

        from . import settings as app_settings
        from .admin import register_device_admin, register_organization_inline
        from .receivers import (
            create_organization_settings,
            register_authorization_receivers,
        )

        register_device_admin()
        register_organization_inline()
        if app_settings.CONFIGURED:
            register_authorization_receivers()
        post_save.connect(
            create_organization_settings,
            sender=load_model("openwisp_users", "Organization"),
            dispatch_uid="webshell.create_organization_settings",
        )
