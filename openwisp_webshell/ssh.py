"""Connect Web Shell to devices using Controller's SSH connections and credentials."""

import asyncssh
from channels.db import database_sync_to_async
from django.conf import settings
from swapper import load_model

Device = load_model("config", "Device")
DeviceConnection = load_model("connection", "DeviceConnection")


@database_sync_to_async
def get_connection_parameters(device_id):
    """Get SSH parameters from a working connection selected by Controller."""
    device = Device.objects.get(pk=device_id)
    connection = DeviceConnection.get_working_connection(device)
    try:
        params = connection.get_params()
        transport = connection.connector_instance.shell.get_transport()
        host, port = transport.sock.getpeername()[:2]
        return str(host), int(port), params
    finally:
        connection.disconnect()


async def connect_to_device(device_id):
    host, port, params = await get_connection_parameters(device_id)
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
