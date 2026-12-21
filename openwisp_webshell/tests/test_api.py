"""Test organization settings API permissions, validation and URLs."""

from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_webshell.api import views
from openwisp_webshell.api.urls import get_api_urls


class TestOrganizationSettingsApi(CreateConnectionsMixin, TestCase):
    def setUp(self):
        self.organization = self._get_org()
        self.user = self._create_admin()
        self.settings_url = reverse(
            "webshell:organization_settings", args=[self.organization.pk]
        )

    def test_organization_settings_api_respects_management_scope(self):
        manager = self._create_administrator(
            organizations=[self.organization], username="manager"
        )
        unmanaged = self._create_org(name="Unmanaged", slug="unmanaged")
        unmanaged_url = reverse("webshell:organization_settings", args=[unmanaged.pk])
        self.client.force_login(manager)
        self.assertEqual(self.client.get(self.settings_url).status_code, 200)
        response = self.client.patch(
            self.settings_url,
            data='{"enabled": false}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.organization.webshell_settings.refresh_from_db()
        self.assertEqual(self.organization.webshell_settings.enabled, False)
        self.assertEqual(self.client.get(unmanaged_url).status_code, 404)
        self.assertEqual(
            self.client.patch(
                unmanaged_url,
                data='{"enabled": false}',
                content_type="application/json",
            ).status_code,
            404,
        )
        unmanaged.webshell_settings.refresh_from_db()
        self.assertEqual(unmanaged.webshell_settings.enabled, True)

    def test_organization_settings_api_requires_administrator_permission(self):
        self.assertNotEqual(self.client.get(self.settings_url).status_code, 200)
        operator = self._create_operator(
            organizations=[self.organization], username="operator"
        )
        self.client.force_login(operator)
        self.assertEqual(self.client.get(self.settings_url).status_code, 200)
        response = self.client.patch(
            self.settings_url,
            data='{"enabled": false}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.organization.webshell_settings.refresh_from_db()
        self.assertEqual(self.organization.webshell_settings.enabled, True)

    def test_organization_settings_api_validates_enabled(self):
        self.client.force_login(self.user)
        response = self.client.patch(
            self.settings_url,
            data='{"enabled": "invalid"}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.organization.webshell_settings.refresh_from_db()
        self.assertEqual(self.organization.webshell_settings.enabled, True)


class TestApiUrls(SimpleTestCase):
    def test_api_view_can_be_overridden(self):
        def custom_view(request):
            pass

        overridden = get_api_urls(SimpleNamespace(organization_settings=custom_view))
        self.assertIs(overridden[0].url_patterns[0].callback, custom_view)
        defaults = get_api_urls(SimpleNamespace())
        self.assertIs(defaults[0].url_patterns[0].callback, views.organization_settings)
