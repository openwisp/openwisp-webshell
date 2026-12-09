"""Bridge one authorized WebSocket to one SSH PTY, with bounded output credit."""

import asyncio
import json
import logging
from contextlib import suppress
from uuid import uuid4

import asyncssh
from channels.db import database_sync_to_async
from channels.exceptions import StopConsumer
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db import DatabaseError

from openwisp_controller.connection.exceptions import NoWorkingDeviceConnectionError

from ..ssh import Device, ProbeBusy, open_ssh
from ..views import can_open_webshell

logger = logging.getLogger(__name__)

# Daphne's Autobahn sender accepts 1000 and application close codes only.
CLOSE_FAILED = 4500
CLOSE_BUSY = 4503


@database_sync_to_async
def authorize(user, device_id):
    try:
        return can_open_webshell(user, Device.objects.get(pk=device_id))
    except Device.DoesNotExist:
        return False


class TerminalConsumer(AsyncWebsocketConsumer):
    setup_timeout = 30
    authorization_timeout = 8
    close_timeout = 2
    io_timeout = 15
    output_window = 65536
    input_queue_size = 8

    async def __call__(self, scope, receive, send):
        self.session = None
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A failed channel-layer receive can exit without a disconnect event.
            await self.stop()

    async def dispatch(self, message):
        # Authorization handles its own DB cleanup. Do not send live relay events
        # through Channels' thread-sensitive DB cleanup lane.
        event = message["type"]
        if event == "websocket.connect":
            await self.websocket_connect(message)
        elif event == "websocket.receive":
            await self.websocket_receive(message)
        elif event == "websocket.disconnect":
            await self.disconnect(message["code"])
            raise StopConsumer()
        else:
            await super().dispatch(message)

    async def connect(self):
        self.connection = None
        self.process = None
        self.closing = False
        self.input_closed = False
        self.credit = self.output_window
        self.credit_changed = asyncio.Event()
        self.input = asyncio.Queue(maxsize=self.input_queue_size)
        self.device_id = self.scope["url_route"]["kwargs"]["device_id"]
        self.session = asyncio.create_task(self.run_authorized())

    def get_rejection_log_context(self, failure_reason):
        user = self.scope["user"]
        context = {
            "webshell_session_id": str(uuid4()),
            "webshell_user_id": getattr(user, "pk", None),
            "webshell_device_id": self.device_id,
            "webshell_failure_reason": failure_reason,
        }
        return context

    async def log_rejection(self, failure_reason):
        logger.warning(
            "Web Shell session rejected",
            extra=self.get_rejection_log_context(failure_reason),
        )

    async def run_authorized(self):
        try:
            async with asyncio.timeout(self.authorization_timeout):
                allowed = await authorize(self.scope["user"], self.device_id)
        except DatabaseError:
            await self.log_rejection("authorization_database_error")
            await self.close(code=CLOSE_FAILED)
            return
        except TimeoutError:
            await self.log_rejection("authorization_timeout")
            await self.close(code=CLOSE_FAILED)
            return
        if not allowed:
            await self.log_rejection("authorization_denied")
            await self.close(code=4403)
            return
        self.log_context = {
            "webshell_session_id": str(uuid4()),
            "webshell_user_id": self.scope["user"].pk,
            "webshell_device_id": self.device_id,
        }
        await self.accept()
        logger.info("Web Shell session starting", extra=self.log_context)
        await self.run_terminal()

    async def run_terminal(self):
        status = {"status": "closed"}
        code = 1000
        try:
            async with asyncio.timeout(self.setup_timeout):
                self.connection = await open_ssh(self.device_id)
                self.process = await self.connection.create_process(
                    term_type="xterm-256color",
                    term_size=(80, 24),
                    encoding=None,
                    stderr=asyncio.subprocess.STDOUT,
                )
            async with asyncio.timeout(self.io_timeout):
                await self.send(text_data=json.dumps({"status": "ready"}))
            await self.relay()
        except ProbeBusy:
            status = {"status": "error", "reason": "busy"}
            code = CLOSE_BUSY
        except NoWorkingDeviceConnectionError:
            status = {"status": "error", "reason": "no_connection"}
            code = CLOSE_FAILED
        except asyncssh.HostKeyNotVerifiable:
            status = {"status": "error", "reason": "host_key"}
            code = CLOSE_FAILED
        except asyncssh.PermissionDenied:
            status = {"status": "error", "reason": "authentication"}
            code = CLOSE_FAILED
        except TimeoutError:
            reason = "setup_timeout" if self.process is None else "stalled"
            status = {"status": "error", "reason": reason}
            code = CLOSE_FAILED
        except (OSError, asyncssh.DisconnectError) as error:
            if self.process is None and not isinstance(error, asyncssh.DisconnectError):
                status = {"status": "error", "message": "SSH connection failed."}
            else:
                status = {"status": "error", "reason": "device_lost"}
            code = CLOSE_FAILED
        except asyncio.CancelledError:
            status = {"status": "disconnected"}
            raise
        except Exception as error:
            # Library exceptions may include destinations or credential details.
            logger.warning(
                "Unexpected Web Shell failure (%s)",
                type(error).__name__,
                extra=self.log_context,
            )
            status = {"status": "error", "message": "SSH connection failed."}
            code = CLOSE_FAILED
        finally:
            self.closing = True
            self.process = None
            await self.close_ssh()
            logger.info(
                "Web Shell session ended: %s",
                status.get("reason", status["status"]),
                extra=self.log_context,
            )
        await self.finish(status, code)

    async def receive(self, text_data=None, bytes_data=None):
        if self.closing:
            return
        try:
            if text_data is None or len(text_data.encode()) > 32768:
                raise ValueError
            message = json.loads(text_data)
            if not isinstance(message, dict):
                raise ValueError
            kind = message.get("type")
            if kind == "ack" and set(message) == {"type", "bytes"}:
                count = message["bytes"]
                if type(count) is not int or not 0 < count <= (
                    self.output_window - self.credit
                ):
                    raise ValueError
                self.credit += count
                self.credit_changed.set()
            elif kind == "resize" and set(message) == {"type", "cols", "rows"}:
                cols, rows = message["cols"], message["rows"]
                if (
                    type(cols) is not int
                    or type(rows) is not int
                    or not 1 <= cols <= 500
                    or not 1 <= rows <= 200
                ):
                    raise ValueError
                if self.process and not self.input_closed:
                    self.process.change_terminal_size(cols, rows)
            elif kind == "input" and set(message) == {"type", "data"}:
                if not isinstance(message["data"], str) or not self.process:
                    raise ValueError
                data = message["data"].encode()
                if not 0 < len(data) <= 16384:
                    raise ValueError
                if not self.input_closed:
                    self.input.put_nowait(data)
            elif message == {"type": "disconnect"}:
                status = {"status": "closed" if self.process else "cancelled"}
                await self.stop()
                await self.finish(status, 1000)
            else:
                raise ValueError
        except asyncio.QueueFull:
            await self.stop()
            await self.finish({"status": "error", "reason": "input_full"}, CLOSE_FAILED)
        except (ValueError, TypeError, KeyError):
            await self.stop()
            await self.close(code=4400)
        except (
            OSError,
            asyncio.TimeoutError,
            asyncio.InvalidStateError,
            asyncssh.Error,
        ):
            await self.stop()
            await self.close(code=CLOSE_FAILED)

    async def close_ssh(self):
        connection, self.connection = self.connection, None
        if connection is None:
            return
        try:
            connection.close()
            async with asyncio.timeout(self.close_timeout):
                await connection.wait_closed()
        except (OSError, TimeoutError):
            connection.abort()
        except asyncio.CancelledError:
            connection.abort()
            raise

    async def stop(self):
        if self.session:
            self.session.cancel()
            with suppress(asyncio.CancelledError):
                await self.session
            self.session = None

    async def disconnect(self, code):
        await self.stop()

    async def relay(self):
        reader = asyncio.create_task(self.read_output())
        writer = asyncio.create_task(self.write_input())
        try:
            done, _ = await asyncio.wait(
                (reader, writer), return_when=asyncio.FIRST_COMPLETED
            )
            if writer in done:
                writer.result()
            await reader
        finally:
            reader.cancel()
            writer.cancel()
            await asyncio.gather(reader, writer, return_exceptions=True)

    async def wait_for_credit(self):
        self.credit_changed.clear()
        async with asyncio.timeout(self.io_timeout):
            await self.credit_changed.wait()

    async def read_output(self):
        while True:
            while not self.credit:
                await self.wait_for_credit()
            data = await self.process.stdout.read(min(16384, self.credit))
            if not data:
                break
            self.credit -= len(data)
            async with asyncio.timeout(self.io_timeout):
                await self.send(bytes_data=data)
        # EOF says the device has finished, not that xterm has parsed the final data.
        async with asyncio.timeout(self.io_timeout):
            while self.credit < self.output_window:
                await self.wait_for_credit()

    async def write_input(self):
        try:
            while True:
                self.process.stdin.write(await self.input.get())
                async with asyncio.timeout(self.io_timeout):
                    await self.process.stdin.drain()
        except BrokenPipeError:
            if self.process.returncode is None:
                raise
            # A late keystroke after a reported shell exit must not cut off output.
            self.input_closed = True

    async def finish(self, status, code):
        # The peer may already have disconnected. SSH cleanup has run by this point.
        with suppress(TimeoutError, OSError):
            async with asyncio.timeout(self.io_timeout):
                await self.send(text_data=json.dumps(status))
                await self.close(code=code)
