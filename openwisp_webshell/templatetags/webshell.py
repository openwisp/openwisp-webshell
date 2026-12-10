"""Render the Web Shell action on an authorized Controller device page."""

from django import template
from django.urls import reverse

from openwisp_webshell.permissions import has_webshell_permission

register = template.Library()


@register.inclusion_tag("webshell/admin/device_actions.html", takes_context=True)
def webshell_device_actions(context, device):
    request = context["request"]
    return {
        "can_open": has_webshell_permission(request.user, device),
        "has_connection": device.webshell_has_connection,
        "action_url": reverse("admin:config_device_open_terminal", args=[device.pk]),
    }
