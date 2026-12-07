"""Add the device admin action and terminal page using Controller access rules."""

from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from swapper import load_model

Device = load_model("config", "Device")


def can_open_webshell(user, device):
    """Require the same organization scope as changing an active device."""
    if not user.is_authenticated or not user.is_active or not user.is_staff:
        return False
    if not user.has_perm("config.change_device"):
        return False
    if device.is_deactivated():
        return False
    return user.is_superuser or user.is_manager(device.organization_id)


@never_cache
@require_http_methods(["GET", "POST"])
@login_required
def open_terminal(request, device_id):
    device = get_object_or_404(Device, pk=device_id)
    # Respond with 404 for devices of unmanaged organizations to avoid
    # disclosing their existence, like Controller's multitenant admin.
    if not request.user.is_superuser and not request.user.is_manager(
        device.organization_id
    ):
        raise Http404
    if not can_open_webshell(request.user, device):
        raise PermissionDenied
    # The device action uses a CSRF-protected POST to start immediately. A
    # bookmarked GET renders the page without opening an SSH session.
    context = {
        **admin.site.each_context(request),
        "device": device,
        "autostart": request.method == "POST",
    }
    return render(request, "webshell/terminal.html", context)
