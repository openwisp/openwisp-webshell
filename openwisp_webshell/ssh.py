"""Adapt Controller's existing SSH selection to AsyncSSH without copying policy."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

import asyncssh
from django.conf import settings
from django.db import close_old_connections, connections
from swapper import load_model

Device = load_model("config", "Device")
DeviceConnection = load_model("connection", "DeviceConnection")
PROBE_WORKERS = 2
probe_slots = BoundedSemaphore(PROBE_WORKERS)
probe_executor = ThreadPoolExecutor(
    max_workers=PROBE_WORKERS, thread_name_prefix="webshell"
)


class ProbeBusy(RuntimeError):
    pass


def _resolve_parameters(device_id):
    close_old_connections()
    try:
        return _probe(device_id)
    finally:
        connections.close_all()


def _probe(device_id):
    device = Device.objects.get(pk=device_id)
    connection = DeviceConnection.get_working_connection(device)
    try:
        params = connection.get_params()
        # Controller's public helper doesn't return the address it reached.
        # Reuse Controller's connection adapter to preserve its address and
        # credential policy.
        transport = connection.connector_instance.shell.get_transport()
        host, port = transport.sock.getpeername()[:2]
        return str(host), int(port), params
    finally:
        # This also runs when the awaiting WebSocket disconnects: cancellation
        # cannot stop a synchronous Paramiko probe already running in a thread.
        connection.disconnect()


async def resolve_parameters(device_id):
    if not probe_slots.acquire(blocking=False):
        raise ProbeBusy("SSH probe capacity exhausted")
    try:
        probe = probe_executor.submit(_resolve_parameters, device_id)
    except RuntimeError:
        probe_slots.release()
        raise
    # Cancelling the browser's await cannot stop a running Paramiko call.
    probe.add_done_callback(lambda completed: probe_slots.release())
    return await asyncio.wrap_future(probe)


async def open_ssh(device_id):
    host, port, params = await resolve_parameters(device_id)
    options = {
        "host": host,
        "port": port,
        "username": params["username"],
        # Never try the developer's agent or default private-key files.
        "agent_path": None,
        "client_keys": [],
        "config": None,
        "known_hosts": getattr(settings, "OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE", None),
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
