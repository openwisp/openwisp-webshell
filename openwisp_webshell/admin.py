from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.urls import path
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_http_methods
from swapper import load_model

from openwisp_webshell import settings as app_settings
from openwisp_webshell.permissions import has_webshell_permission

Device = load_model("config", "Device")
DeviceConnection = load_model("connection", "DeviceConnection")
Organization = load_model("openwisp_users", "Organization")
OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")


class WebshellSettingsInline(admin.StackedInline):
    model = OrganizationWebshellSettings
    extra = 0
    max_num = 1

    def get_extra(self, request, obj=None, **kwargs):
        if (
            obj
            and not OrganizationWebshellSettings.objects.filter(
                organization=obj
            ).exists()
        ):
            return 1
        return 0

    def has_delete_permission(self, request, obj=None):
        return False


class WebshellDeviceAdminMixin:
    def render_change_form(self, request, context, *args, **kwargs):
        context["webshell_parent_template"] = self.webshell_parent_template
        device = context.get("original")
        can_open = bool(device and has_webshell_permission(request.user, device))
        context["webshell_can_open"] = can_open
        # Match Controller's SSH candidates without probing the connection.
        context["webshell_has_connection"] = bool(
            can_open
            and DeviceConnection.objects.filter(
                device=device,
                enabled=True,
                credentials__connector=(
                    "openwisp_controller.connection.connectors.ssh.Ssh"
                ),
            ).exists()
        )
        return super().render_change_form(request, context, *args, **kwargs)

    def get_urls(self):
        custom_urls = [
            path(
                "<uuid:device_id>/webshell/",
                self.admin_site.admin_view(self.open_terminal),
                name="config_device_open_terminal",
            )
        ]
        return custom_urls + super().get_urls()

    @method_decorator(require_http_methods(["GET", "POST"]))
    def open_terminal(self, request, device_id):
        device = self.get_object(request, device_id)
        if device is None:
            raise Http404
        # Hide devices outside the manager's organizations, as Controller does.
        if not request.user.is_superuser and not request.user.is_manager(
            device.organization_id
        ):
            raise Http404
        if not has_webshell_permission(request.user, device):
            raise PermissionDenied
        context = {
            **self.admin_site.each_context(request),
            "device": device,
            "opts": self.model._meta,
            "autostart": request.method == "POST",
        }
        return render(request, "webshell/terminal.html", context)


def register_device_admin():
    """
    Add the Web Shell button without replacing installed Device admin extensions.

    This subclasses the admin registered after autodiscovery, so integrations such
    as openwisp-monitoring keep their list columns and other admin settings.
    """
    if not app_settings.CONFIGURED or not admin.site.is_registered(Device):
        return

    base_device_admin = admin.site._registry[Device].__class__
    if issubclass(base_device_admin, WebshellDeviceAdminMixin):
        return

    media_css = dict(getattr(base_device_admin.Media, "css", {}))
    media_css["all"] = tuple(media_css.get("all", ())) + (
        "webshell/css/change-form.css",
    )

    class DeviceAdmin(WebshellDeviceAdminMixin, base_device_admin):
        list_display = list(base_device_admin.list_display)
        # Select Web Shell explicitly because Controller is earlier in app order.
        # Extend the registered admin's template to preserve Monitoring and others.
        webshell_parent_template = (
            base_device_admin.change_form_template
            or "admin/config/device/change_form.html"
        )
        change_form_template = "webshell/admin/change_form.html"

        class Media(base_device_admin.Media):
            css = media_css

    admin.site.unregister(Device)
    admin.site.register(Device, DeviceAdmin)


def register_organization_inline():
    if not app_settings.CONFIGURED or not admin.site.is_registered(Organization):
        return
    organization_admin = admin.site._registry[Organization]
    if WebshellSettingsInline not in organization_admin.inlines:
        inlines = list(organization_admin.inlines)
        config_settings = load_model("config", "OrganizationConfigSettings")
        for index, inline in enumerate(inlines):
            if inline.model is config_settings:
                inlines.insert(index + 1, WebshellSettingsInline)
                break
        else:
            inlines.append(WebshellSettingsInline)
        organization_admin.inlines = inlines
