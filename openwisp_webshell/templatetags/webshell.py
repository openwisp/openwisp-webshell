"""Render the Web Shell action on an authorized Controller device page."""

from django import template
from django.urls import reverse

from openwisp_webshell.views import can_open_webshell

register = template.Library()


@register.inclusion_tag("webshell/admin/device_actions.html", takes_context=True)
def webshell_device_actions(context, device):
    request = context["request"]
    return {
        "can_open": can_open_webshell(request.user, device),
        "has_connection": device.webshell_has_connection,
        "action_url": reverse("webshell:open_terminal", args=[device.pk]),
    }
