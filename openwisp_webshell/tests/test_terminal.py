"""Exercise the native terminal protocol without requiring external SSH servers."""

import asyncio
import threading
from unittest.mock import AsyncMock, Mock, patch

import asyncssh
from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import AnonymousUser
from django.db import DatabaseError
from django.test import SimpleTestCase, override_settings
from redis.exceptions import ConnectionError as RedisConnectionError

from openwisp_controller.connection.exceptions import NoWorkingDeviceConnectionError
from openwisp_webshell.channels import consumers
from openwisp_webshell.channels.consumers import TerminalConsumer
from openwisp_webshell.channels.routing import get_routes
from openwisp_webshell.ssh import ProbeBusy


class TestTerminalProtocol(SimpleTestCase):
    async def _connect(self):
        communicator = WebsocketCommunicator(TerminalConsumer.as_asgi(), "/")
        communicator.scope.update(
            user=Mock(), url_route={"kwargs": {"device_id": "test-device"}}
        )
        connected, _ = await communicator.connect()
        self.assertEqual(connected, True)
        return communicator

    async def test_unauthorized_socket_never_connects_to_ssh(self):
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=False)),
            patch.object(consumers, "open_ssh") as open_ssh,
        ):
            communicator = WebsocketCommunicator(TerminalConsumer.as_asgi(), "/")
            communicator.scope.update(
                user=AnonymousUser(),
                url_route={"kwargs": {"device_id": "test-device"}},
            )
            connected, code = await communicator.connect()
            self.assertEqual((connected, code), (False, 4403))
            open_ssh.assert_not_called()

    async def test_disconnect_during_connect_cancels_connection_task(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def stalled_connection(device_id):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch.object(consumers, "open_ssh", stalled_connection),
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
            patch.object(consumers, "open_ssh") as open_ssh,
        ):
            communicator = WebsocketCommunicator(TerminalConsumer.as_asgi(), "/")
            communicator.scope.update(
                user=Mock(), url_route={"kwargs": {"device_id": "test-device"}}
            )
            await communicator.send_input({"type": "websocket.connect"})
            await asyncio.wait_for(authorizing.wait(), 1)
            try:
                await communicator.send_input(
                    {"type": "websocket.disconnect", "code": 1000}
                )
                done, _ = await asyncio.wait((communicator.future,), timeout=0.15)
                self.assertEqual(communicator.future in done, True)
                open_ssh.assert_not_called()
            finally:
                communicator.future.cancel()
                await asyncio.gather(communicator.future, return_exceptions=True)

    async def test_slow_client_must_acknowledge_before_more_output(self):
        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"x" * 16384)
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.open_ssh",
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
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()

        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.open_ssh",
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
                "openwisp_webshell.channels.consumers.open_ssh",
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
                "openwisp_webshell.channels.consumers.open_ssh",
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

        process = Mock()
        process.stdout.read = AsyncMock(side_effect=stalled_output)
        process.stdin.write.side_effect = asyncssh.ConnectionLost("synthetic failure")
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.open_ssh",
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

        process = Mock()
        process.stdout.read = AsyncMock(side_effect=stalled_output)
        process.stdin.drain = stalled_input
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            override_settings(
                CHANNEL_LAYERS={
                    "default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}
                }
            ),
            patch.object(consumers, "authorize", AsyncMock(return_value=True)),
            patch(
                "openwisp_webshell.channels.consumers.open_ssh",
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

        process = Mock()
        process.stdout.read = AsyncMock(side_effect=read_output)
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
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
            patch.object(consumers, "open_ssh", return_value=connection),
            patch.object(TerminalConsumer, "setup_timeout", 0.05, create=True),
        ):
            communicator = await self._connect()
            try:
                self.assertEqual(
                    await communicator.receive_nothing(timeout=0.15), False
                )
                self.assertEqual(
                    await communicator.receive_json_from(),
                    {"status": "error", "reason": "setup_timeout"},
                )
                self.assertEqual((await communicator.receive_output())["code"], 4500)
                connection.close.assert_called_once_with()
            finally:
                await communicator.disconnect()

    async def test_stalled_graceful_close_aborts_transport(self):
        async def wait_closed():
            await asyncio.Future()

        connection = Mock()
        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"")
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock(side_effect=wait_closed)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
            patch.object(TerminalConsumer, "close_timeout", 0.05, create=True),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            try:
                self.assertEqual(
                    await communicator.receive_nothing(timeout=0.15), False
                )
                await communicator.receive_json_from()
                await communicator.receive_output()
                connection.abort.assert_called_once_with()
            finally:
                await communicator.disconnect(timeout=0.15)

    async def test_unacknowledged_output_ends_stalled_session(self):
        process = Mock()
        process.stdout.read = AsyncMock(return_value=b"x" * 16384)
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
            patch.object(TerminalConsumer, "io_timeout", 0.05, create=True),
        ):
            communicator = await self._connect()
            try:
                await communicator.receive_json_from()
                for _ in range(4):
                    self.assertEqual(len(await communicator.receive_from()), 16384)
                self.assertEqual(
                    await communicator.receive_nothing(timeout=0.15), False
                )
                self.assertEqual(
                    await communicator.receive_json_from(),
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

        process = Mock()
        process.stdin.drain = AsyncMock(side_effect=drain)
        process.stdout.read = AsyncMock(side_effect=read)
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            await communicator.send_json_to({"type": "input", "data": "id\r"})
            await asyncio.wait_for(writing.wait(), 1)
            await communicator.send_json_to({"type": "disconnect"})
            try:
                self.assertEqual(
                    await communicator.receive_nothing(timeout=0.15), False
                )
                self.assertEqual(
                    await communicator.receive_json_from(), {"status": "closed"}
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
            release.wait(timeout=3)

        async def read(size):
            await asyncio.Future()

        async def drain():
            writing.set()

        connection = Mock()
        process = Mock()
        process.stdout.read = AsyncMock(side_effect=read)
        process.stdin.drain = AsyncMock(side_effect=drain)
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
        ):
            communicator = await self._connect()
            await communicator.receive_json_from()
            lookup = asyncio.create_task(sync_to_async(delayed_lookup)())
            try:
                self.assertEqual(await asyncio.to_thread(started.wait, 1), True)
                await communicator.send_json_to({"type": "input", "data": "id\r"})

                async def written_before_deadline():
                    try:
                        await asyncio.wait_for(writing.wait(), 0.15)
                    except TimeoutError:
                        return False
                    return True

                self.assertEqual(await written_before_deadline(), True)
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
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
            patch.object(TerminalConsumer, "output_window", 4),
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

    @override_settings(ALLOWED_HOSTS=["localhost"])
    async def test_capacity_is_checked_before_session_authentication(self):
        auth_pending = asyncio.Event()

        def middleware(application):
            async def wrapped(scope, receive, send):
                auth_pending.set()
                await asyncio.Future()

            return wrapped

        with (
            patch("openwisp_webshell.channels.routing.AuthMiddlewareStack", middleware),
            patch("openwisp_webshell.channels.routing.SESSION_LIMIT", 1, create=True),
            patch("openwisp_webshell.channels.routing.logger.warning") as warning,
        ):
            application = URLRouter(get_routes())
            headers = [(b"origin", b"http://localhost")]
            socket_path = "/ws/webshell/9d430c8d-0557-4a64-9a47-7fe673e0d69f/"
            existing = WebsocketCommunicator(application, socket_path, headers=headers)
            excess = WebsocketCommunicator(application, socket_path, headers=headers)
            await existing.send_input({"type": "websocket.connect"})
            await asyncio.wait_for(auth_pending.wait(), 1)
            try:
                await excess.send_input({"type": "websocket.connect"})
                self.assertEqual(await excess.receive_nothing(timeout=0.15), False)
                self.assertEqual(
                    (await excess.receive_output())["type"], "websocket.accept"
                )
                self.assertEqual(
                    await excess.receive_json_from(),
                    {"status": "error", "reason": "busy"},
                )
                self.assertEqual((await excess.receive_output())["code"], 4503)
                warning.assert_called_once()
                (message,) = warning.call_args.args
                context = warning.call_args.kwargs["extra"]
                self.assertEqual(message, "Web Shell session rejected")
                self.assertEqual(
                    context["webshell_failure_reason"], "capacity_rejected"
                )
                self.assertNotIn("webshell_user_id", context)
                self.assertNotIn("webshell_device_id", context)
            finally:
                existing.future.cancel()
                excess.future.cancel()
                await asyncio.gather(
                    existing.future, excess.future, return_exceptions=True
                )

    async def test_authorization_failure_closes_without_connecting_to_ssh(self):
        async def stalled_authorization(user, device_id):
            await asyncio.Future()

        async def check_failure(side_effect, expected_reason):
            user = Mock(pk=123)
            with (
                patch.object(consumers, "authorize", side_effect=side_effect),
                patch.object(consumers, "open_ssh") as open_ssh,
                patch.object(TerminalConsumer, "authorization_timeout", 0.05),
                patch.object(consumers.logger, "warning") as warning,
            ):
                communicator = WebsocketCommunicator(TerminalConsumer.as_asgi(), "/")
                communicator.scope.update(
                    user=user, url_route={"kwargs": {"device_id": "test-device"}}
                )
                self.assertEqual(await communicator.connect(), (False, 4500))
                open_ssh.assert_not_called()
                warning.assert_called_once()
                (message,) = warning.call_args.args
                context = warning.call_args.kwargs["extra"]
                self.assertEqual(message, "Web Shell session rejected")
                self.assertEqual(context["webshell_failure_reason"], expected_reason)
                self.assertEqual(context["webshell_user_id"], 123)
                self.assertEqual(context["webshell_device_id"], "test-device")
                self.assertIn("webshell_session_id", context)
                self.assertNotIn("database unavailable", str(warning.call_args))
                self.assertNotIn("sensitive-password", str(warning.call_args))
                await communicator.disconnect()

        with self.subTest("database failure"):
            await check_failure(
                DatabaseError("database unavailable"),
                "authorization_database_error",
            )

        with self.subTest("authorization timeout"):
            await check_failure(stalled_authorization, "authorization_timeout")

    async def test_denied_authorization_logs_safe_reason_without_device_lookup(self):
        user = Mock(pk=321)
        with (
            patch.object(consumers, "authorize", return_value=False),
            patch.object(consumers, "open_ssh") as open_ssh,
            patch.object(consumers.logger, "warning") as warning,
        ):
            communicator = WebsocketCommunicator(TerminalConsumer.as_asgi(), "/")
            communicator.scope.update(
                user=user, url_route={"kwargs": {"device_id": "test-device"}}
            )
            self.assertEqual(await communicator.connect(), (False, 4403))
            open_ssh.assert_not_called()
            warning.assert_called_once()
            (message,) = warning.call_args.args
            context = warning.call_args.kwargs["extra"]
            self.assertEqual(message, "Web Shell session rejected")
            self.assertEqual(context["webshell_failure_reason"], "authorization_denied")
            self.assertEqual(context["webshell_user_id"], 321)
            self.assertEqual(context["webshell_device_id"], "test-device")
            self.assertIn("webshell_session_id", context)
            await communicator.disconnect()

    async def test_ssh_setup_failures_report_safe_status_and_close(self):
        async def check_failure(error, expected_status, expected_code):
            with (
                patch.object(consumers, "authorize", return_value=True),
                patch.object(consumers, "open_ssh", side_effect=error),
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
                    if isinstance(error, RuntimeError) and not isinstance(
                        error, ProbeBusy
                    ):
                        warning.assert_called_once()
                        self.assertNotIn("sensitive-password", str(warning.call_args))
                finally:
                    await communicator.disconnect()

        with self.subTest("probe capacity exhausted"):
            await check_failure(
                ProbeBusy(), {"status": "error", "reason": "busy"}, 4503
            )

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

            process = Mock()
            process.stdout.read = AsyncMock(side_effect=stalled_output)
            connection = Mock()
            connection.create_process = AsyncMock(return_value=process)
            connection.wait_closed = AsyncMock()
            with (
                patch.object(consumers, "authorize", return_value=True),
                patch.object(consumers, "open_ssh", return_value=connection),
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

        process = Mock()
        process.stdin.drain = AsyncMock(side_effect=stalled_drain)
        process.stdout.read = AsyncMock(side_effect=stalled_output)
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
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

        process = Mock()
        process.stdout.read = AsyncMock(side_effect=stalled_output)
        process.change_terminal_size.side_effect = OSError("connection lost")
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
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

        process = Mock()
        process.returncode = None
        process.stdout.read = AsyncMock(side_effect=stalled_output)
        process.stdin.write.side_effect = BrokenPipeError()
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock()
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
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
        connection = Mock()
        connection.create_process = AsyncMock(return_value=process)
        connection.wait_closed = AsyncMock(side_effect=wait_closed)
        with (
            patch.object(consumers, "authorize", return_value=True),
            patch.object(consumers, "open_ssh", return_value=connection),
        ):
            communicator = await self._connect()
            self.assertEqual(
                await communicator.receive_json_from(), {"status": "ready"}
            )
            await asyncio.wait_for(closing.wait(), 1)
            await communicator.disconnect()
            connection.close.assert_called_once_with()
            connection.abort.assert_called_once_with()
