"""Verify Controller delegation, probe cleanup, and backend-only SSH options."""

import asyncio
import threading
from contextlib import contextmanager
from importlib import reload
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

import asyncssh
from django.test import SimpleTestCase, override_settings

from openwisp_webshell import settings as app_settings
from openwisp_webshell.channels.consumers import (
    connect_to_device,
    get_connection_parameters,
)


class TestSSHAdapter(SimpleTestCase):
    def setUp(self):
        self.user = Mock(is_authenticated=True, is_active=True, is_superuser=True)
        self.device = Mock()
        self.device.is_deactivated.return_value = False

    @contextmanager
    def _patch_probe(self, **probe):
        with (
            patch(
                "openwisp_webshell.channels.consumers.User.objects.get",
                return_value=self.user,
            ),
            patch(
                "openwisp_webshell.channels.consumers.Device.objects.select_related",
                return_value=Mock(get=Mock(return_value=self.device)),
            ),
            patch(
                "openwisp_webshell.channels.consumers.DeviceConnection.get_working_connection",
                **probe,
            ) as get_working,
        ):
            yield get_working

    async def test_controller_selected_destination_and_probe_cleanup(self):
        selected = Mock()
        selected.get_params.return_value = {"username": "root", "password": "secret"}
        transport = selected.connector_instance.shell.get_transport.return_value
        transport.sock.getpeername.return_value = (
            "2001:db8::1",
            2222,
            0,
            0,
        )
        with self._patch_probe(return_value=selected) as get_working:
            host, port, params = await get_connection_parameters(self.user, "device-id")
        self.assertEqual((host, port), ("2001:db8::1", 2222))
        self.assertEqual(params["password"], "secret")
        get_working.assert_called_once_with(self.device)
        selected.disconnect.assert_called_once_with()

    async def test_probe_closes_if_destination_extraction_fails(self):
        selected = Mock()
        selected.connector_instance.shell.get_transport.side_effect = OSError()
        with self._patch_probe(return_value=selected):
            with self.assertRaises(OSError):
                await get_connection_parameters(self.user, "device-id")
        selected.disconnect.assert_called_once_with()

    @patch.object(app_settings, "KNOWN_HOSTS_FILE", "/tmp/opencode/hosts.txt")
    async def test_password_disables_agent_and_default_keys(self):
        with (
            patch(
                "openwisp_webshell.channels.consumers.get_connection_parameters",
                AsyncMock(
                    return_value=(
                        "192.0.2.10",
                        2222,
                        {"username": "root", "password": "secret"},
                    )
                ),
            ),
            patch(
                "openwisp_webshell.channels.consumers.asyncssh.connect", AsyncMock()
            ) as connect,
        ):
            await connect_to_device(self.user, "device-id")
        options = connect.call_args.kwargs
        self.assertEqual(options["password"], "secret")
        self.assertEqual(options["client_keys"], None)
        self.assertEqual(options["agent_path"], None)
        self.assertEqual(options["config"], None)
        self.assertEqual(options["known_hosts"], "/tmp/opencode/hosts.txt")
        self.assertEqual(options["port"], 2222)

    async def test_private_key_stays_in_backend(self):
        with (
            patch(
                "openwisp_webshell.channels.consumers.get_connection_parameters",
                AsyncMock(
                    return_value=(
                        "192.0.2.10",
                        22,
                        {
                            "username": "root",
                            "key": "private-key",
                            "passphrase": "secret",
                        },
                    )
                ),
            ),
            patch(
                "openwisp_webshell.channels.consumers.asyncssh.import_private_key"
            ) as import_key,
            patch(
                "openwisp_webshell.channels.consumers.asyncssh.connect", AsyncMock()
            ) as connect,
        ):
            await connect_to_device(self.user, "device-id")
        import_key.assert_called_once_with("private-key", "secret")
        self.assertEqual(
            connect.call_args.kwargs["client_keys"], [import_key.return_value]
        )
        self.assertNotIn("password", connect.call_args.kwargs)

    async def test_cancelling_real_ssh_login_closes_transport(self):
        authenticating = asyncio.Event()
        disconnected = asyncio.Event()

        class StalledSSHServer(asyncssh.SSHServer):
            async def begin_auth(self, username):
                authenticating.set()
                await asyncio.Future()

            def connection_lost(self, error):
                disconnected.set()

        host_key = asyncssh.generate_private_key("ssh-ed25519")
        server = await asyncssh.create_server(
            StalledSSHServer,
            "127.0.0.1",
            0,
            server_host_keys=[host_key],
        )
        try:
            # Trust only this fixture, regardless of the configured known hosts.
            with TemporaryDirectory() as directory:
                known_hosts = Path(directory) / "known_hosts"
                public_key = host_key.export_public_key("openssh").decode().strip()
                known_hosts.write_text(
                    f"[127.0.0.1]:{server.get_port()} {public_key}\n"
                )
                with (
                    patch.object(app_settings, "KNOWN_HOSTS_FILE", str(known_hosts)),
                    patch(
                        "openwisp_webshell.channels.consumers.get_connection_parameters",
                        AsyncMock(
                            return_value=(
                                "127.0.0.1",
                                server.get_port(),
                                {"username": "root", "password": "synthetic-password"},
                            )
                        ),
                    ),
                ):
                    connecting = asyncio.create_task(
                        connect_to_device(self.user, "synthetic-device")
                    )
                    try:
                        await asyncio.wait_for(authenticating.wait(), timeout=5)
                        connecting.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await connecting
                        await asyncio.wait_for(disconnected.wait(), timeout=5)
                    finally:
                        if not connecting.done():
                            connecting.cancel()
                        # Also retrieves the exception of a task that
                        # already failed, so no warning is left behind.
                        await asyncio.gather(connecting, return_exceptions=True)
        finally:
            server.close()
            await server.wait_closed()

    async def test_cancelled_controller_probe_still_disconnects_when_thread_returns(
        self,
    ):
        started = threading.Event()
        release = threading.Event()
        disconnected = threading.Event()
        selected = Mock()
        selected.get_params.return_value = {"username": "root", "password": "synthetic"}
        transport = selected.connector_instance.shell.get_transport.return_value
        transport.sock.getpeername.return_value = (
            "127.0.0.1",
            22,
        )
        selected.disconnect.side_effect = disconnected.set

        def delayed_probe(device):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("Test did not release the synthetic probe")
            return selected

        with self._patch_probe(side_effect=delayed_probe):
            task = asyncio.create_task(
                get_connection_parameters(self.user, "synthetic-device")
            )
            try:
                self.assertEqual(await asyncio.to_thread(started.wait, 5), True)
                task.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertEqual(await asyncio.to_thread(disconnected.wait, 5), True)
            finally:
                release.set()

    async def test_controller_probes_run_sequentially_without_blocking_event_loop(self):
        first_started = threading.Event()
        second_started = threading.Event()
        release = threading.Event()
        selected = Mock()
        transport = selected.connector_instance.shell.get_transport.return_value
        transport.sock.getpeername.return_value = (
            "127.0.0.1",
            22,
        )

        def delayed_probe(device):
            if not first_started.is_set():
                first_started.set()
                if not release.wait(timeout=5):
                    raise TimeoutError("Test did not release the first probe")
            else:
                second_started.set()
            return selected

        with self._patch_probe(side_effect=delayed_probe):
            first = asyncio.create_task(
                get_connection_parameters(self.user, "first-device")
            )
            second = None
            try:
                self.assertEqual(await asyncio.to_thread(first_started.wait, 1), True)
                second = asyncio.create_task(
                    get_connection_parameters(self.user, "second-device")
                )
                self.assertEqual(
                    await asyncio.to_thread(second_started.wait, 0.1),
                    False,
                    "A second Controller probe must wait for the first to finish.",
                )
            finally:
                release.set()
                # Settle both probes even if the first one failed, then
                # propagate the failure so the test still fails.
                probes = [first] + ([second] if second is not None else [])
                for result in await asyncio.gather(*probes, return_exceptions=True):
                    if isinstance(result, BaseException):
                        raise result
            self.assertEqual(second_started.is_set(), True)
            self.assertEqual(selected.disconnect.call_count, 2)

    def test_known_hosts_setting_is_loaded_from_django_settings(self):
        try:
            with patch("django.conf.settings", object()):
                reload(app_settings)
                self.assertEqual(app_settings.KNOWN_HOSTS_FILE, None)
            with override_settings(OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE="/path/hosts"):
                reload(app_settings)
                self.assertEqual(app_settings.KNOWN_HOSTS_FILE, "/path/hosts")
            with override_settings(OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE=None):
                reload(app_settings)
                self.assertEqual(app_settings.KNOWN_HOSTS_FILE, None)
        finally:
            reload(app_settings)
