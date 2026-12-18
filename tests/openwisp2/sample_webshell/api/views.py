"""Demonstrate overriding a Web Shell API view."""

from openwisp_webshell.api.views import (
    OrganizationWebshellSettingsView as BaseOrganizationWebshellSettingsView,
)


class OrganizationWebshellSettingsView(BaseOrganizationWebshellSettingsView):
    pass


organization_settings = OrganizationWebshellSettingsView.as_view()
