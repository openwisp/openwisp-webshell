"""Manage interactive SSH sessions between browsers and managed devices.

Output flow control pauses SSH reads until the browser acknowledges enough
terminal output. Input flow control uses a bounded queue and a separate SSH
writer so slow devices cannot block WebSocket message handling. Sessions are
closed if either direction stalls, without imposing a timeout on idle shells.
"""

import asyncio
import json
import logging
from contextlib import suppress
from importlib import import_module
from uuid import uuid4

import asyncssh
from channels.auth import get_user
from channels.db import database_sync_to_async
from channels.exceptions import StopConsumer
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from swapper import load_model

from openwisp_controller.connection.exceptions import NoWorkingDeviceConnectionError

from .. import settings as app_settings
from ..permissions import has_webshell_permission
from ..receivers import AUTHORIZATION_GROUP, device_group, user_group

User = get_user_model()
Device = load_model("config", "Device")
DeviceConnection = load_model("connection", "DeviceConnection")
logger = logging.getLogger(__name__)

# Standard WebSocket close code (RFC 6455).
CLOSE_NORMAL = 1000

# Application-specific WebSocket close codes identify session failures.
CLOSE_FAILED = 4500
CLOSE_INVALID_MESSAGE = 4400
CLOSE_ACCESS_DENIED = 4403


class AuthorizationUnavailable(Exception):
    """An established terminal must close if access cannot be verified."""


@database_sync_to_async
def authorize(user, device_id):
    if not user.is_authenticated:
        return False
    try:
        # A long-lived scope retains Django's user fields and permission caches.
        user = User.objects.get(pk=user.pk)
        device = Device.objects.select_related("organization__webshell_settings").get(
            pk=device_id
        )
        return has_webshell_permission(user, device)
    except (User.DoesNotExist, Device.DoesNotExist):
        return False


@database_sync_to_async
def get_connection_parameters(user, device_id):
    """Get SSH parameters from a working connection selected by Controller."""
    if not user.is_authenticated:
        raise PermissionDenied
    # The socket scope can retain an active user after the account is disabled.
    try:
        user = User.objects.get(pk=user.pk)
    except User.DoesNotExist as error:
        raise PermissionDenied from error
    if not user.is_active:
        raise PermissionDenied
    device = Device.objects.select_related("organization__webshell_settings").get(
        pk=device_id
    )
    if not has_webshell_permission(user, device):
        raise PermissionDenied
    connection = DeviceConnection.get_working_connection(device)
    try:
        params = connection.get_params()
        transport = connection.connector_instance.shell.get_transport()
        host, port = transport.sock.getpeername()[:2]
        return str(host), int(port), params
    finally:
        connection.disconnect()


async def connect_to_device(user, device_id):
    host, port, params = await get_connection_parameters(user, device_id)
    options = {
        "host": host,
        "port": port,
        "username": params["username"],
        # Never try the developer's agent or default private-key files.
        # AsyncSSH loads default keypairs for an empty client_keys list,
        # so password sessions must pass None instead.
        "agent_path": None,
        "client_keys": None,
        "config": None,
        "known_hosts": app_settings.KNOWN_HOSTS_FILE,
        "connect_timeout": params.get("timeout", 10),
        "login_timeout": params.get("timeout", 10),
        "keepalive_interval": 30,
        "window": 262144,
    }
    if params.get("key"):
        options["client_keys"] = [
            asyncssh.import_private_key(params["key"], params.get("passphrase"))
        ]
    else:
        options["password"] = params.get("password")
    return await asyncssh.connect(**options)


class TerminalConsumer(AsyncWebsocketConsumer):
    setup_timeout = 30
    authorization_timeout = 8
    authorization_interval = 60
    close_timeout = 2
    io_timeout = 15
    # Limit the amount of output awaiting browser processing. Without this
    # limit, a fast device could cause memory usage to grow on a slow browser.
    max_unacknowledged_output = 65536
    # Keep individual transfers small so large output or pasted input cannot
    # consume the entire session buffer in a single message.
    max_output_chunk_size = 16384
    max_input_chunk_size = 16384
    # Prevent input from accumulating indefinitely when SSH writes are slow.
    # A full queue closes the session instead of dropping keystrokes.
    input_queue_size = 8

    async def __call__(self, scope, receive, send):
        self.session = None
        self.authorization_groups = ()
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A channel layer failure can prevent disconnect() from being called.
            await self.stop()
            await self.unsubscribe_authorization()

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
        elif event == "authorization.changed":
            self.authorization_requested.set()
        else:
            await super().dispatch(message)

    async def connect(self):
        self.connection = None
        self.process = None
        self.closing = False
        self.input_closed = False
        self.input_ready = False
        self.output_bytes_available = self.max_unacknowledged_output
        self.output_space_changed = asyncio.Event()
        self.input = asyncio.Queue(maxsize=self.input_queue_size)
        self.authorization_requested = asyncio.Event()
        self.device_id = self.scope["url_route"]["kwargs"]["device_id"]
        # Authorization must be cancellable when the browser disconnects.
        self.session = asyncio.create_task(self.run_authorized())

    def get_rejection_log_context(self, failure_reason):
        user = self.scope["user"]
        return {
            "webshell_session_id": str(uuid4()),
            "webshell_user_id": getattr(user, "pk", None),
            "webshell_device_id": self.device_id,
            "webshell_failure_reason": failure_reason,
        }

    async def log_rejection(self, failure_reason, *, unavailable=False):
        # Database and timeout failures are server problems, not user denials.
        log = logger.error if unavailable else logger.warning
        log(
            "Web Shell session rejected",
            extra=self.get_rejection_log_context(failure_reason),
        )

    async def authorize_connection(self):
        try:
            async with asyncio.timeout(self.authorization_timeout):
                allowed = await authorize(self.scope["user"], self.device_id)
                if allowed:
                    allowed = await self.login_session_valid()
        except DatabaseError:
            await self.log_rejection("authorization_database_error", unavailable=True)
            await self.close(code=CLOSE_FAILED)
            return False
        except TimeoutError:
            await self.log_rejection("authorization_timeout", unavailable=True)
            await self.close(code=CLOSE_FAILED)
            return False
        except Exception:
            # Cache and other backend failures must also terminate the handshake.
            await self.log_rejection("authorization_unavailable", unavailable=True)
            await self.close(code=CLOSE_FAILED)
            return False
        if not allowed:
            await self.log_rejection("authorization_denied")
            await self.close(code=CLOSE_ACCESS_DENIED)
            return False
        self.log_context = {
            "webshell_session_id": str(uuid4()),
            "webshell_user_id": self.scope["user"].pk,
            "webshell_device_id": self.device_id,
        }
        return True

    async def login_session_valid(self):
        # The session in the WebSocket scope is cached for its lifetime.
        # Reload it to detect logout and password changes made after connection.
        session = self.scope["session"]
        store = import_module(settings.SESSION_ENGINE).SessionStore(session.session_key)
        user = await get_user({"session": store})
        return user.is_authenticated and user.pk == self.scope["user"].pk

    async def run_authorized(self):
        if not await self.authorize_connection():
            return
        self.authorization_groups = (
            user_group(self.scope["user"].pk),
            device_group(self.device_id),
            AUTHORIZATION_GROUP,
        )
        await self.accept()
        logger.info("Web Shell session starting", extra=self.log_context)
        await self.run_terminal()

    async def unsubscribe_authorization(self):
        for group in self.authorization_groups:
            # An unavailable channel layer must not delay SSH cleanup indefinitely.
            with suppress(Exception):
                async with asyncio.timeout(self.close_timeout):
                    await self.channel_layer.group_discard(group, self.channel_name)

    async def check_authorization(self):
        try:
            async with asyncio.timeout(self.authorization_timeout):
                # Subscribe before the first recheck and renew expiring groups later.
                for group in self.authorization_groups:
                    try:
                        await self.channel_layer.group_add(group, self.channel_name)
                    except Exception as error:
                        raise AuthorizationUnavailable from error
                allowed = await authorize(self.scope["user"], self.device_id)
                if allowed:
                    allowed = await self.login_session_valid()
        except (DatabaseError, TimeoutError) as error:
            raise AuthorizationUnavailable from error
        except Exception as error:
            # Session and cache backends can fail without raising DatabaseError.
            raise AuthorizationUnavailable from error
        if not allowed:
            raise PermissionDenied

    async def check_pending_authorization(self):
        # A revocation notice received before relaying starts has not
        # been acted on yet, because the watcher only starts with the
        # relay. Recheck now so access revoked during setup denies the
        # session before ready is sent or any input can execute. Repeat
        # while a notice is pending: clearing before each check means a
        # notice arriving during the check sets the event again and
        # triggers one more recheck, at most one check per notice.
        try:
            # Repeated benign notices must not postpone relay startup indefinitely.
            async with asyncio.timeout(self.authorization_timeout):
                while self.authorization_requested.is_set():
                    self.authorization_requested.clear()
                    await self.check_authorization()
        except TimeoutError as error:
            raise AuthorizationUnavailable from error

    async def watch_authorization(self):
        """Recheck access after channel messages and periodically during a session.

        Periodic checks also catch missed messages and database changes
        that do not emit model signals.
        """
        while True:
            try:
                async with asyncio.timeout(self.authorization_interval):
                    await self.authorization_requested.wait()
            except TimeoutError:
                pass
            self.authorization_requested.clear()
            await self.check_authorization()

    async def relay_authorized(self):
        # Recheck a revocation notice that arrived after ready was sent
        # before creating the relay writer. Input received since the
        # gate opened is only queued at this point, so a denial here
        # still prevents it from executing.
        await self.check_pending_authorization()
        relay = asyncio.create_task(self.relay())
        watcher = asyncio.create_task(self.watch_authorization())
        try:
            done, _ = await asyncio.wait(
                (relay, watcher), return_when=asyncio.FIRST_COMPLETED
            )
            if watcher in done:
                watcher.result()
            if relay in done:
                relay.result()
        finally:
            self.closing = True
            relay.cancel()
            watcher.cancel()
            await asyncio.gather(relay, watcher, return_exceptions=True)

    async def run_terminal(self):
        status = {"status": "closed"}
        code = CLOSE_NORMAL
        try:
            # Subscribe before rechecking so revocation between the initial
            # permission check and group registration cannot be missed.
            await self.check_authorization()
            async with asyncio.timeout(self.setup_timeout):
                self.connection = await connect_to_device(
                    self.scope["user"], self.device_id
                )
                self.process = await self.connection.create_process(
                    term_type="xterm-256color",
                    term_size=(80, 24),
                    encoding=None,
                    stderr=asyncio.subprocess.STDOUT,
                )
            # Access may have been revoked while the PTY was opening. Recheck
            # before sending ready so a revoked user gets no terminal relay.
            # Also act on a revocation notice that arrived during the check.
            await self.check_authorization()
            await self.check_pending_authorization()
            # Open the input gate before sending ready so input the
            # browser enables after ready is queued, not dropped. This
            # is safe because queueing is not execution: the relay
            # writer does not exist until relay_authorized rechecks
            # pending authorization and starts relaying.
            self.input_ready = True
            async with asyncio.timeout(self.io_timeout):
                await self.send(text_data=json.dumps({"status": "ready"}))
            await self.relay_authorized()
        except PermissionDenied:
            reason = (
                "authorization_revoked"
                if self.process is not None
                else "authorization_denied"
            )
            status = {"status": "error", "reason": reason}
            code = CLOSE_ACCESS_DENIED
            message = (
                "Web Shell access revoked"
                if self.process is not None
                else "Web Shell access denied during SSH setup"
            )
            logger.warning(message, extra=self.log_context)
        except AuthorizationUnavailable:
            status = {"status": "error", "reason": "authorization_unavailable"}
            code = CLOSE_FAILED
            logger.error("Web Shell authorization unavailable", extra=self.log_context)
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
            # Log only the exception type to avoid exposing SSH connection details.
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
            # Reject binary and oversized frames before parsing client-controlled JSON.
            if text_data is None or len(text_data.encode()) > 32768:
                raise ValueError
            message = json.loads(text_data)
            if not isinstance(message, dict):
                raise ValueError
            kind = message.get("type")
            # Browser acknowledgements allow the server to send more terminal output.
            if kind == "ack" and set(message) == {"type", "bytes"}:
                self._handle_ack_msg(message)
            elif kind == "resize" and set(message) == {"type", "cols", "rows"}:
                self._handle_resize_msg(message)
            elif kind == "input" and set(message) == {"type", "data"}:
                self._handle_input_msg(message)
            elif message == {"type": "disconnect"}:
                await self._handle_disconnect_msg()
            else:
                raise ValueError
        except asyncio.QueueFull:
            # Close rather than silently dropping input or growing the queue.
            await self.stop()
            await self.finish({"status": "error", "reason": "input_full"}, CLOSE_FAILED)
        except (ValueError, TypeError, KeyError):
            await self.stop()
            await self.close(code=CLOSE_INVALID_MESSAGE)
        except (
            OSError,
            asyncio.TimeoutError,
            asyncio.InvalidStateError,
            asyncssh.Error,
        ):
            await self.stop()
            await self.close(code=CLOSE_FAILED)

    def _handle_ack_msg(self, message):
        acknowledged_bytes = message["bytes"]
        # Only acknowledge bytes already sent but not yet acknowledged.
        # Otherwise the browser could bypass the output buffer limit.
        unacknowledged_bytes = (
            self.max_unacknowledged_output - self.output_bytes_available
        )
        if (
            type(acknowledged_bytes) is not int
            or not 0 < acknowledged_bytes <= unacknowledged_bytes
        ):
            raise ValueError
        self.output_bytes_available += acknowledged_bytes
        self.output_space_changed.set()

    def _handle_resize_msg(self, message):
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

    def _handle_input_msg(self, message):
        if not isinstance(message["data"], str) or not self.process:
            raise ValueError
        data = message["data"].encode()
        if not 0 < len(data) <= self.max_input_chunk_size:
            raise ValueError
        if not self.input_ready:
            # The gate opens just before ready is sent. Input arriving
            # earlier is dropped, never queued for execution after setup.
            # Input queued after the gate opens cannot execute until the
            # relay writer starts, which happens only after the pending
            # authorization recheck in relay_authorized passes. Input
            # with no process at all is still rejected above.
            return
        if not self.input_closed:
            self.input.put_nowait(data)

    async def _handle_disconnect_msg(self):
        status = {"status": "closed" if self.process else "cancelled"}
        await self.stop()
        await self.finish(status, CLOSE_NORMAL)

    async def close_ssh(self):
        connection, self.connection = self.connection, None
        if connection is None:
            return
        try:
            connection.close()
            async with asyncio.timeout(self.close_timeout):
                await connection.wait_closed()
        except (OSError, TimeoutError):
            # Do not leave the SSH transport open if graceful shutdown fails.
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
        """Relay input and output independently until the shell exits or I/O fails.

        A normal writer exit must not interrupt the remaining shell output.
        A reader exit ends the session because there is no more output to relay.
        """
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

    async def wait_for_output_space(self):
        self.output_space_changed.clear()
        async with asyncio.timeout(self.io_timeout):
            await self.output_space_changed.wait()

    async def read_output(self):
        while True:
            while not self.output_bytes_available:
                await self.wait_for_output_space()
            data = await self.process.stdout.read(
                min(self.max_output_chunk_size, self.output_bytes_available)
            )
            if not data:
                break
            self.output_bytes_available -= len(data)
            async with asyncio.timeout(self.io_timeout):
                await self.send(bytes_data=data)
        # SSH EOF does not mean the browser has processed the final output.
        # Wait for its acknowledgements before closing the WebSocket.
        async with asyncio.timeout(self.io_timeout):
            while self.output_bytes_available < self.max_unacknowledged_output:
                await self.wait_for_output_space()

    async def write_input(self):
        try:
            while True:
                self.process.stdin.write(await self.input.get())
                async with asyncio.timeout(self.io_timeout):
                    await self.process.stdin.drain()
        except BrokenPipeError:
            if self.process.returncode is None:
                raise
            # Ignore late input after a confirmed shell exit so the reader
            # can finish delivering the remaining output.
            self.input_closed = True

    async def finish(self, status, code):
        # SSH cleanup is complete; notifying the browser is best effort.
        with suppress(TimeoutError, OSError):
            async with asyncio.timeout(self.io_timeout):
                await self.send(text_data=json.dumps(status))
                await self.close(code=code)
