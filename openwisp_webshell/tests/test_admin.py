"""Exercise Web Shell access and actions in the device admin."""

from importlib import import_module, reload
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import Client, RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import include, path, reverse
from swapper import load_model

from openwisp_controller.connection import settings as connection_settings
from openwisp_controller.connection.commands import ORGANIZATION_ENABLED_COMMANDS
from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_webshell import settings as app_settings
from openwisp_webshell.admin import (
    WebshellDeviceAdminMixin,
    WebshellSettingsInline,
    register_device_admin,
)
from openwisp_webshell.migrations import (
    assign_settings_permissions_to_groups,
    assign_webshell_permission_to_groups,
    remove_webshell_permission_from_groups,
)
from openwisp_webshell.permissions import has_webshell_permission

Command = load_model("connection", "Command")


class TestTerminalAuthorization(CreateConnectionsMixin, TestCase):
    def setUp(self):
        self.org = self._get_org()
        self.device = self._create_device(organization=self.org, last_ip=None)
        self.update_strategy = connection_settings.CONFIG_UPDATE_MAPPING[
            "netjsonconfig.OpenWrt"
        ]
        self.user = self._create_admin(username="native-admin")

    def _add_connection_with_ip(self, **fields):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy, **fields
        )

    def _assert_shell_buttons_unavailable(self):
        with self.subTest(page="device list"):
            response = self.client.get(reverse("admin:config_device_changelist"))
            self.assertNotContains(response, "webshell-changelist-button")

        with self.subTest(page="device change"):
            response = self.client.get(
                reverse("admin:config_device_change", args=[self.device.pk])
            )
            self.assertContains(response, 'class="button" disabled')

    def test_admin_endpoint_renders_terminal_without_credentials(self):
        # Enforce CSRF checks so this test would fail if the launch view
        # became CSRF-exempt.
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = reverse("admin:config_device_open_terminal", args=[self.device.pk])
        self.assertEqual(url, f"/admin/config/device/{self.device.pk}/webshell/")
        response = client.post(
            url, {"hostname": "192.0.2.99", "password": "submitted-secret"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(client.get(url).status_code, 200)
        response = client.post(
            url,
            {"hostname": "192.0.2.99", "password": "submitted-secret"},
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-autostart="true"')
        self.assertContains(response, "webshell/js/terminal.js")
        self.assertNotContains(response, "submitted-secret")
        self.assertNotContains(response, "192.0.2.99")

    def test_bookmarked_page_renders_idle_until_the_user_starts_a_session(self):
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-autostart="false"')
        self.assertContains(response, 'id="status"')
        self.assertContains(response, "No active SSH session.")
        self.assertContains(response, "Start session")

    def test_manager_cannot_open_another_organizations_terminal_page(self):
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged")
        unmanaged_device = self._create_device(
            organization=unmanaged_org, mac_address="00:11:22:33:44:77"
        )
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.client.force_login(manager)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[unmanaged_device.pk])
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.get(
            reverse("admin:config_device_open_terminal", args=[unmanaged_device.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_staff_manager_without_webshell_permission_is_rejected(self):
        manager = self._create_user(is_staff=True)
        self._create_org_user(user=manager, organization=self.org, is_admin=True)
        self.client.force_login(manager)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_inactive_user_is_rejected(self):
        self.user.is_active = False
        self.assertEqual(has_webshell_permission(self.user, self.device), False)

    def test_admin_page_preserves_shell_action(self):
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        self.assertContains(response, "Open Web Shell")
        self.assertContains(response, '<li class="webshell-change-action">')
        self.assertContains(response, "webshell/css/changelist.css")
        self.assertNotContains(response, 'name="connection"')

    def test_deactivated_device_is_rejected(self):
        self.device.deactivate()
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_device_in_disabled_organization_is_rejected(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(has_webshell_permission(manager, self.device), True)
        self.org.is_active = False
        self.org.save(update_fields=["is_active"])
        self.assertEqual(has_webshell_permission(manager, self.device), False)
        self.assertEqual(has_webshell_permission(self.user, self.device), False)
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 403)
        self.org.is_active = True
        self.org.save(update_fields=["is_active"])
        self.assertEqual(has_webshell_permission(self.user, self.device), True)

    def test_terminal_page_uses_admin_layout(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertContains(response, 'id="menu"')
        self.assertContains(response, 'id="terminal"')
        self.assertContains(response, "Web Shell")

    def test_terminal_page_uses_admin_url_and_loads_notifications(self):
        self.client.force_login(self.user)
        url = reverse("admin:config_device_open_terminal", args=[self.device.pk])
        self.assertEqual(url.startswith("/admin/"), True)
        response = self.client.post(url)
        self.assertContains(response, 'id="openwisp_notifications"')
        self.assertContains(response, "openwisp-notifications/js/notifications.js")
        self.assertContains(response, "admin/js/vendor/jquery/jquery.min.js", count=1)
        self.assertContains(response, "admin/js/jquery.init.js", count=1)
        self.assertLess(
            response.content.index(b"admin/js/jquery.init.js"),
            response.content.index(b"webshell/js/terminal.js"),
        )

    def test_device_action_extends_controller_device_template(self):
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        device_templates = [
            template
            for template in response.templates
            if template.name == "admin/config/device/change_form.html"
        ]
        self.assertEqual(len(device_templates), 1)
        self.assertIn(
            "webshell/admin/change_form.html",
            [template.name for template in response.templates],
        )
        self.assertContains(response, "Open Web Shell")
        self.assertContains(response, 'id="act_deact_device_form"')

    def test_device_changelist_does_not_probe_ssh_to_render_button(self):
        self._add_connection_with_ip()
        self.client.force_login(self.user)
        with patch(
            "openwisp_webshell.channels.consumers.DeviceConnection.get_working_connection"
        ) as probe:
            response = self.client.get(reverse("admin:config_device_changelist"))
        probe.assert_not_called()
        self.assertContains(response, "webshell-changelist-button")

    def test_device_changelist_hides_webshell_for_deactivated_device(self):
        self._add_connection_with_ip()
        self.device.deactivate()
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(
            response,
            reverse("admin:config_device_open_terminal", args=[self.device.pk]),
        )

    def test_device_hides_webshell_for_disabled_organization(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.org.is_active = False
        self.org.save(update_fields=["is_active"])
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(response, "webshell-changelist-button")
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        self.assertNotContains(response, "Open Web Shell")

    def test_webshell_disabled_for_organization_hides_controls_and_denies_http(self):
        settings_model = load_model("webshell", "OrganizationWebshellSettings")
        settings_model.objects.filter(organization=self.org).update(enabled=False)
        self._add_connection_with_ip()
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(response, "webshell-changelist-button")
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        self.assertNotContains(response, "Open Web Shell")
        url = reverse("admin:config_device_open_terminal", args=[self.device.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_device_changelist_hides_webshell_without_an_ip_address(self):
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(
            response,
            reverse("admin:config_device_open_terminal", args=[self.device.pk]),
        )

    def test_device_changelist_hides_webshell_when_access_is_denied(self):
        self._add_connection_with_ip()
        self.client.force_login(self.user)
        with patch(
            "openwisp_webshell.admin.has_webshell_permission",
            return_value=False,
        ) as can_open:
            response = self.client.get(reverse("admin:config_device_changelist"))
        can_open.assert_called_once_with(self.user, self.device)
        self.assertContains(response, "192.0.2.1")
        self.assertNotContains(
            response,
            reverse("admin:config_device_open_terminal", args=[self.device.pk]),
        )

    def test_registered_device_admin_extension_keeps_its_ip_column(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )

        class MonitoringDeviceAdmin(admin.ModelAdmin):
            list_display = ("mac_address", "ip")
            change_form_template = "admin/monitoring/device/change_form.html"

            class Media:
                css = {}

            def ip(self, device):
                return device.last_ip

        test_site = admin.AdminSite(name="webshell-test")
        test_site.register(type(self.device), MonitoringDeviceAdmin)
        with patch("openwisp_webshell.admin.admin.site", test_site):
            register_device_admin()
            registered_admin = test_site._registry[type(self.device)]
            wrapped_admin_class = registered_admin.__class__
            register_device_admin()
            self.assertIs(
                test_site._registry[type(self.device)].__class__, wrapped_admin_class
            )
            request = RequestFactory().get(reverse("admin:config_device_changelist"))
            request.user = self.user
            display = registered_admin.get_list_display(request)
            ip_column = display[1]
            device = registered_admin.get_queryset(request).get(pk=self.device.pk)
            rendered_ip = ip_column(device)

        self.assertEqual(display[0], "mac_address")
        self.assertEqual(len(display), len(MonitoringDeviceAdmin.list_display))
        media_js = registered_admin.media._js
        self.assertLess(
            media_js.index("admin/js/jquery.init.js"),
            media_js.index("webshell/js/changelist.js"),
        )
        self.assertIsInstance(registered_admin, WebshellDeviceAdminMixin)
        self.assertEqual(
            registered_admin.webshell_parent_template,
            MonitoringDeviceAdmin.change_form_template,
        )
        self.assertIn("192.0.2.1", rendered_ip)
        self.assertIn("webshell-changelist-button", rendered_ip)

    def test_device_without_connection_hides_changelist_button(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertContains(response, "192.0.2.1")
        self.assertNotContains(response, "webshell-changelist-button")

    def test_device_without_connection_disables_change_page_button(self):
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        self.assertContains(response, 'class="button" disabled')
        self.assertContains(
            response, "Add SSH credentials to this device and enable the connection."
        )
        self.assertContains(response, "Open Web Shell")

    def test_device_with_disabled_connection_hides_shell_buttons(self):
        self._add_connection_with_ip(enabled=False)
        self.client.force_login(self.user)
        self._assert_shell_buttons_unavailable()

    def test_device_changelist_connection_checks_do_not_add_per_device_queries(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        first_connection = self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        url = reverse("admin:config_device_changelist")
        self.assertEqual(self.client.get(url).status_code, 200)
        with CaptureQueriesContext(connection) as first_queries:
            first_response = self.client.get(url)
        second_device = self._create_device(
            organization=self.org,
            name="second-device",
            mac_address="00:11:22:33:44:78",
            last_ip="192.0.2.2",
        )
        self._create_device_connection(
            device=second_device,
            credentials=first_connection.credentials,
            update_strategy=self.update_strategy,
        )
        self._create_device(
            organization=self.org,
            name="third-device",
            mac_address="00:11:22:33:44:79",
            last_ip="192.0.2.3",
        )
        with CaptureQueriesContext(connection) as more_queries:
            more_response = self.client.get(url)
        self.assertEqual(
            len(first_queries),
            len(more_queries),
            [query["sql"] for query in more_queries],
        )
        self.assertContains(first_response, "webshell-changelist-button", count=1)
        self.assertContains(more_response, "webshell-changelist-button", count=2)

    def test_device_with_only_snmp_connection_hides_shell_buttons(self):
        credentials = self._create_credentials(
            organization=self.org,
            connector=connection_settings.CONNECTORS[1][0],
            params={"community": "public", "agent": "test-agent", "port": 161},
        )
        self._add_connection_with_ip(credentials=credentials)
        self.client.force_login(self.user)
        self._assert_shell_buttons_unavailable()

    def test_device_change_page_hides_shell_action_when_access_is_denied(self):
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        with patch(
            "openwisp_webshell.admin.has_webshell_permission",
            return_value=False,
        ):
            response = self.client.get(
                reverse("admin:config_device_change", args=[self.device.pk])
            )
        self.assertNotContains(response, "Open Web Shell")
        self.assertNotContains(
            response,
            reverse("admin:config_device_open_terminal", args=[self.device.pk]),
        )

    def test_device_with_enabled_ssh_after_failed_probe_shows_shell_button(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy, is_working=False
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertContains(response, "webshell-changelist-button")

    # Recompile templates so they use the patched notification filter.
    @override_settings(TEMPLATES=settings.TEMPLATES)
    @patch.dict(
        "openwisp_notifications.templatetags.notification_tags.register.filters",
        {"should_load_notifications_widget": lambda request: False},
    )
    def test_terminal_loads_jquery_without_the_notifications_widget(self):
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertNotContains(response, 'id="openwisp_notifications"')
        self.assertContains(response, "admin/js/vendor/jquery/jquery.min.js", count=1)
        self.assertContains(response, "admin/js/jquery.init.js", count=1)
        self.assertLess(
            response.content.index(b"admin/js/jquery.init.js"),
            response.content.index(b"webshell/js/terminal.js"),
        )

    def test_operator_can_open_terminal_with_default_permissions(self):
        operator = self._create_operator(organizations=[self.org], username="operator")
        self.assertEqual(operator.has_perm("connection.open_webshell"), True)
        self.client.force_login(operator)
        response = self.client.get(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 200)

    def test_manager_with_only_command_permission_cannot_open_terminal(self):
        manager = self._create_administrator(
            organizations=[self.org], username="command-only-manager"
        )
        group = manager.groups.get(name="Administrator")
        # The default groups cannot model a user who keeps the command
        # permission but lacks the dedicated Web Shell permission, so the
        # group grant is removed directly to create that case.
        group.permissions.remove(
            group.permissions.get(
                content_type__app_label="connection",
                content_type__model="command",
                codename="open_webshell",
            )
        )
        manager = type(manager).objects.get(pk=manager.pk)
        self.assertEqual(manager.has_perm("connection.add_command"), True)
        self.assertEqual(manager.has_perm("connection.open_webshell"), False)
        self.assertEqual(has_webshell_permission(manager, self.device), False)
        self.client.force_login(manager)
        response = self.client.get(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_webshell_permission_requires_organization_custom_command_policy(self):
        manager = self._create_administrator(
            organizations=[self.org], username="dedicated-manager"
        )
        group = manager.groups.get(name="Administrator")
        # The default groups cannot model a user who has the dedicated
        # permission but not the command permission, so the command
        # grant is removed directly to create that case.
        group.permissions.remove(
            group.permissions.get(
                content_type__app_label="connection",
                content_type__model="command",
                codename="add_command",
            )
        )
        manager = type(manager).objects.get(pk=manager.pk)
        self.assertEqual(manager.has_perm("connection.add_command"), False)
        self.assertEqual(manager.has_perm("connection.open_webshell"), True)

        with self.subTest("only the predefined reboot command is allowed"):
            with patch.dict(
                ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ("reboot",)}
            ):
                self.assertEqual(has_webshell_permission(manager, self.device), False)
                self.assertEqual(has_webshell_permission(self.user, self.device), False)
                self.client.force_login(manager)
                response = self.client.get(
                    reverse("admin:config_device_open_terminal", args=[self.device.pk])
                )
                self.assertEqual(response.status_code, 403)

        with self.subTest("no commands are allowed"):
            with patch.dict(ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ()}):
                self.assertEqual(has_webshell_permission(manager, self.device), False)
                self.assertEqual(has_webshell_permission(self.user, self.device), False)

        with self.subTest(
            "custom commands are allowed without command creation permission"
        ):
            with patch.dict(
                ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ("custom",)}
            ):
                self.assertEqual(has_webshell_permission(manager, self.device), True)
                self.client.force_login(manager)
                response = self.client.get(
                    reverse("admin:config_device_open_terminal", args=[self.device.pk])
                )
                self.assertEqual(response.status_code, 200)

    def test_migration_helpers_assign_permission_idempotently_and_remove_it(self):
        # A test database migration cannot be rerun or reversed in place,
        # so the migration helpers are exercised directly here. The
        # surrounding TestCase transaction rolls the removal back.
        administrator_group = Group.objects.get(name="Administrator")
        operator_group = Group.objects.get(name="Operator")
        provisioned_permission = Permission.objects.get(
            content_type__app_label=Command._meta.app_label,
            content_type__model=Command._meta.model_name,
            codename="open_webshell",
        )
        # Start from the unprovisioned state: neither default group
        # links the permission that the migration created.
        administrator_group.permissions.remove(provisioned_permission)
        operator_group.permissions.remove(provisioned_permission)
        self.assertEqual(
            administrator_group.permissions.filter(
                pk=provisioned_permission.pk
            ).count(),
            0,
            "Administrator group should start without the Web Shell permission",
        )
        self.assertEqual(
            operator_group.permissions.filter(pk=provisioned_permission.pk).count(),
            0,
            "Operator group should start without the Web Shell permission",
        )

        assign_webshell_permission_to_groups(apps, schema_editor=None)
        self.assertEqual(
            administrator_group.permissions.filter(
                pk=provisioned_permission.pk
            ).count(),
            1,
            "Administrator group should gain the Web Shell permission once",
        )
        self.assertEqual(
            operator_group.permissions.filter(pk=provisioned_permission.pk).count(),
            1,
            "Operator group should gain the Web Shell permission once",
        )

        # A second call must not duplicate the grants.
        assign_webshell_permission_to_groups(apps, schema_editor=None)
        self.assertEqual(
            administrator_group.permissions.filter(
                pk=provisioned_permission.pk
            ).count(),
            1,
            "Administrator group should still have the permission once",
        )
        self.assertEqual(
            operator_group.permissions.filter(pk=provisioned_permission.pk).count(),
            1,
            "Operator group should still have the permission once",
        )

        remove_webshell_permission_from_groups(apps, schema_editor=None)
        self.assertEqual(
            Permission.objects.filter(
                content_type__app_label=Command._meta.app_label,
                content_type__model=Command._meta.model_name,
                codename="open_webshell",
            ).exists(),
            False,
        )
        remove_webshell_permission_from_groups(apps, schema_editor=None)

        # With the permission row gone, the forward helper must create
        # it again with the right content type and name, and grant it.
        assign_webshell_permission_to_groups(apps, schema_editor=None)
        permission = Permission.objects.get(
            content_type__app_label=Command._meta.app_label,
            content_type__model=Command._meta.model_name,
            codename="open_webshell",
        )
        self.assertEqual(permission.name, "Can open web shell")
        self.assertEqual(
            permission.content_type,
            ContentType.objects.get(
                app_label=Command._meta.app_label,
                model=Command._meta.model_name,
            ),
        )
        self.assertEqual(
            administrator_group.permissions.filter(pk=permission.pk).count(),
            1,
            "Administrator group should gain the recreated permission once",
        )
        self.assertEqual(
            operator_group.permissions.filter(pk=permission.pk).count(),
            1,
            "Operator group should gain the recreated permission once",
        )
        remove_webshell_permission_from_groups(apps, schema_editor=None)

    def test_migration_dependency_uses_first_migration_for_swapped_command(self):
        migration_module = import_module(
            "openwisp_webshell.migrations.0002_initial_data"
        )
        # Restore the default dependency for later tests in this process.
        self.addCleanup(reload, migration_module)
        with override_settings(CONNECTION_COMMAND_MODEL="sample_connection.Command"):
            reloaded_module = reload(migration_module)
            dependencies = reloaded_module.Migration.dependencies
        # The swapped sample app creates Command in its first migration
        # and has no 0007_command migration, so the dependency must use
        # the standard swappable first-migration form.
        self.assertEqual(
            ("sample_connection", "__first__") in dependencies,
            True,
            "Swapped Command dependency should resolve to the first migration",
        )
        self.assertEqual(
            ("sample_connection", "0007_command") in dependencies,
            False,
            "Swapped Command dependency must not pin the default 0007 migration",
        )

    def test_restricted_organization_hides_buttons_and_rejects_terminal_requests(self):
        self._add_connection_with_ip()
        operator = self._create_operator(organizations=[self.org], username="operator")
        self.client.force_login(operator)
        with patch.dict(ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ("reboot",)}):
            response = self.client.get(reverse("admin:config_device_changelist"))
            self.assertNotContains(response, "webshell-changelist-button")
            response = self.client.get(
                reverse("admin:config_device_change", args=[self.device.pk])
            )
            self.assertNotContains(response, 'class="webshell-change-action"')
            url = reverse("admin:config_device_open_terminal", args=[self.device.pk])
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)

    def test_organization_override_takes_precedence_over_default_command_policy(self):
        operator = self._create_operator(organizations=[self.org], username="operator")
        with patch.dict(
            ORGANIZATION_ENABLED_COMMANDS,
            {"__all__": ("custom",), str(self.org.pk): ("reboot",)},
            clear=True,
        ):
            self.assertEqual(has_webshell_permission(operator, self.device), False)
        with patch.dict(
            ORGANIZATION_ENABLED_COMMANDS,
            {"__all__": (), str(self.org.pk): ("custom",)},
            clear=True,
        ):
            self.assertEqual(has_webshell_permission(operator, self.device), True)

    def test_unconfigured_does_not_register_http_route(self):
        site = admin.AdminSite(name="webshell-disabled")
        site.register(type(self.device), admin.ModelAdmin)
        original_admin = site._registry[type(self.device)]
        with (
            patch("openwisp_webshell.admin.admin.site", site),
            patch.object(app_settings, "CONFIGURED", False),
        ):
            register_device_admin()
        self.assertIs(site._registry[type(self.device)], original_admin)

    def test_organization_administrator_can_modify_setting(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        url = reverse("admin:openwisp_users_organization_change", args=[self.org.pk])
        self.client.force_login(self.user)
        response = self.client.get(url)
        self.assertContains(response, 'name="webshell_settings-0-enabled"')
        self.client.force_login(manager)
        response = self.client.get(url)
        self.assertContains(response, 'name="webshell_settings-0-enabled"')

    def test_operator_cannot_change_organization_setting(self):
        operator = self._create_operator(organizations=[self.org], username="operator")
        url = reverse("admin:openwisp_users_organization_change", args=[self.org.pk])
        request = RequestFactory().get(url)
        request.user = operator
        inline = WebshellSettingsInline(type(self.org), admin.site)
        self.assertEqual(inline.has_change_permission(request, self.org), False)
        self.client.force_login(operator)
        response = self.client.post(url, {"webshell_settings-0-enabled": "False"})
        self.assertEqual(response.status_code, 403)
        self.org.webshell_settings.refresh_from_db()
        self.assertEqual(self.org.webshell_settings.enabled, True)

    def test_administrator_can_create_missing_organization_settings(self):
        settings_model = load_model("webshell", "OrganizationWebshellSettings")
        settings_model.objects.filter(organization=self.org).delete()
        manager = self._create_administrator(
            organizations=[self.org], username="settings-manager"
        )
        self.client.force_login(manager)
        url = reverse("admin:openwisp_users_organization_change", args=[self.org.pk])
        response = self.client.get(url)
        data = {}
        for field in response.context["adminform"].form:
            if field.value() is not None:
                data[field.html_name] = field.value()
        for inline in response.context["inline_admin_formsets"]:
            formset = inline.formset
            for field in formset.management_form:
                data[field.html_name] = field.value()
            for form in formset.forms:
                for field in form:
                    if field.value() is not None:
                        data[field.html_name] = field.value()
        data["webshell_settings-0-enabled"] = "False"
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            settings_model.objects.get(organization=self.org).enabled, False
        )
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged-settings")
        settings_model.objects.filter(organization=unmanaged_org).delete()
        response = self.client.post(
            reverse(
                "admin:openwisp_users_organization_change", args=[unmanaged_org.pk]
            ),
            data,
        )
        self.assertRedirects(response, reverse("admin:index"))
        self.assertEqual(
            settings_model.objects.filter(organization=unmanaged_org).exists(), False
        )

    def test_settings_migration_grants_existing_groups_independently(self):
        settings_model = load_model("webshell", "OrganizationWebshellSettings")
        administrator = Group.objects.get(name="Administrator")
        operator = Group.objects.get(name="Operator")
        administrator.permissions.clear()
        operator.delete()
        assign_settings_permissions_to_groups(apps, schema_editor=None)
        permissions = administrator.permissions.filter(
            content_type__app_label=settings_model._meta.app_label,
            content_type__model="organizationwebshellsettings",
        ).values_list("codename", flat=True)
        self.assertEqual(
            set(permissions),
            {
                "add_organizationwebshellsettings",
                "change_organizationwebshellsettings",
                "view_organizationwebshellsettings",
            },
        )
        administrator.delete()
        operator = Group.objects.create(name="Operator")
        assign_settings_permissions_to_groups(apps, schema_editor=None)
        permissions = operator.permissions.filter(
            content_type__app_label=settings_model._meta.app_label,
            content_type__model="organizationwebshellsettings",
        ).values_list("codename", flat=True)
        self.assertEqual(set(permissions), {"view_organizationwebshellsettings"})

    def test_terminal_breadcrumbs_use_registered_device_model(self):
        def unused_view(request, **kwargs):
            pass

        admin_urls = [
            path("", unused_view, name="index"),
            path("password/", unused_view, name="password_change"),
            path("logout/", unused_view, name="logout"),
            path("devices/", unused_view, name="sample_config_device_changelist"),
            path(
                "devices/<uuid:object_id>/",
                unused_view,
                name="sample_config_device_change",
            ),
        ]
        urlconf = ModuleType("sample_device_urls")
        urlconf.urlpatterns = [
            path("admin/", include((admin_urls, "admin"), namespace="admin"))
        ]
        model_admin = SimpleNamespace(
            get_object=lambda request, device_id: self.device,
            model=SimpleNamespace(
                _meta=SimpleNamespace(app_label="sample_config", model_name="device")
            ),
            admin_site=SimpleNamespace(each_context=lambda request: {}),
        )
        request = RequestFactory().get("/")
        request.user = self.user
        with override_settings(ROOT_URLCONF=urlconf):
            with (
                patch(
                    "openwisp_webshell.admin.has_webshell_permission", return_value=True
                ),
                patch(
                    "openwisp_utils.admin_theme.context_processor.build_menu_groups",
                    return_value=[],
                ),
            ):
                response = WebshellDeviceAdminMixin.open_terminal(
                    model_admin, request, self.device.pk
                )
            self.assertContains(
                response, reverse("admin:sample_config_device_changelist")
            )
            self.assertContains(
                response,
                reverse("admin:sample_config_device_change", args=[self.device.pk]),
            )
