"""Verify Controller delegation, probe cleanup, and backend-only SSH options."""

import asyncio
import threading
from unittest.mock import AsyncMock, Mock, patch

import asyncssh
from asgiref.sync import sync_to_async
from django.test import SimpleTestCase, override_settings

from openwisp_webshell.ssh import open_ssh, resolve_parameters


class TestSSHAdapter(SimpleTestCase):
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
        with (
            patch("openwisp_webshell.ssh.Device.objects.get") as get_device,
            patch(
                "openwisp_webshell.ssh.DeviceConnection.get_working_connection",
                return_value=selected,
            ) as get_working,
        ):
            host, port, params = await resolve_parameters("device-id")
        self.assertEqual((host, port), ("2001:db8::1", 2222))
        self.assertEqual(params["password"], "secret")
        get_working.assert_called_once_with(get_device.return_value)
        selected.disconnect.assert_called_once_with()

    async def test_probe_closes_if_destination_extraction_fails(self):
        selected = Mock()
        selected.connector_instance.shell.get_transport.side_effect = OSError()
        with (
            patch("openwisp_webshell.ssh.Device.objects.get"),
            patch(
                "openwisp_webshell.ssh.DeviceConnection.get_working_connection",
                return_value=selected,
            ),
        ):
            with self.assertRaises(OSError):
                await resolve_parameters("device-id")
        selected.disconnect.assert_called_once_with()

    @override_settings(OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE="/tmp/opencode/hosts.txt")
    async def test_password_disables_agent_and_default_keys(self):
        with (
            patch(
                "openwisp_webshell.ssh.resolve_parameters",
                AsyncMock(
                    return_value=(
                        "192.0.2.10",
                        2222,
                        {"username": "root", "password": "secret"},
                    )
                ),
            ),
            patch("openwisp_webshell.ssh.asyncssh.connect", AsyncMock()) as connect,
        ):
            await open_ssh("device-id")
        options = connect.call_args.kwargs
        self.assertEqual(options["password"], "secret")
        self.assertEqual(options["client_keys"], [])
        self.assertEqual(options["agent_path"], None)
        self.assertEqual(options["config"], None)
        self.assertEqual(options["known_hosts"], "/tmp/opencode/hosts.txt")
        self.assertEqual(options["port"], 2222)

    async def test_private_key_stays_in_backend(self):
        with (
            patch(
                "openwisp_webshell.ssh.resolve_parameters",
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
            patch("openwisp_webshell.ssh.asyncssh.import_private_key") as import_key,
            patch("openwisp_webshell.ssh.asyncssh.connect", AsyncMock()) as connect,
        ):
            await open_ssh("device-id")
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

        server = await asyncssh.create_server(
            StalledSSHServer,
            "127.0.0.1",
            0,
            server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
        )
        try:
            with patch(
                "openwisp_webshell.ssh.resolve_parameters",
                AsyncMock(
                    return_value=(
                        "127.0.0.1",
                        server.get_port(),
                        {"username": "root", "password": "synthetic-password"},
                    )
                ),
            ):
                connecting = asyncio.create_task(open_ssh("synthetic-device"))
                await asyncio.wait_for(authenticating.wait(), timeout=5)
                connecting.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await connecting
                await asyncio.wait_for(disconnected.wait(), timeout=5)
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

        with (
            patch("openwisp_webshell.ssh.Device.objects.get"),
            patch(
                "openwisp_webshell.ssh.DeviceConnection.get_working_connection",
                side_effect=delayed_probe,
            ),
        ):
            task = asyncio.create_task(resolve_parameters("synthetic-device"))
            try:
                self.assertEqual(await asyncio.to_thread(started.wait, 5), True)
                task.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertEqual(await asyncio.to_thread(disconnected.wait, 5), True)
            finally:
                release.set()

    async def test_abandoned_probes_count_towards_capacity_without_blocking_auth(self):
        started = threading.Semaphore(0)
        release = threading.Event()
        selected = Mock()
        transport = selected.connector_instance.shell.get_transport.return_value
        transport.sock.getpeername.return_value = (
            "127.0.0.1",
            22,
        )

        def delayed_probe(device):
            started.release()
            if not release.wait(timeout=5):
                raise TimeoutError("Test did not release its probes")
            return selected

        with (
            patch("openwisp_webshell.ssh.Device.objects.get"),
            patch(
                "openwisp_webshell.ssh.DeviceConnection.get_working_connection",
                side_effect=delayed_probe,
            ),
        ):
            abandoned = asyncio.create_task(resolve_parameters("abandoned-device"))
            pending = asyncio.create_task(resolve_parameters("pending-device"))
            try:
                self.assertEqual(
                    await asyncio.to_thread(started.acquire, True, 0.5), True
                )
                self.assertEqual(
                    await asyncio.to_thread(started.acquire, True, 0.5), True
                )
                abandoned.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await abandoned
                self.assertEqual(
                    await asyncio.wait_for(sync_to_async(lambda: "authorized")(), 0.5),
                    "authorized",
                )
                with self.assertRaisesRegex(RuntimeError, "SSH probe capacity"):
                    await asyncio.wait_for(resolve_parameters("excess-device"), 0.5)
            finally:
                release.set()
                await asyncio.gather(abandoned, pending, return_exceptions=True)
