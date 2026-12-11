from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef
from django.http import Http404
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods
from swapper import load_model

from openwisp_webshell.permissions import has_webshell_permission

Device = load_model("config", "Device")
DeviceConnection = load_model("connection", "DeviceConnection")


class WebshellDeviceAdminMixin:
    def get_list_display(self, request):
        """
        Show a Web Shell button beside the device IP when access is allowed.
        """
        fields = list(super().get_list_display(request))
        if "ip" not in fields:
            return fields

        def ip_with_webshell(device):
            ip = self.ip(device)
            if (
                not ip
                or not has_webshell_permission(request.user, device)
                or not device.webshell_has_connection
            ):
                return ip
            terminal_url = reverse(
                "admin:config_device_open_terminal", args=[device.pk]
            )
            return format_html(
                '<span class="webshell-ip">{}'
                '<button type="button" class="toggle-btn webshell-changelist-button" '
                'data-webshell-url="{}" data-csrf-token="{}" '
                'aria-label="{}" title="{}">'
                '<span class="webshell-changelist-glyph" aria-hidden="true"></span>'
                "</button></span>",
                ip,
                terminal_url,
                get_token(request),
                _("Open Web Shell"),
                _("Open Web Shell"),
            )

        ip_with_webshell.short_description = getattr(
            self.ip, "short_description", _("IP address")
        )
        ip_with_webshell.admin_order_field = getattr(self.ip, "admin_order_field", None)
        fields[fields.index("ip")] = ip_with_webshell
        return fields

    def render_change_form(self, request, context, *args, **kwargs):
        context["webshell_parent_template"] = self.webshell_parent_template
        device = context.get("original")
        context["webshell_can_open"] = bool(
            device and has_webshell_permission(request.user, device)
        )
        return super().render_change_form(request, context, *args, **kwargs)

    def get_queryset(self, request):
        # Match Controller's SSH candidates without probing each device on page load.
        return (
            super()
            .get_queryset(request)
            .annotate(
                webshell_has_connection=Exists(
                    DeviceConnection.objects.filter(
                        device_id=OuterRef("pk"),
                        enabled=True,
                        credentials__connector=(
                            "openwisp_controller.connection.connectors.ssh.Ssh"
                        ),
                    )
                )
            )
        )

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
            "autostart": request.method == "POST",
        }
        return render(request, "webshell/terminal.html", context)


def register_device_admin():
    """
    Add the Web Shell button without replacing installed Device admin extensions.

    This subclasses the admin registered after autodiscovery, so integrations such
    as openwisp-monitoring keep their list columns and other admin settings.
    """
    if not admin.site.is_registered(Device):
        return

    base_device_admin = admin.site._registry[Device].__class__
    if issubclass(base_device_admin, WebshellDeviceAdminMixin):
        return

    media_css = dict(getattr(base_device_admin.Media, "css", {}))
    media_css["all"] = tuple(media_css.get("all", ())) + (
        "webshell/css/changelist.css",
    )
    media_js = tuple(getattr(base_device_admin.Media, "js", ()))
    if "admin/js/jquery.init.js" not in media_js:
        media_js = ("admin/js/jquery.init.js",) + media_js
    media_js += ("webshell/js/changelist.js",)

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
            js = media_js

    admin.site.unregister(Device)
    admin.site.register(Device, DeviceAdmin)
