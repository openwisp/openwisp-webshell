"""Exercise permission checks at both HTTP and WebSocket boundaries."""

import asyncio
from importlib import reload
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import asyncssh
from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.test import Client, RequestFactory, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openwisp2 import routing

from openwisp_controller.connection import settings as connection_settings
from openwisp_controller.connection.models import Credentials, DeviceConnection
from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_webshell.admin import WebshellDeviceAdminMixin, register_device_admin
from openwisp_webshell.channels.consumers import TerminalConsumer, authorize
from openwisp_webshell.permissions import has_webshell_permission


class TestTerminalAuthorization(CreateConnectionsMixin, TransactionTestCase):
    # Default permission groups come from migrations and are needed after flush.
    serialized_rollback = True

    def setUp(self):
        self.org = self._get_org()
        self.device = self._create_device(organization=self.org, last_ip=None)
        self.update_strategy = connection_settings.CONFIG_UPDATE_MAPPING[
            "netjsonconfig.OpenWrt"
        ]
        self.user = self._create_admin(username="native-admin")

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
        self.assertContains(response, "webshell/terminal.js")
        self.assertNotContains(response, "submitted-secret")
        self.assertNotContains(response, "192.0.2.99")
        self.assertEqual(async_to_sync(authorize)(self.user, self.device.pk), True)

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

    def test_organization_manager_is_allowed(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), True)

    def test_manager_cannot_open_another_organizations_socket(self):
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
        self.assertEqual(async_to_sync(authorize)(manager, unmanaged_device.pk), False)

    def test_manager_socket_for_unmanaged_device_is_rejected_by_route(self):
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged")
        unmanaged_device = self._create_device(
            organization=unmanaged_org, mac_address="00:11:22:33:44:88"
        )
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.client.force_login(manager)
        cookie = self.client.cookies[settings.SESSION_COOKIE_NAME]
        async_to_sync(self._assert_unmanaged_socket_rejected)(
            unmanaged_device.pk, cookie
        )

    async def _assert_unmanaged_socket_rejected(self, device_pk, cookie):
        communicator = WebsocketCommunicator(
            routing.application,
            f"/ws/webshell/{device_pk}/",
            headers=[
                (b"origin", b"http://127.0.0.1:8001"),
                (b"cookie", cookie.OutputString().split(";", 1)[0].encode()),
            ],
        )
        with patch("openwisp_webshell.channels.consumers.connect_to_device") as connect:
            try:
                self.assertEqual(await communicator.connect(), (False, 4403))
                connect.assert_not_called()
            finally:
                await communicator.disconnect()

    def test_staff_manager_without_change_permission_is_rejected(self):
        manager = self._create_user(is_staff=True)
        self._create_org_user(user=manager, organization=self.org, is_admin=True)
        self.client.force_login(manager)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), False)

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
        self.assertNotContains(response, 'name="connection"')

    def test_deactivated_device_is_rejected(self):
        self.device.deactivate()
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("admin:config_device_open_terminal", args=[self.device.pk])
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(async_to_sync(authorize)(self.user, self.device.pk), False)

    def _routing_with_current_allowed_hosts(self):
        # Reloading captures the overridden ALLOWED_HOSTS in the origin
        # validator. Restore the original application afterwards so later
        # tests in this process are not left with the narrowed hosts.
        self.addCleanup(setattr, routing, "application", routing.application)
        return reload(routing).application

    async def test_socket_without_origin_is_rejected(self):
        with override_settings(ALLOWED_HOSTS=["127.0.0.1"]):
            # The origin validator captures ALLOWED_HOSTS when routing is loaded.
            communicator = WebsocketCommunicator(
                self._routing_with_current_allowed_hosts(),
                f"/ws/webshell/{self.device.pk}/",
            )
            connected, code = await communicator.connect()
            self.assertEqual((connected, code), (False, 1000))

    async def test_allowed_host_origin_ignores_scheme_and_port(self):
        with override_settings(ALLOWED_HOSTS=["127.0.0.1"]):
            communicator = WebsocketCommunicator(
                self._routing_with_current_allowed_hosts(),
                f"/ws/webshell/{self.device.pk}/",
                headers=[(b"origin", b"https://127.0.0.1:8003")],
            )
            # The 4403 close frame does not end the consumer; disconnect it.
            try:
                connected, code = await communicator.connect()
                self.assertEqual((connected, code), (False, 4403))
            finally:
                await communicator.disconnect()

    @override_settings(OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE=None)
    def test_real_controller_probe_and_pty_exit_preserves_final_output(self):
        self.client.force_login(self.user)
        cookie = self.client.cookies[settings.SESSION_COOKIE_NAME]
        # Controller's Paramiko connector must not try the developer's SSH keys.
        with (
            TemporaryDirectory() as home,
            patch.dict("os.environ", {"HOME": home, "SSH_AUTH_SOCK": ""}),
        ):
            async_to_sync(self._exercise_real_ssh)(cookie)

    async def _exercise_real_ssh(self, cookie):
        password = "isolated-test-password"
        disconnected = asyncio.Queue()
        output = ("└ OpenWISP 🙂\r\n".encode() * 5000) + b"finished\r\n"

        class SSHServer(asyncssh.SSHServer):
            def password_auth_supported(self):
                return True

            def validate_password(self, username, supplied_password):
                return username == "test-user" and supplied_password == password

            def connection_lost(self, error):
                disconnected.put_nowait(error)

        async def run_shell(process):
            self.assertEqual(process.term_type, "xterm-256color")
            self.assertEqual(await process.stdin.readexactly(4), b"bye\r")
            process.stdout.write(output)
            process.exit(7)

        server = await asyncssh.create_server(
            SSHServer,
            "127.0.0.1",
            0,
            server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
            process_factory=run_shell,
            encoding=None,
        )
        try:
            await type(self.device).objects.filter(pk=self.device.pk).aupdate(
                management_ip="127.0.0.1"
            )
            credential = await Credentials.objects.acreate(
                organization=self.org,
                name="Loopback fixture",
                connector="openwisp_controller.connection.connectors.ssh.Ssh",
                auto_add=False,
                params={
                    "username": "test-user",
                    "password": password,
                    "port": server.get_port(),
                },
            )
            connection = await DeviceConnection.objects.acreate(
                device=self.device,
                credentials=credential,
                enabled=True,
                update_strategy=connection_settings.CONFIG_UPDATE_MAPPING[
                    "netjsonconfig.OpenWrt"
                ],
            )
            socket = WebsocketCommunicator(
                routing.application,
                f"/ws/webshell/{self.device.pk}/",
                headers=[
                    (b"origin", b"http://127.0.0.1:8001"),
                    (b"cookie", cookie.OutputString().split(";", 1)[0].encode()),
                ],
            )
            try:
                self.assertEqual((await socket.connect())[0], True)
                status = await socket.receive_json_from(10)
                await connection.arefresh_from_db()
                self.assertEqual(status, {"status": "ready"}, connection.failure_reason)
                self.assertEqual(connection.is_working, True)
                await socket.send_json_to({"type": "input", "data": "bye\r"})
                received = bytearray()
                while len(received) < len(output):
                    data = await socket.receive_from(timeout=5)
                    self.assertIsInstance(data, bytes)
                    received.extend(data)
                    await socket.send_json_to({"type": "ack", "bytes": len(data)})
                self.assertEqual(received, output)
                self.assertEqual(await socket.receive_json_from(), {"status": "closed"})
                self.assertEqual((await socket.receive_output())["code"], 1000)
                await asyncio.wait_for(disconnected.get(), timeout=1)
                await asyncio.wait_for(disconnected.get(), timeout=1)
            finally:
                await socket.disconnect()
        finally:
            server.close()
            await server.wait_closed()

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

    async def test_project_routes_reject_untrusted_origin(self):
        with override_settings(ALLOWED_HOSTS=["127.0.0.1"]):
            communicator = WebsocketCommunicator(
                self._routing_with_current_allowed_hosts(),
                f"/ws/webshell/{self.device.pk}/",
                headers=[(b"origin", b"https://attacker.invalid")],
            )
            self.assertEqual(await communicator.connect(), (False, 1000))

    async def test_project_routes_require_session_authentication(self):
        with override_settings(ALLOWED_HOSTS=["127.0.0.1"]):
            communicator = WebsocketCommunicator(
                self._routing_with_current_allowed_hosts(),
                f"/ws/webshell/{self.device.pk}/",
                headers=[(b"origin", b"http://127.0.0.1")],
            )
            try:
                self.assertEqual(await communicator.connect(), (False, 4403))
            finally:
                await communicator.disconnect()

    async def test_missing_device_socket_is_rejected_without_connecting_to_ssh(self):
        communicator = WebsocketCommunicator(TerminalConsumer.as_asgi(), "/")
        communicator.scope.update(
            user=self.user, url_route={"kwargs": {"device_id": uuid4()}}
        )
        with patch("openwisp_webshell.channels.consumers.connect_to_device") as connect:
            try:
                self.assertEqual(await communicator.connect(), (False, 4403))
                connect.assert_not_called()
            finally:
                await communicator.disconnect()

    def test_device_changelist_does_not_probe_ssh_to_render_button(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        with patch(
            "openwisp_webshell.ssh.DeviceConnection.get_working_connection"
        ) as probe:
            response = self.client.get(reverse("admin:config_device_changelist"))
        probe.assert_not_called()
        self.assertContains(response, "webshell-changelist-button")

    def test_device_changelist_hides_webshell_for_deactivated_device(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.device.deactivate()
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(
            response,
            reverse("admin:config_device_open_terminal", args=[self.device.pk]),
        )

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
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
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
            media_js.index("webshell/admin.js"),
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
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        self._create_device_connection(
            device=self.device, enabled=False, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(response, "webshell-changelist-button")
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        self.assertContains(response, 'class="button" disabled')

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
        self.assertEqual(len(first_queries), len(more_queries))
        self.assertContains(first_response, "webshell-changelist-button", count=1)
        self.assertContains(more_response, "webshell-changelist-button", count=2)

    def test_device_with_only_snmp_connection_hides_shell_buttons(self):
        self.device.last_ip = "192.0.2.1"
        self.device.save()
        credentials = self._create_credentials(
            organization=self.org,
            connector=connection_settings.CONNECTORS[1][0],
            params={"community": "public", "agent": "test-agent", "port": 161},
        )
        self._create_device_connection(
            device=self.device,
            credentials=credentials,
            update_strategy=self.update_strategy,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("admin:config_device_changelist"))
        self.assertNotContains(response, "webshell-changelist-button")
        response = self.client.get(
            reverse("admin:config_device_change", args=[self.device.pk])
        )
        self.assertContains(response, 'class="button" disabled')

    def test_device_change_page_hides_shell_action_when_access_is_denied(self):
        self._create_device_connection(
            device=self.device, update_strategy=self.update_strategy
        )
        self.client.force_login(self.user)
        with patch(
            "openwisp_webshell.templatetags.webshell.has_webshell_permission",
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
