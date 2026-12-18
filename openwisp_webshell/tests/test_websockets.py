"""Exercise WebSocket authorization, the terminal protocol, and SSH integration."""

import asyncio
import threading
from contextlib import suppress
from importlib import reload
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4

import asyncssh
from asgiref.sync import async_to_sync, sync_to_async
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, Permission
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from openwisp2 import routing
from redis.exceptions import ConnectionError as RedisConnectionError
from swapper import load_model

from openwisp_controller.connection import settings as connection_settings
from openwisp_controller.connection.commands import ORGANIZATION_ENABLED_COMMANDS
from openwisp_controller.connection.exceptions import NoWorkingDeviceConnectionError
from openwisp_controller.connection.models import Credentials, DeviceConnection
from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_webshell import settings as app_settings
from openwisp_webshell.channels import consumers
from openwisp_webshell.channels.consumers import TerminalConsumer, authorize
from openwisp_webshell.channels.routing import get_routes


def _mock_connection(process, *, wait_closed=None):
    return Mock(
        create_process=AsyncMock(return_value=process),
        wait_closed=AsyncMock(side_effect=wait_closed),
    )


def _mock_ssh_session(*, read_output):
    process = Mock()
    process.stdout.read = AsyncMock(side_effect=read_output)
    return _mock_connection(process), process


def _terminal_communicator(*, user, device_id):
    class TestConsumer(TerminalConsumer):
        # Protocol tests supply a user directly instead of session middleware.
        async def login_session_valid(self):
            return True

    communicator = WebsocketCommunicator(TestConsumer.as_asgi(), "/")
    communicator.scope.update(user=user, url_route={"kwargs": {"device_id": device_id}})
    return communicator


class TestWebSocketAuthorization(CreateConnectionsMixin, TransactionTestCase):
    # Default permission groups come from migrations and are needed after flush.
    serialized_rollback = True

    def setUp(self):
        self.org = self._get_org()
        self.device = self._create_device(organization=self.org, last_ip=None)
        self.user = self._create_admin(username="native-admin")

    def test_organization_manager_is_allowed(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), True)

    def test_manager_socket_for_unmanaged_device_is_rejected_by_route(self):
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged")
        unmanaged_device = self._create_device(
            organization=unmanaged_org, mac_address="00:11:22:33:44:88"
        )
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(async_to_sync(authorize)(manager, unmanaged_device.pk), False)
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

    @patch.object(app_settings, "KNOWN_HOSTS_FILE", None)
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

    async def test_project_routes_reject_untrusted_origin(self):
        # No override: this must hold for the shipped development default,
        # which must not accept WebSocket origins from arbitrary hosts.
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
        communicator = _terminal_communicator(user=self.user, device_id=uuid4())
        with patch("openwisp_webshell.channels.consumers.connect_to_device") as connect:
            try:
                self.assertEqual(await communicator.connect(), (False, 4403))
                connect.assert_not_called()
            finally:
                await communicator.disconnect()

    def test_superuser_can_open_socket(self):
        self.assertEqual(async_to_sync(authorize)(self.user, self.device.pk), True)

    def test_staff_manager_without_webshell_permission_cannot_open_socket(self):
        manager = self._create_user(is_staff=True)
        self._create_org_user(user=manager, organization=self.org, is_admin=True)
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), False)

    def test_deactivated_device_socket_is_rejected(self):
        self.device.deactivate()
        self.assertEqual(async_to_sync(authorize)(self.user, self.device.pk), False)

    def test_device_transfer_before_ssh_setup_denies_the_manager(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged")

        async def transfer_after_authorization(user, device_id):
            allowed = await authorize(user, device_id)
            if allowed:
                await type(self.device).objects.filter(pk=device_id).aupdate(
                    organization=unmanaged_org
                )
            return allowed

        async def check_socket():
            communicator = _terminal_communicator(
                user=manager, device_id=self.device.pk
            )
            with (
                patch.object(consumers, "authorize", transfer_after_authorization),
                patch.object(
                    consumers.DeviceConnection,
                    "get_working_connection",
                    side_effect=NoWorkingDeviceConnectionError(connection=None),
                ) as probe,
                patch.object(consumers.asyncssh, "connect") as connect,
                patch.object(consumers.logger, "warning") as warning,
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    status = await communicator.receive_json_from()
                    self.assertEqual(
                        status,
                        {"status": "error", "reason": "authorization_denied"},
                        "SSH setup must reject a manager after the device moves "
                        "to an unmanaged organization.",
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4403
                    )
                    probe.assert_not_called()
                    connect.assert_not_called()
                    warning.assert_called_once()
                    context = warning.call_args.kwargs["extra"]
                    self.assertEqual(context["webshell_user_id"], manager.pk)
                    self.assertEqual(context["webshell_device_id"], self.device.pk)
                    self.assertEqual(
                        warning.call_args.args,
                        ("Web Shell access denied during SSH setup",),
                    )
                finally:
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(check_socket)()

    def test_organization_manager_can_probe_during_setup(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        with patch.object(
            consumers.DeviceConnection,
            "get_working_connection",
            side_effect=NoWorkingDeviceConnectionError(connection=None),
        ) as probe:
            with self.assertRaises(NoWorkingDeviceConnectionError):
                async_to_sync(consumers.get_connection_parameters)(
                    manager, self.device.pk
                )
        self.assertEqual(probe.call_args.args[0].pk, self.device.pk)

    def test_disabling_user_closes_established_terminal_via_signal(self):
        def disable_user():
            self.user.is_active = False
            self.user.save(update_fields=["is_active"])

        self._assert_terminal_revoked(self.user, disable_user)

    def test_bulk_user_disable_is_detected_by_periodic_recheck(self):
        def disable_without_signal():
            type(self.user).objects.filter(pk=self.user.pk).update(is_active=False)

        self._assert_terminal_revoked(
            self.user, disable_without_signal, authorization_interval=0.05
        )

    def test_password_reset_closes_authenticated_terminal(self):
        def reset_password():
            self.user.set_password("new-password")
            self.user.save(update_fields=["password"])

        self._assert_login_session_revoked(reset_password)

    def test_logout_closes_authenticated_terminal(self):
        self._assert_login_session_revoked(self.client.logout)

    @override_settings(SESSION_ENGINE="django.contrib.sessions.backends.db")
    def test_database_session_logout_closes_authenticated_terminal(self):
        self._assert_login_session_revoked(self.client.logout)

    def test_session_backend_failure_closes_authenticated_terminal(self):
        with (
            patch.object(
                TerminalConsumer, "login_session_valid", new_callable=AsyncMock
            ) as validate_session,
            patch.object(consumers.logger, "error") as log_error,
        ):
            validate_session.return_value = True

            def fail_session_check():
                validate_session.side_effect = RuntimeError("sensitive session data")

            self._assert_login_session_revoked(
                fail_session_check, reason="authorization_unavailable", code=4500
            )
            self.assertEqual(
                log_error.call_args.args, ("Web Shell authorization unavailable",)
            )

    def _assert_login_session_revoked(
        self, change, *, reason="authorization_revoked", code=4403
    ):
        self.client.force_login(self.user)
        cookie = self.client.cookies[settings.SESSION_COOKIE_NAME]

        async def exercise():
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            communicator = WebsocketCommunicator(
                routing.application,
                f"/ws/webshell/{self.device.pk}/",
                headers=[
                    (b"origin", b"http://127.0.0.1:8001"),
                    (b"cookie", cookie.OutputString().split(";", 1)[0].encode()),
                ],
            )
            with (
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(TerminalConsumer, "authorization_interval", 0.05),
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    self.assertEqual(
                        await communicator.receive_json_from(), {"status": "ready"}
                    )
                    await sync_to_async(change)()
                    self.assertEqual(
                        await communicator.receive_json_from(timeout=3),
                        {"status": "error", "reason": reason},
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], code
                    )
                    connection.close.assert_called_once_with()
                    process.stdin.write.assert_not_called()
                finally:
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(exercise)()

    def _assert_terminal_revoked(self, user, change, authorization_interval=60):
        async def exercise():
            reading = asyncio.Event()
            read_stopped = asyncio.Event()

            async def read_output(size):
                reading.set()
                try:
                    await asyncio.Future()
                finally:
                    read_stopped.set()

            connection, process = _mock_ssh_session(read_output=read_output)
            communicator = _terminal_communicator(user=user, device_id=self.device.pk)
            with (
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(
                    TerminalConsumer,
                    "authorization_interval",
                    authorization_interval,
                ),
                patch.object(consumers.logger, "warning") as warning,
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    self.assertEqual(
                        await communicator.receive_json_from(), {"status": "ready"}
                    )
                    await asyncio.wait_for(reading.wait(), timeout=1)
                    await sync_to_async(change)()
                    try:
                        status = await communicator.receive_json_from(timeout=3)
                    except TimeoutError:
                        self.fail(
                            "An established terminal must close after access is revoked."
                        )
                    self.assertEqual(
                        status,
                        {"status": "error", "reason": "authorization_revoked"},
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4403
                    )
                    await communicator.send_json_to({"type": "input", "data": "id\r"})
                    await communicator.disconnect()
                    process.stdin.write.assert_not_called()
                    self.assertEqual(read_stopped.is_set(), True)
                    connection.close.assert_called_once_with()
                    connection.wait_closed.assert_awaited_once_with()
                    warning.assert_called_once()
                finally:
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(exercise)()

    def test_removing_organization_membership_closes_terminal(self):
        self._create_org_user(user=self.user, organization=self.org, is_admin=True)
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        org_user = load_model("openwisp_users", "OrganizationUser").objects.get(
            user=manager, organization=self.org
        )
        self._assert_terminal_revoked(manager, org_user.delete)

    def test_disabling_webshell_for_organization_closes_terminal(self):
        settings_model = load_model("webshell", "OrganizationWebshellSettings")

        def disable_webshell():
            org_settings = settings_model.objects.get(organization=self.org)
            org_settings.enabled = False
            org_settings.save(update_fields=["enabled"])

        self._assert_terminal_revoked(self.user, disable_webshell)

    def test_organization_webshell_disabled_rejects_socket(self):
        settings_model = load_model("webshell", "OrganizationWebshellSettings")
        settings_model.objects.filter(organization=self.org).update(enabled=False)
        self.assertEqual(async_to_sync(authorize)(self.user, self.device.pk), False)

    def test_transferring_device_closes_previous_managers_terminal(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged")

        def transfer_device():
            self.device.organization = unmanaged_org
            self.device.save(update_fields=["organization"])

        self._assert_terminal_revoked(manager, transfer_device)

    def test_deactivating_device_closes_terminal(self):
        self._assert_terminal_revoked(self.user, self.device.deactivate)

    def test_deleting_user_closes_terminal(self):
        self._assert_terminal_revoked(self.user, self.user.delete)

    def test_removing_permission_group_closes_terminal(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        # Removing the default group is the revocation being tested.
        self._assert_terminal_revoked(manager, manager.groups.clear)

    def test_revoking_group_permission_ignores_stale_user_permission_cache(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(manager.has_perm("connection.open_webshell"), True)
        group = manager.groups.get(name="Administrator")
        permission = group.permissions.get(
            content_type__app_label="connection", codename="open_webshell"
        )

        def revoke_permission():
            # The default group must be changed to exercise group-wide revocation.
            group.permissions.remove(permission)

        self._assert_terminal_revoked(manager, revoke_permission)

    def test_setup_adapter_rejects_transferred_device_without_probing(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        unmanaged_org = self._create_org(name="Unmanaged", slug="unmanaged")
        type(self.device).objects.filter(pk=self.device.pk).update(
            organization=unmanaged_org
        )
        with patch.object(
            consumers.DeviceConnection, "get_working_connection"
        ) as probe:
            with self.assertRaises(PermissionDenied):
                async_to_sync(consumers.get_connection_parameters)(
                    manager, self.device.pk
                )
            probe.assert_not_called()

    def test_fresh_manager_authorization_query_budget(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        # Memberships are cached by OpenWISP; user fields and both Django
        # permission sources must still be loaded for each recheck.
        with self.assertNumQueries(4):
            self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), True)

    def test_disabled_organization_socket_is_rejected(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), True)
        type(self.org).objects.filter(pk=self.org.pk).update(is_active=False)
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), False)
        self.assertEqual(async_to_sync(authorize)(self.user, self.device.pk), False)

    def test_revoking_webshell_permission_closes_terminal(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        self.assertEqual(manager.has_perm("connection.open_webshell"), True)
        group = manager.groups.get(name="Administrator")
        permission = group.permissions.get(
            content_type__app_label="connection",
            content_type__model="command",
            codename="open_webshell",
        )

        def revoke_permission():
            group.permissions.remove(permission)

        self._assert_terminal_revoked(manager, revoke_permission)

    def test_non_staff_operator_can_open_socket(self):
        operator = self._create_operator(organizations=[self.org], username="operator")
        operator.is_staff = False
        operator.save(update_fields=["is_staff"])
        group = operator.groups.get(name="Operator")
        permission = group.permissions.get(
            content_type__app_label="connection", codename="open_webshell"
        )

        def revoke_permission():
            group.permissions.remove(permission)

        self._assert_terminal_revoked(operator, revoke_permission)

    def test_setup_rejects_user_disabled_after_socket_authorization(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        type(manager).objects.filter(pk=manager.pk).update(is_active=False)
        with patch.object(
            consumers.DeviceConnection, "get_working_connection"
        ) as probe:
            with self.assertRaises(PermissionDenied):
                async_to_sync(consumers.get_connection_parameters)(
                    manager, self.device.pk
                )
            probe.assert_not_called()

    def test_webshell_permission_and_custom_command_policy_control_socket(self):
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

        async def assert_socket_rejected_without_ssh_start(user):
            communicator = _terminal_communicator(user=user, device_id=self.device.pk)
            with (
                patch(
                    "openwisp_webshell.channels.consumers.connect_to_device"
                ) as connect,
                patch.object(consumers.logger, "warning") as warning,
            ):
                try:
                    self.assertEqual(await communicator.connect(), (False, 4403))
                    connect.assert_not_called()
                    warning.assert_called_once()
                    (message,) = warning.call_args.args
                    context = warning.call_args.kwargs["extra"]
                    self.assertEqual(message, "Web Shell session rejected")
                    self.assertEqual(
                        context["webshell_failure_reason"], "authorization_denied"
                    )
                    self.assertEqual(context["webshell_user_id"], user.pk)
                    self.assertEqual(context["webshell_device_id"], self.device.pk)
                    session_id = context["webshell_session_id"]
                    self.assertEqual(str(UUID(session_id)), session_id)
                finally:
                    await communicator.disconnect()

        with self.subTest("only the predefined reboot command is allowed"):
            with patch.dict(
                ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ("reboot",)}
            ):
                self.assertEqual(
                    async_to_sync(authorize)(manager, self.device.pk), False
                )
                self.assertEqual(
                    async_to_sync(authorize)(self.user, self.device.pk), False
                )
                async_to_sync(assert_socket_rejected_without_ssh_start)(manager)
                with patch.object(
                    consumers.DeviceConnection, "get_working_connection"
                ) as probe:
                    with self.assertRaises(PermissionDenied):
                        async_to_sync(consumers.get_connection_parameters)(
                            manager, self.device.pk
                        )
                    probe.assert_not_called()

        with self.subTest("no commands are allowed"):
            with patch.dict(ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ()}):
                self.assertEqual(
                    async_to_sync(authorize)(manager, self.device.pk), False
                )
                async_to_sync(assert_socket_rejected_without_ssh_start)(manager)

        with self.subTest(
            "custom commands are allowed without command creation permission"
        ):
            with patch.dict(
                ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ("custom",)}
            ):
                self.assertEqual(
                    async_to_sync(authorize)(manager, self.device.pk), True
                )

        group = manager.groups.get(name="Administrator")
        # Restore the command grant removed above, then remove the
        # dedicated grant. The default groups cannot model a user who
        # keeps the command permission but lacks the dedicated Web
        # Shell permission, so the grants are changed directly here.
        group.permissions.add(
            Permission.objects.get(
                content_type__app_label="connection",
                content_type__model="command",
                codename="add_command",
            )
        )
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
        self.assertEqual(async_to_sync(authorize)(manager, self.device.pk), False)
        with patch.object(
            consumers.DeviceConnection, "get_working_connection"
        ) as probe:
            with self.assertRaises(PermissionDenied):
                async_to_sync(consumers.get_connection_parameters)(
                    manager, self.device.pk
                )
            probe.assert_not_called()
        async_to_sync(assert_socket_rejected_without_ssh_start)(manager)

    def test_input_before_relay_is_not_executed_after_pending_revocation(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        group = manager.groups.get(name="Administrator")
        permission = group.permissions.get(
            content_type__app_label="connection",
            content_type__model="command",
            codename="open_webshell",
        )

        async def exercise():
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            paused = asyncio.Event()
            resume = asyncio.Event()
            revocation_delivered = asyncio.Event()
            real_check_authorization = TerminalConsumer.check_authorization
            check_count = 0

            async def pausing_check_authorization(consumer):
                nonlocal check_count
                check_count += 1
                await real_check_authorization(consumer)
                if check_count == 2:
                    # Pause after the post-PTY recheck succeeds, before
                    # the terminal becomes ready or relaying starts.
                    paused.set()
                    await resume.wait()

            real_dispatch = TerminalConsumer.dispatch

            async def tracking_dispatch(consumer, message):
                if message["type"] == "authorization.changed":
                    revocation_delivered.set()
                await real_dispatch(consumer, message)

            communicator = _terminal_communicator(
                user=manager, device_id=self.device.pk
            )
            with (
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(
                    TerminalConsumer,
                    "check_authorization",
                    pausing_check_authorization,
                ),
                patch.object(TerminalConsumer, "dispatch", tracking_dispatch),
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    await asyncio.wait_for(paused.wait(), timeout=3)
                    await communicator.send_json_to({"type": "input", "data": "id\r"})

                    def revoke_permission():
                        group.permissions.remove(permission)

                    await sync_to_async(revoke_permission)()
                    await asyncio.wait_for(revocation_delivered.wait(), timeout=3)
                    resume.set()
                    try:
                        status = await communicator.receive_json_from(timeout=3)
                    except TimeoutError:
                        self.fail(
                            "Pending revocation must close the terminal "
                            "before relaying starts."
                        )
                    self.assertEqual(
                        status,
                        {"status": "error", "reason": "authorization_revoked"},
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4403
                    )
                    process.stdin.write.assert_not_called()
                    connection.close.assert_called_once_with()
                finally:
                    resume.set()
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(exercise)()

    def test_input_received_after_ready_is_executed_once_relay_starts(self):
        async def exercise():
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            process.stdin.drain = AsyncMock()
            input_written = asyncio.Event()
            process.stdin.write.side_effect = lambda data: input_written.set()
            paused = asyncio.Event()
            resume = asyncio.Event()
            real_check_pending = TerminalConsumer.check_pending_authorization
            pending_check_count = 0

            async def pausing_check_pending(consumer):
                nonlocal pending_check_count
                pending_check_count += 1
                if pending_check_count == 2:
                    # Pause the relay-start pending check, after ready
                    # has been sent and before relay tasks are created.
                    paused.set()
                    await resume.wait()
                await real_check_pending(consumer)

            input_handled = asyncio.Event()
            real_handle_input = TerminalConsumer._handle_input_msg

            def tracking_handle_input(consumer, message):
                result = real_handle_input(consumer, message)
                input_handled.set()
                return result

            communicator = _terminal_communicator(
                user=self.user, device_id=self.device.pk
            )
            with (
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(
                    TerminalConsumer,
                    "check_pending_authorization",
                    pausing_check_pending,
                ),
                patch.object(
                    TerminalConsumer, "_handle_input_msg", tracking_handle_input
                ),
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    self.assertEqual(
                        await communicator.receive_json_from(timeout=3),
                        {"status": "ready"},
                    )
                    await asyncio.wait_for(paused.wait(), timeout=3)
                    await communicator.send_json_to({"type": "input", "data": "id\r"})
                    await asyncio.wait_for(input_handled.wait(), timeout=3)
                    resume.set()
                    try:
                        await asyncio.wait_for(input_written.wait(), timeout=3)
                    except TimeoutError:
                        self.fail(
                            "Input received after ready must be queued "
                            "and written once relaying starts."
                        )
                    process.stdin.write.assert_called_once_with(b"id\r")
                finally:
                    resume.set()
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(exercise)()

    def test_input_before_ready_is_dropped_and_input_after_ready_is_executed(self):
        async def exercise():
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            process.stdin.drain = AsyncMock()
            written = []
            input_written = asyncio.Event()

            def record_write(data):
                written.append(data)
                input_written.set()

            process.stdin.write.side_effect = record_write
            paused = asyncio.Event()
            resume = asyncio.Event()
            real_check_authorization = TerminalConsumer.check_authorization
            check_count = 0

            async def pausing_check_authorization(consumer):
                nonlocal check_count
                check_count += 1
                await real_check_authorization(consumer)
                if check_count == 2:
                    # Pause after the post-PTY recheck, before the
                    # pre-ready pending check and gate opening.
                    paused.set()
                    await resume.wait()

            input_handled = asyncio.Event()
            real_handle_input = TerminalConsumer._handle_input_msg

            def tracking_handle_input(consumer, message):
                result = real_handle_input(consumer, message)
                input_handled.set()
                return result

            communicator = _terminal_communicator(
                user=self.user, device_id=self.device.pk
            )
            with (
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(
                    TerminalConsumer,
                    "check_authorization",
                    pausing_check_authorization,
                ),
                patch.object(
                    TerminalConsumer, "_handle_input_msg", tracking_handle_input
                ),
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    await asyncio.wait_for(paused.wait(), timeout=3)
                    await communicator.send_json_to(
                        {"type": "input", "data": "first\r"}
                    )
                    await asyncio.wait_for(input_handled.wait(), timeout=3)
                    resume.set()
                    self.assertEqual(
                        await communicator.receive_json_from(timeout=3),
                        {"status": "ready"},
                    )
                    await communicator.send_json_to(
                        {"type": "input", "data": "second\r"}
                    )
                    try:
                        await asyncio.wait_for(input_written.wait(), timeout=3)
                    except TimeoutError:
                        self.fail(
                            "Input received after ready must be executed "
                            "once relaying starts."
                        )
                    self.assertEqual(written, [b"second\r"])
                    process.stdin.write.assert_called_once_with(b"second\r")
                finally:
                    resume.set()
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(exercise)()

    def test_notice_during_relay_start_check_denies_before_input_executes(self):
        manager = self._create_administrator(
            organizations=[self.org], username="manager"
        )
        group = manager.groups.get(name="Administrator")
        permission = group.permissions.get(
            content_type__app_label="connection",
            content_type__model="command",
            codename="open_webshell",
        )

        async def exercise():
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            process.stdin.drain = AsyncMock()
            paused = asyncio.Event()
            resume = asyncio.Event()
            consumers_seen = []
            real_check_authorization = TerminalConsumer.check_authorization
            real_check_pending = TerminalConsumer.check_pending_authorization
            check_count = 0
            pending_check_count = 0

            async def pausing_check_authorization(consumer):
                nonlocal check_count
                check_count += 1
                await real_check_authorization(consumer)
                if check_count == 3:
                    # The first recheck triggered by the pending notice
                    # at relay start. Pause it after it passes, then
                    # let the test revoke access and deliver another
                    # notice before it returns.
                    consumers_seen.append(consumer)
                    paused.set()
                    await resume.wait()

            async def setting_pending_notice(consumer):
                nonlocal pending_check_count
                pending_check_count += 1
                if pending_check_count == 2:
                    # Simulate a notice already pending when the
                    # relay-start pending check begins.
                    consumer.authorization_requested.set()
                await real_check_pending(consumer)

            input_handled = asyncio.Event()
            real_handle_input = TerminalConsumer._handle_input_msg

            def tracking_handle_input(consumer, message):
                result = real_handle_input(consumer, message)
                input_handled.set()
                return result

            communicator = _terminal_communicator(
                user=manager, device_id=self.device.pk
            )
            with (
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(
                    TerminalConsumer,
                    "check_authorization",
                    pausing_check_authorization,
                ),
                patch.object(
                    TerminalConsumer,
                    "check_pending_authorization",
                    setting_pending_notice,
                ),
                patch.object(consumers.logger, "warning") as warning,
                patch.object(
                    TerminalConsumer, "_handle_input_msg", tracking_handle_input
                ),
            ):
                try:
                    self.assertEqual((await communicator.connect())[0], True)
                    self.assertEqual(
                        await communicator.receive_json_from(timeout=3),
                        {"status": "ready"},
                    )
                    await asyncio.wait_for(paused.wait(), timeout=3)
                    await communicator.send_json_to({"type": "input", "data": "id\r"})
                    await asyncio.wait_for(input_handled.wait(), timeout=3)

                    def revoke_permission():
                        group.permissions.remove(permission)

                    await sync_to_async(revoke_permission)()
                    consumers_seen[0].authorization_requested.set()
                    resume.set()
                    try:
                        status = await communicator.receive_json_from(timeout=3)
                    except TimeoutError:
                        self.fail(
                            "A notice arriving during the relay-start "
                            "check must deny the terminal before relaying."
                        )
                    self.assertEqual(
                        status,
                        {"status": "error", "reason": "authorization_revoked"},
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4403
                    )
                    process.stdin.write.assert_not_called()
                    connection.close.assert_called_once_with()
                    warning.assert_called_once()
                    self.assertEqual(
                        warning.call_args.args, ("Web Shell access revoked",)
                    )
                    context = warning.call_args.kwargs["extra"]
                    self.assertEqual(context["webshell_user_id"], manager.pk)
                    self.assertEqual(context["webshell_device_id"], self.device.pk)
                    session_id = context["webshell_session_id"]
                    self.assertEqual(str(UUID(session_id)), session_id)
                finally:
                    resume.set()
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        async_to_sync(exercise)()

    def test_restricting_command_policy_closes_established_terminal(self):
        operator = self._create_operator(organizations=[self.org], username="operator")

        def restrict_commands():
            ORGANIZATION_ENABLED_COMMANDS[str(self.org.pk)] = ("reboot",)

        # Django settings are process configuration, not model state. There is
        # no model signal for this change, so the periodic recheck must catch it.
        with patch.dict(ORGANIZATION_ENABLED_COMMANDS, {str(self.org.pk): ("custom",)}):
            self._assert_terminal_revoked(
                operator, restrict_commands, authorization_interval=0.05
            )


class TestTerminalProtocol(SimpleTestCase):
    async def _connect(self):
        communicator = _terminal_communicator(
            user=Mock(pk=123), device_id="test-device"
        )
        connected, _ = await communicator.connect()
        self.assertEqual(connected, True)
        return communicator

    async def test_unauthorized_socket_never_connects_to_ssh(self):
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=False)),
            patch.object(consumers, "connect_to_device") as connect,
        ):
            communicator = _terminal_communicator(
                user=AnonymousUser(), device_id="test-device"
            )
            try:
                connected, code = await communicator.connect()
                self.assertEqual((connected, code), (False, 4403))
                connect.assert_not_called()
            finally:
                await communicator.disconnect()

    async def test_disconnect_during_connect_cancels_connection_task(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def stalled_connection(user, device_id):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch.object(consumers, "connect_to_device", stalled_connection),
        ):
            communicator = await self._connect()
            await asyncio.wait_for(started.wait(), 1)
            await communicator.disconnect()
            self.assertEqual(cancelled.is_set(), True)

    async def test_disconnect_during_device_authorization_never_starts_ssh(self):
        authorizing = asyncio.Event()

        async def stalled_authorization(user, device_id):
            authorizing.set()
            await asyncio.Future()

        with (
            patch.object(consumers, "authorize", stalled_authorization),
            patch.object(consumers, "connect_to_device") as connect,
        ):
            communicator = _terminal_communicator(user=Mock(), device_id="test-device")
            await communicator.send_input({"type": "websocket.connect"})
            await asyncio.wait_for(authorizing.wait(), 1)
            try:
                await communicator.send_input(
                    {"type": "websocket.disconnect", "code": 1000}
                )
                # The stalled authorization stays in place: the consumer must
                # finish on disconnect without it. Timeout only bounds failure.
                await asyncio.wait_for(communicator.future, timeout=5)
                connect.assert_not_called()
            finally:
                communicator.future.cancel()
                await asyncio.gather(communicator.future, return_exceptions=True)

    async def test_slow_client_must_acknowledge_before_more_output(self):
        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"x" * 16384)
        connection = _mock_connection(process)
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.connect_to_device",
                AsyncMock(return_value=connection),
            ),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            self.assertEqual(len(await communicator.receive_from()), 16384)
            self.assertEqual(len(await communicator.receive_from()), 16384)
            self.assertEqual(len(await communicator.receive_from()), 16384)
            self.assertEqual(len(await communicator.receive_from()), 16384)
            self.assertEqual(await communicator.receive_nothing(timeout=0.05), True)
            self.assertEqual(process.stdout.read.await_count, 4)
            await communicator.send_json_to({"type": "ack", "bytes": 16384})
            self.assertEqual(len(await communicator.receive_from()), 16384)
            await communicator.disconnect()

    async def test_input_resize_output_and_cleanup(self):
        output = asyncio.Queue()
        process = Mock()

        async def read_output(size):
            return await output.get()

        process.stdout.read = AsyncMock(side_effect=read_output)
        process.stdin.drain = AsyncMock()
        resized = asyncio.Event()
        process.change_terminal_size.side_effect = lambda cols, rows: resized.set()
        connection = _mock_connection(process)

        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.connect_to_device",
                AsyncMock(return_value=connection),
            ),
        ):
            communicator = await self._connect()
            self.assertEqual(
                await communicator.receive_json_from(), {"status": "ready"}
            )
            await communicator.send_json_to({"type": "input", "data": "echo hello\r"})
            await communicator.send_json_to({"type": "resize", "cols": 120, "rows": 40})
            await asyncio.wait_for(resized.wait(), 1)
            await output.put(b"hello\r\n")
            self.assertEqual(await communicator.receive_from(), b"hello\r\n")
            process.stdin.write.assert_called_once_with(b"echo hello\r")
            process.change_terminal_size.assert_called_once_with(120, 40)
            await communicator.disconnect()
            connection.close.assert_called_once_with()
            connection.wait_closed.assert_awaited_once()

    async def test_connection_failure_hides_backend_exception(self):
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.connect_to_device",
                AsyncMock(side_effect=OSError("sensitive-password")),
            ),
        ):
            communicator = await self._connect()
            self.assertEqual(
                await communicator.receive_json_from(),
                {"status": "error", "message": "SSH connection failed."},
            )
            self.assertEqual((await communicator.receive_output())["code"], 4500)
            await communicator.disconnect()

    async def test_destination_override_is_rejected(self):
        connection = Mock()
        process = Mock()

        async def wait_for_output(size):
            await asyncio.Future()

        process.stdout.read = AsyncMock(side_effect=wait_for_output)
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.connect_to_device",
                AsyncMock(return_value=connection),
            ),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            await communicator.send_json_to(
                {"type": "input", "data": "id\r", "hostname": "192.0.2.99"}
            )
            self.assertEqual((await communicator.receive_output())["code"], 4400)
            process.stdin.write.assert_not_called()
            await communicator.disconnect()

    async def test_ssh_loss_while_writing_input_closes_session(self):
        async def stalled_output(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=stalled_output)
        process.stdin.write.side_effect = asyncssh.ConnectionLost("synthetic failure")
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.connect_to_device",
                AsyncMock(return_value=connection),
            ),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            await communicator.send_json_to({"type": "input", "data": "id\r"})
            self.assertEqual(
                await communicator.receive_json_from(),
                {"status": "error", "reason": "device_lost"},
            )
            self.assertEqual((await communicator.receive_output())["code"], 4500)
            await communicator.disconnect()
            connection.close.assert_called_once_with()

    async def test_channel_layer_failure_releases_ssh_and_relay(self):
        broker_failed = asyncio.Event()
        read_stopped = asyncio.Event()
        write_stopped = asyncio.Event()
        writing = asyncio.Event()

        async def receive_channel_message(channel_name):
            await broker_failed.wait()
            raise RedisConnectionError("Channel layer unavailable")

        async def stalled_output(size):
            try:
                await asyncio.Future()
            finally:
                read_stopped.set()

        async def stalled_input():
            writing.set()
            try:
                await asyncio.Future()
            finally:
                write_stopped.set()

        connection, process = _mock_ssh_session(read_output=stalled_output)
        process.stdin.drain = stalled_input
        with (
            override_settings(
                CHANNEL_LAYERS={
                    "default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}
                }
            ),
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.connect_to_device",
                AsyncMock(return_value=connection),
            ),
        ):
            default_layer = get_channel_layer()
            with patch.object(default_layer, "receive", receive_channel_message):
                communicator = await self._connect()
                try:
                    self.assertEqual(
                        await communicator.receive_json_from(), {"status": "ready"}
                    )
                    await communicator.send_json_to({"type": "input", "data": "ping"})
                    await asyncio.wait_for(writing.wait(), 1)
                    broker_failed.set()
                    with self.assertRaises(RedisConnectionError):
                        await communicator.wait(timeout=0.5)
                    connection.close.assert_called_once_with()
                    connection.wait_closed.assert_awaited_once_with()
                    self.assertEqual(read_stopped.is_set(), True)
                    self.assertEqual(write_stopped.is_set(), True)
                finally:
                    communicator.future.cancel()
                    await asyncio.gather(communicator.future, return_exceptions=True)

    async def test_cancelling_asgi_application_closes_ssh(self):
        output = asyncio.Queue()

        async def read_output(size):
            return await output.get()

        connection, process = _mock_ssh_session(read_output=read_output)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            consumer = communicator.future
            consumer.cancel()
            try:
                await consumer
            except asyncio.CancelledError:
                pass
            try:
                connection.close.assert_called_once_with()
            finally:
                # Unblock the old relay on failure so the test itself cannot leak it.
                await output.put(b"")
                await asyncio.sleep(0)

    async def test_stalled_pty_times_out_and_closes_ssh(self):
        async def withhold_pty(**kwargs):
            await asyncio.Future()

        connection = Mock()
        connection.create_process = AsyncMock(side_effect=withhold_pty)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(TerminalConsumer, "setup_timeout", 0.05, create=True),
        ):
            communicator = await self._connect()
            try:
                self.assertEqual(
                    await communicator.receive_json_from(timeout=5),
                    {"status": "error", "reason": "setup_timeout"},
                )
                self.assertEqual((await communicator.receive_output())["code"], 4500)
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect()

    async def test_stalled_graceful_close_aborts_transport(self):
        async def wait_closed():
            await asyncio.Future()

        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"")
        connection = _mock_connection(process, wait_closed=wait_closed)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(TerminalConsumer, "close_timeout", 0.05, create=True),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            try:
                await communicator.receive_json_from(timeout=5)
                await communicator.receive_output()
                connection.abort.assert_called_once_with()
            finally:
                await communicator.disconnect(timeout=0.15)

    async def test_unacknowledged_output_ends_stalled_session(self):
        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"x" * 16384)
        connection = _mock_connection(process)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(TerminalConsumer, "io_timeout", 0.05, create=True),
        ):
            communicator = await self._connect()
            try:
                await communicator.receive_json_from()
                for _ in range(4):
                    self.assertEqual(len(await communicator.receive_from()), 16384)
                self.assertEqual(
                    await communicator.receive_json_from(timeout=5),
                    {"status": "error", "reason": "stalled"},
                )
                self.assertEqual((await communicator.receive_output())["code"], 4500)
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect()

    async def test_disconnect_is_dispatched_while_ssh_input_is_blocked(self):
        writing = asyncio.Event()

        async def drain():
            writing.set()
            await asyncio.Future()

        async def read(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=read)
        process.stdin.drain = AsyncMock(side_effect=drain)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            await communicator.send_json_to({"type": "input", "data": "id\r"})
            await asyncio.wait_for(writing.wait(), 1)
            await communicator.send_json_to({"type": "disconnect"})
            try:
                self.assertEqual(
                    await communicator.receive_json_from(timeout=5),
                    {"status": "closed"},
                )
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect(timeout=0.15)

    async def test_healthy_terminal_accepts_input_while_auth_thread_is_busy(self):
        writing = asyncio.Event()
        started = threading.Event()
        release = threading.Event()

        def delayed_lookup():
            started.set()
            # Released only by the finally block below, after the relay
            # assertion settles, so the lane stays blocked for the whole test.
            release.wait()

        async def read(size):
            await asyncio.Future()

        async def drain():
            writing.set()

        connection, process = _mock_ssh_session(read_output=read)
        process.stdin.drain = AsyncMock(side_effect=drain)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            lookup = asyncio.create_task(sync_to_async(delayed_lookup)())
            try:
                self.assertEqual(await asyncio.to_thread(started.wait, 1), True)
                await communicator.send_json_to({"type": "input", "data": "id\r"})

                # The stalled lookup stays in place until the input is
                # written. Timeout only bounds failure.
                await asyncio.wait_for(writing.wait(), timeout=5)
            finally:
                release.set()
                await lookup
                await communicator.disconnect()

    async def test_late_keystroke_does_not_discard_output_after_shell_exit(self):
        output = asyncio.Queue()
        attempted_input = asyncio.Event()
        process = Mock()
        process.returncode = 7

        async def read(size):
            return await output.get()

        def broken_pipe(data):
            attempted_input.set()
            raise BrokenPipeError

        process.stdout.read = AsyncMock(side_effect=read)
        process.stdin.write.side_effect = broken_pipe
        connection = _mock_connection(process)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(TerminalConsumer, "max_unacknowledged_output", 4),
        ):
            communicator = await self._connect()
            try:
                await communicator.receive_json_from()
                await output.put(b"abcd")
                await output.put(b"end")
                await output.put(b"")
                self.assertEqual(await communicator.receive_from(), b"abcd")
                await communicator.send_json_to({"type": "input", "data": "x"})
                await asyncio.wait_for(attempted_input.wait(), 1)
                await communicator.send_json_to({"type": "ack", "bytes": 4})
                self.assertEqual(await communicator.receive_from(), b"end")
                await communicator.send_json_to({"type": "ack", "bytes": 3})
                self.assertEqual(
                    await communicator.receive_json_from(), {"status": "closed"}
                )
            finally:
                await communicator.disconnect()

    async def test_authorization_failure_closes_without_connecting_to_ssh(self):
        async def stalled_authorization(user, device_id):
            await asyncio.Future()

        async def check_failure(side_effect, expected_reason):
            user = Mock(pk=123)
            with (
                patch.object(consumers, "authorize", side_effect=side_effect),
                patch.object(consumers, "connect_to_device") as connect,
                patch.object(TerminalConsumer, "authorization_timeout", 0.05),
                patch.object(consumers.logger, "warning") as warning,
                patch.object(consumers.logger, "error") as error,
            ):
                communicator = _terminal_communicator(
                    user=user, device_id="test-device"
                )
                try:
                    self.assertEqual(await communicator.connect(), (False, 4500))
                    connect.assert_not_called()
                    warning.assert_not_called()
                    error.assert_called_once()
                    (message,) = error.call_args.args
                    context = error.call_args.kwargs["extra"]
                    self.assertEqual(message, "Web Shell session rejected")
                    self.assertEqual(
                        context["webshell_failure_reason"], expected_reason
                    )
                    self.assertEqual(context["webshell_user_id"], 123)
                    self.assertEqual(context["webshell_device_id"], "test-device")
                    self.assertIn("webshell_session_id", context)
                    self.assertNotIn("database unavailable", str(error.call_args))
                    self.assertNotIn("sensitive-password", str(error.call_args))
                finally:
                    await communicator.disconnect()

        with self.subTest("database failure"):
            await check_failure(
                DatabaseError("database unavailable"),
                "authorization_database_error",
            )

        with self.subTest("authorization timeout"):
            await check_failure(stalled_authorization, "authorization_timeout")

        with self.subTest("authorization backend failure"):
            await check_failure(
                RuntimeError("sensitive-password"), "authorization_unavailable"
            )

    async def test_denied_authorization_logs_safe_reason_without_device_lookup(self):
        user = Mock(pk=321)
        with (
            patch.object(consumers, "authorize", return_value=False),
            patch.object(consumers, "connect_to_device") as connect,
            patch.object(consumers.logger, "warning") as warning,
        ):
            communicator = _terminal_communicator(user=user, device_id="test-device")
            try:
                self.assertEqual(await communicator.connect(), (False, 4403))
                connect.assert_not_called()
                warning.assert_called_once()
                (message,) = warning.call_args.args
                context = warning.call_args.kwargs["extra"]
                self.assertEqual(message, "Web Shell session rejected")
                self.assertEqual(
                    context["webshell_failure_reason"], "authorization_denied"
                )
                self.assertEqual(context["webshell_user_id"], 321)
                self.assertEqual(context["webshell_device_id"], "test-device")
                self.assertIn("webshell_session_id", context)
            finally:
                await communicator.disconnect()

    async def test_ssh_setup_failures_report_safe_status_and_close(self):
        async def check_failure(error, expected_status, expected_code):
            with (
                patch.object(consumers, "authorize", return_value=True),
                patch.object(consumers, "connect_to_device", side_effect=error),
                patch.object(consumers.logger, "warning") as warning,
            ):
                communicator = await self._connect()
                try:
                    self.assertEqual(
                        await communicator.receive_json_from(), expected_status
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], expected_code
                    )
                    if isinstance(error, RuntimeError):
                        warning.assert_called_once()
                        self.assertNotIn("sensitive-password", str(warning.call_args))
                finally:
                    await communicator.disconnect()

        with self.subTest("no working connection"):
            await check_failure(
                NoWorkingDeviceConnectionError(connection=None),
                {"status": "error", "reason": "no_connection"},
                4500,
            )

        with self.subTest("host key rejected"):
            await check_failure(
                asyncssh.HostKeyNotVerifiable("untrusted host"),
                {"status": "error", "reason": "host_key"},
                4500,
            )

        with self.subTest("SSH authentication rejected"):
            await check_failure(
                asyncssh.PermissionDenied("authentication failed"),
                {"status": "error", "reason": "authentication"},
                4500,
            )

        with self.subTest("unexpected exception does not expose credentials"):
            await check_failure(
                RuntimeError("sensitive-password"),
                {"status": "error", "message": "SSH connection failed."},
                4500,
            )

    async def test_invalid_terminal_messages_close_without_writing_to_ssh(self):
        async def check_message(message=None, binary=None):
            async def stalled_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=stalled_output)
            with (
                patch.object(consumers, "authorize", return_value=True),
                patch.object(consumers, "connect_to_device", return_value=connection),
            ):
                communicator = await self._connect()
                try:
                    self.assertEqual(
                        await communicator.receive_json_from(), {"status": "ready"}
                    )
                    if binary is not None:
                        await communicator.send_to(bytes_data=binary)
                    else:
                        await communicator.send_json_to(message)
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4400
                    )
                    process.stdin.write.assert_not_called()
                    process.change_terminal_size.assert_not_called()
                    connection.close.assert_called_once_with()
                finally:
                    await communicator.disconnect()

        with self.subTest("binary message"):
            await check_message(binary=b"input")

        with self.subTest("message exceeds maximum size"):
            await check_message({"type": "input", "data": "x" * 32768})

        with self.subTest("JSON is not an object"):
            await check_message(["input"])

        with self.subTest("acknowledges bytes not sent"):
            await check_message({"type": "ack", "bytes": 1})

        with self.subTest("terminal dimensions outside allowed range"):
            await check_message({"type": "resize", "cols": 501, "rows": 24})

        with self.subTest("input is not a string"):
            await check_message({"type": "input", "data": 1})

        with self.subTest("empty input"):
            await check_message({"type": "input", "data": ""})

        with self.subTest("input exceeds maximum size"):
            await check_message({"type": "input", "data": "x" * 16385})

    async def test_full_input_queue_closes_session(self):
        writing = asyncio.Event()

        async def stalled_drain():
            writing.set()
            await asyncio.Future()

        async def stalled_output(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=stalled_output)
        process.stdin.drain = AsyncMock(side_effect=stalled_drain)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(TerminalConsumer, "input_queue_size", 1),
        ):
            communicator = await self._connect()
            try:
                self.assertEqual(
                    await communicator.receive_json_from(), {"status": "ready"}
                )
                await communicator.send_json_to({"type": "input", "data": "first"})
                await asyncio.wait_for(writing.wait(), 1)
                await communicator.send_json_to({"type": "input", "data": "queued"})
                await communicator.send_json_to({"type": "input", "data": "overflow"})
                self.assertEqual(
                    await communicator.receive_json_from(),
                    {"status": "error", "reason": "input_full"},
                )
                self.assertEqual((await communicator.receive_output())["code"], 4500)
                process.stdin.write.assert_called_once_with(b"first")
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect()

    async def test_resize_failure_closes_session_and_ssh(self):
        async def stalled_output(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=stalled_output)
        process.change_terminal_size.side_effect = OSError("connection lost")
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            try:
                self.assertEqual(
                    await communicator.receive_json_from(), {"status": "ready"}
                )
                await communicator.send_json_to(
                    {"type": "resize", "cols": 80, "rows": 24}
                )
                self.assertEqual((await communicator.receive_output())["code"], 4500)
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect()

    async def test_broken_input_pipe_before_shell_exit_reports_device_loss(self):
        async def stalled_output(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=stalled_output)
        process.returncode = None
        process.stdin.write.side_effect = BrokenPipeError()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            try:
                self.assertEqual(
                    await communicator.receive_json_from(), {"status": "ready"}
                )
                await communicator.send_json_to({"type": "input", "data": "id\r"})
                self.assertEqual(
                    await communicator.receive_json_from(),
                    {"status": "error", "reason": "device_lost"},
                )
                self.assertEqual((await communicator.receive_output())["code"], 4500)
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect()

    async def test_disconnect_during_ssh_close_aborts_transport(self):
        closing = asyncio.Event()

        async def wait_closed():
            closing.set()
            await asyncio.Future()

        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"")
        connection = _mock_connection(process, wait_closed=wait_closed)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            self.assertEqual(
                await communicator.receive_json_from(), {"status": "ready"}
            )
            await asyncio.wait_for(closing.wait(), 1)
            await communicator.disconnect()
            connection.close.assert_called_once_with()
            connection.abort.assert_called_once_with()

    def test_route_passes_device_uuid_to_consumer(self):
        device_id = uuid4()
        route = get_routes()[0]
        match = route.resolve(f"ws/webshell/{device_id}/")
        self.assertEqual(match.kwargs, {"device_id": device_id})

    async def test_authorization_messages_recheck_without_closing_allowed_session(
        self,
    ):
        rechecking = asyncio.Event()
        output = asyncio.Queue()

        async def read_output(size):
            return await output.get()

        connection, process = _mock_ssh_session(read_output=read_output)
        process.stdin.drain = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True) as authorize_mock,
            patch.object(consumers, "connect_to_device", return_value=connection),
        ):
            communicator = await self._connect()
            try:
                self.assertEqual(
                    await communicator.receive_json_from(), {"status": "ready"}
                )

                async def allow(user, device_id):
                    rechecking.set()
                    return True

                authorize_mock.side_effect = allow
                await get_channel_layer().group_send(
                    consumers.user_group(123), {"type": "authorization.changed"}
                )
                await asyncio.wait_for(rechecking.wait(), timeout=1)
                await output.put(b"still connected")
                self.assertEqual(await communicator.receive_from(), b"still connected")
                await communicator.send_json_to({"type": "ack", "bytes": 15})
                connection.close.assert_not_called()
            finally:
                await communicator.disconnect()

    async def test_reauthorization_failure_closes_established_terminal(self):
        async def stalled_authorization(user, device_id):
            await asyncio.Future()

        async def check_failure(failure):
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            with (
                patch.object(
                    consumers, "authorize", return_value=True
                ) as authorize_mock,
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(TerminalConsumer, "authorization_timeout", 0.05),
                patch.object(consumers.logger, "warning") as warning,
                patch.object(consumers.logger, "error") as error,
            ):
                communicator = await self._connect()
                try:
                    self.assertEqual(
                        await communicator.receive_json_from(), {"status": "ready"}
                    )
                    authorize_mock.side_effect = failure
                    await get_channel_layer().group_send(
                        consumers.user_group(123), {"type": "authorization.changed"}
                    )
                    self.assertEqual(
                        await communicator.receive_json_from(),
                        {"status": "error", "reason": "authorization_unavailable"},
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4500
                    )
                    connection.close.assert_called_once_with()
                    error.assert_called_once()
                    warning.assert_not_called()
                    self.assertNotIn("database secret", str(error.call_args))
                finally:
                    await communicator.disconnect()

        with self.subTest("database unavailable"):
            await check_failure(DatabaseError("database secret"))

        with self.subTest("authorization timed out"):
            await check_failure(stalled_authorization)

    async def test_disconnect_cancels_authorization_watcher_and_discards_groups(self):
        watching = asyncio.Event()
        stopped = asyncio.Event()

        async def watch(consumer):
            watching.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        async def read_output(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=read_output)
        layer = get_channel_layer()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(TerminalConsumer, "watch_authorization", watch),
            patch.object(layer, "group_discard", wraps=layer.group_discard) as discard,
        ):
            communicator = await self._connect()
            self.assertEqual(
                await communicator.receive_json_from(), {"status": "ready"}
            )
            await asyncio.wait_for(watching.wait(), timeout=1)
            await communicator.disconnect()
            self.assertEqual(stopped.is_set(), True)
            self.assertEqual(
                {call.args[0] for call in discard.await_args_list},
                {
                    consumers.user_group(123),
                    consumers.device_group("test-device"),
                    consumers.AUTHORIZATION_GROUP,
                },
            )

    async def test_revocation_during_pty_creation_denies_without_ready_or_output(self):
        revoked = asyncio.Event()

        async def authorize_until_revoked(user, device_id):
            return not revoked.is_set()

        async def stalled_output(size):
            await asyncio.Future()

        connection, process = _mock_ssh_session(read_output=stalled_output)

        async def create_process_after_revocation(**kwargs):
            revoked.set()
            return process

        connection.create_process = AsyncMock(
            side_effect=create_process_after_revocation
        )
        with (
            patch.object(consumers, "authorize", authorize_until_revoked),
            patch.object(consumers, "connect_to_device", return_value=connection),
            patch.object(consumers.logger, "warning") as warning,
        ):
            communicator = await self._connect()
            try:
                status = await communicator.receive_json_from(timeout=5)
                self.assertEqual(
                    status,
                    {"status": "error", "reason": "authorization_revoked"},
                    "Revocation during PTY creation must deny the session "
                    "instead of sending ready.",
                )
                self.assertEqual((await communicator.receive_output())["code"], 4403)
                process.stdout.read.assert_not_awaited()
                process.stdin.write.assert_not_called()
                connection.close.assert_called_once_with()
                warning.assert_called_once()
                self.assertEqual(warning.call_args.args, ("Web Shell access revoked",))
            finally:
                await communicator.disconnect()

    async def test_continuous_notices_bound_pending_authorization_at_startup(self):
        async def check_boundary(*, after_ready):
            async def read_output(size):
                await asyncio.Future()

            connection, process = _mock_ssh_session(read_output=read_output)
            real_check_pending = TerminalConsumer.check_pending_authorization
            pending_checks = 0
            repeated_checks = 0
            deadline = asyncio.timeout(None)
            check_blocked = asyncio.Event()

            async def notify_during_check(consumer):
                nonlocal repeated_checks
                repeated_checks += 1
                consumer.authorization_requested.set()
                if repeated_checks == 3:
                    # Expire only after two passing checks, regardless of scheduling.
                    deadline.reschedule(asyncio.get_running_loop().time())
                    await check_blocked.wait()

            async def check_pending_with_notices(consumer):
                nonlocal pending_checks
                pending_checks += 1
                if pending_checks == (2 if after_ready else 1):
                    consumer.authorization_requested.set()
                    startup_task = asyncio.current_task()
                    real_timeout = asyncio.timeout

                    def controlled_timeout(delay):
                        if asyncio.current_task() is startup_task:
                            return deadline
                        return real_timeout(delay)

                    with (
                        patch.object(
                            TerminalConsumer, "check_authorization", notify_during_check
                        ),
                        patch.object(consumers.asyncio, "timeout", controlled_timeout),
                    ):
                        await real_check_pending(consumer)
                else:
                    await real_check_pending(consumer)

            with (
                patch.object(consumers, "authorize", return_value=True),
                patch.object(consumers, "connect_to_device", return_value=connection),
                patch.object(
                    TerminalConsumer,
                    "check_pending_authorization",
                    check_pending_with_notices,
                ),
                patch.object(consumers.logger, "error") as error,
                patch.object(consumers.logger, "warning") as warning,
            ):
                communicator = await self._connect()
                try:
                    if after_ready:
                        self.assertEqual(
                            await communicator.receive_json_from(), {"status": "ready"}
                        )
                        await communicator.send_json_to(
                            {"type": "input", "data": "id\r"}
                        )
                    try:
                        status = await communicator.receive_json_from()
                    except TimeoutError:
                        self.fail(
                            "Continuous passing rechecks must not postpone startup indefinitely."
                        )
                    self.assertEqual(
                        status,
                        {"status": "error", "reason": "authorization_unavailable"},
                    )
                    self.assertEqual(
                        (await communicator.receive_output())["code"], 4500
                    )
                    self.assertEqual(repeated_checks, 3)
                    process.stdin.write.assert_not_called()
                    process.stdout.read.assert_not_awaited()
                    connection.close.assert_called_once_with()
                    connection.wait_closed.assert_awaited_once_with()
                    error.assert_called_once()
                    self.assertEqual(
                        error.call_args.args, ("Web Shell authorization unavailable",)
                    )
                    warning.assert_not_called()
                finally:
                    with suppress(asyncio.CancelledError):
                        await communicator.disconnect()

        with self.subTest("before ready"):
            await check_boundary(after_ready=False)

        with self.subTest("after ready before relay"):
            await check_boundary(after_ready=True)
