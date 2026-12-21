"""Run the Web Shell tests against the example extended model."""

from uuid import uuid4

from django.urls import resolve, reverse
from swapper import load_model

from openwisp_webshell.tests.test_admin import (
    TestTerminalAuthorization as BaseTestTerminalAuthorization,
)
from openwisp_webshell.tests.test_api import TestApiUrls as BaseTestApiUrls
from openwisp_webshell.tests.test_api import (
    TestOrganizationSettingsApi as BaseTestOrganizationSettingsApi,
)
from openwisp_webshell.tests.test_receivers import (
    TestAuthorizationReceivers as BaseTestAuthorizationReceivers,
)
from openwisp_webshell.tests.test_selenium import (
    TestDeviceChangePageWebShellButton as BaseTestDeviceChangePageWebShellButton,
)
from openwisp_webshell.tests.test_selenium import TestWebShell as BaseTestWebShell
from openwisp_webshell.tests.test_selenium import (
    TestWebShellEndToEnd as BaseTestWebShellEndToEnd,
)
from openwisp_webshell.tests.test_settings import TestEnablement as BaseTestEnablement
from openwisp_webshell.tests.test_ssh import TestSSHAdapter as BaseTestSSHAdapter
from openwisp_webshell.tests.test_websockets import (
    TestTerminalProtocol as BaseTestTerminalProtocol,
)
from openwisp_webshell.tests.test_websockets import (
    TestWebSocketAuthorization as BaseTestWebSocketAuthorization,
)

from .api import views as custom_api_views

OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")


class TestTerminalAuthorization(BaseTestTerminalAuthorization):
    def test_extended_settings_field_appears_in_organization_admin(self):
        settings = OrganizationWebshellSettings.objects.get(organization=self.org)
        settings.details = "Example organization"
        settings.save()
        self.client.force_login(self.user)
        url = reverse("admin:openwisp_users_organization_change", args=[self.org.pk])
        response = self.client.get(url)
        self.assertContains(response, 'value="Example organization"')


class TestOrganizationSettingsApi(BaseTestOrganizationSettingsApi):
    pass


class TestApiUrls(BaseTestApiUrls):
    def test_project_routes_to_custom_settings_view(self):
        url = reverse(
            "webshell:organization_settings",
            kwargs={"organization_pk": uuid4()},
        )
        self.assertIs(
            resolve(url).func.cls, custom_api_views.OrganizationWebshellSettingsView
        )


class TestAuthorizationReceivers(BaseTestAuthorizationReceivers):
    pass


class TestEnablement(BaseTestEnablement):
    def test_extended_settings_field_is_saved(self):
        settings = OrganizationWebshellSettings.objects.get(
            organization=self.organization
        )
        settings.details = "Example organization"
        settings.save()
        settings.refresh_from_db()
        self.assertEqual(settings.details, "Example organization")
        self.assertEqual(settings._meta.app_label, "sample_webshell")


class TestSSHAdapter(BaseTestSSHAdapter):
    pass


class TestTerminalProtocol(BaseTestTerminalProtocol):
    pass


class TestWebSocketAuthorization(BaseTestWebSocketAuthorization):
    pass


class TestWebShell(BaseTestWebShell):
    pass


class TestWebShellEndToEnd(BaseTestWebShellEndToEnd):
    pass


class TestDeviceChangePageWebShellButton(BaseTestDeviceChangePageWebShellButton):
    pass


# Django would otherwise discover the imported base classes a second time.
del BaseTestTerminalAuthorization, BaseTestOrganizationSettingsApi, BaseTestApiUrls
del BaseTestAuthorizationReceivers, BaseTestEnablement, BaseTestSSHAdapter
del BaseTestTerminalProtocol, BaseTestWebSocketAuthorization
del BaseTestWebShell, BaseTestWebShellEndToEnd, BaseTestDeviceChangePageWebShellButton
