"""Test organization enablement and project-level availability."""

from importlib import import_module, reload
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import TestCase, override_settings
from swapper import load_model

from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_webshell import settings as app_settings
from openwisp_webshell.channels.routing import get_routes
from openwisp_webshell.permissions import has_webshell_permission

OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")


class TestEnablement(CreateConnectionsMixin, TestCase):
    def setUp(self):
        self.organization = self._get_org()
        self.device = self._create_device(organization=self.organization)
        self.user = self._create_admin()

    def test_new_organization_has_settings_even_when_not_configured(self):
        with patch.object(app_settings, "CONFIGURED", False):
            organization = self._create_org(name="New organization", slug="new-org")
        self.assertEqual(
            OrganizationWebshellSettings.objects.filter(
                organization=organization
            ).exists(),
            True,
        )

    def test_migration_creates_missing_settings(self):
        OrganizationWebshellSettings.objects.filter(
            organization=self.organization
        ).delete()
        existing_org = self._create_org(
            name="Existing setting", slug="existing-setting"
        )
        existing_settings = OrganizationWebshellSettings.objects.get(
            organization=existing_org
        )
        existing_settings.enabled = False
        existing_settings.save(update_fields=["enabled"])
        migration = import_module("openwisp_webshell.migrations.0002_initial_data")
        with patch.object(app_settings, "CONFIGURED", False):
            migration.create_settings(apps, SimpleNamespace(connection=connection))
        self.assertEqual(
            OrganizationWebshellSettings.objects.filter(
                organization=self.organization
            ).exists(),
            True,
        )
        existing_settings.refresh_from_db()
        self.assertEqual(existing_settings.enabled, False)

    def test_missing_settings_use_fallback(self):
        OrganizationWebshellSettings.objects.filter(
            organization=self.organization
        ).delete()
        self.device = type(self.device).objects.get(pk=self.device.pk)
        self.assertEqual(has_webshell_permission(self.user, self.device), True)

    def test_global_availability_overrides_organization_and_superuser(self):
        with patch.object(app_settings, "CONFIGURED", False):
            self.assertEqual(has_webshell_permission(self.user, self.device), False)
            self.assertEqual(get_routes(), [])

    def test_default_settings_disable_organization_access(self):
        with override_settings(
            OPENWISP_WEBSHELL_CONFIGURED=True, OPENWISP_WEBSHELL_ENABLED=False
        ):
            reload(app_settings)
            self.assertEqual(app_settings.CONFIGURED, True)
            self.assertEqual(app_settings.ENABLED, False)
        reload(app_settings)

    def test_invalid_project_settings_are_rejected(self):
        with override_settings(
            OPENWISP_WEBSHELL_CONFIGURED=False, OPENWISP_WEBSHELL_ENABLED=True
        ):
            with self.assertRaises(ImproperlyConfigured):
                reload(app_settings)
        reload(app_settings)

    def test_fallback_changes_for_existing_and_missing_settings(self):
        field = OrganizationWebshellSettings._meta.get_field("enabled")
        with patch.object(field, "fallback", False):
            self.device = type(self.device).objects.get(pk=self.device.pk)
            self.assertEqual(has_webshell_permission(self.user, self.device), False)
            OrganizationWebshellSettings.objects.filter(
                organization=self.organization
            ).delete()
            self.device = type(self.device).objects.get(pk=self.device.pk)
            self.assertEqual(has_webshell_permission(self.user, self.device), False)
        self.device = type(self.device).objects.get(pk=self.device.pk)
        self.assertEqual(has_webshell_permission(self.user, self.device), True)

    def test_organization_can_override_each_project_default(self):
        field = OrganizationWebshellSettings._meta.get_field("enabled")
        org_settings = OrganizationWebshellSettings.objects.get(
            organization=self.organization
        )
        with patch.object(field, "fallback", False):
            org_settings.enabled = True
            org_settings.save(update_fields=["enabled"])
            self.device = type(self.device).objects.get(pk=self.device.pk)
            self.assertEqual(has_webshell_permission(self.user, self.device), True)
        org_settings.enabled = False
        org_settings.save(update_fields=["enabled"])
        self.device = type(self.device).objects.get(pk=self.device.pk)
        self.assertEqual(has_webshell_permission(self.user, self.device), False)

    def test_unconfigured_app_does_not_register_authorization_receivers(self):
        config = apps.get_app_config(OrganizationWebshellSettings._meta.app_label)
        with (
            patch.object(app_settings, "CONFIGURED", False),
            patch(
                "openwisp_webshell.receivers.register_authorization_receivers"
            ) as register,
            patch("openwisp_webshell.admin.register_device_admin"),
            patch("openwisp_webshell.admin.register_organization_inline"),
        ):
            config.ready()
        register.assert_not_called()
        with (
            patch.object(app_settings, "CONFIGURED", True),
            patch(
                "openwisp_webshell.receivers.register_authorization_receivers"
            ) as register,
            patch("openwisp_webshell.admin.register_device_admin"),
            patch("openwisp_webshell.admin.register_organization_inline"),
        ):
            config.ready()
        register.assert_called_once_with()

    def test_migration_backfills_more_than_one_batch(self):
        organization_model = load_model("openwisp_users", "Organization")
        organizations = [
            organization_model(name=f"Batch {index}", slug=f"batch-{index}")
            for index in range(501)
        ]
        organization_model.objects.bulk_create(organizations)
        existing_settings = OrganizationWebshellSettings.objects.get(
            organization=self.organization
        )
        existing_settings.enabled = False
        existing_settings.save(update_fields=["enabled"])
        migration = import_module("openwisp_webshell.migrations.0002_initial_data")
        migration.create_settings(apps, SimpleNamespace(connection=connection))
        self.assertEqual(
            OrganizationWebshellSettings.objects.filter(
                organization__in=organizations
            ).count(),
            501,
        )
        existing_settings.refresh_from_db()
        self.assertEqual(existing_settings.enabled, False)
