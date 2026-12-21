WebSocket API Reference
=======================

.. contents:: **Table of contents**:
    :depth: 2
    :local:

Overview
--------

The Web Shell WebSocket API provides interactive SSH access to devices
managed by OpenWISP.

The OpenWISP server establishes an SSH connection to the device. The
client communicates with the server over a WebSocket connection to send
terminal input, receive terminal output, resize the terminal and receive
connection status updates and errors.

OpenWISP selects the SSH destination and credentials from the connections
configured for the device. The client cannot supply or override them. SSH
credentials are never exposed to the client.

Authentication and Authorization
--------------------------------

The WebSocket API uses the existing OpenWISP login session. Authentication
relies on the Django session cookie sent during the WebSocket handshake.

API tokens, query-string tokens and SSH credentials are not accepted as
authentication.

The hostname of the WebSocket request's `Origin header
<https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Origin>`_
must be allowed by Django's `ALLOWED_HOSTS
<https://docs.djangoproject.com/en/stable/ref/settings/#allowed-hosts>`_
setting. This validation checks the hostname, not the scheme or port. A
missing origin is rejected unless ``ALLOWED_HOSTS`` contains ``*``.

Connection Endpoints
--------------------

1. Web Shell
~~~~~~~~~~~~

Connection URL:

::

    wss://<host>/ws/webshell/<device_id>/

``<device_id>`` is the UUID of the device.

Scope
+++++

Each WebSocket connection opens an independent SSH session for a single
device. Multiple sessions can run simultaneously for the same device or
different devices.

Authorization
+++++++++++++

Web Shell access is restricted based on the user's permissions and the
organizations they manage. The access requirements are described in
:ref:`webshell_managing_access`.

OpenWISP enforces these restrictions throughout the session. The session
ends if the user loses access to the device or if OpenWISP cannot verify
their access permissions.

Web Shell rechecks the login session at least every 60 seconds. Logging
out or changing the account password closes the terminal at the next
check. If the login session cannot be verified, the terminal also closes.
Changing the device's SSH credentials does not automatically terminate an
established session.

Logout revocation requires a server-side session backend. Django's signed
cookie backend cannot invalidate a previously issued cookie on logout, so
an established terminal can remain open until the cookie expires.

Session Lifecycle
+++++++++++++++++

1. The server verifies the user's access permissions before accepting the
   WebSocket connection. It then establishes the SSH connection.
2. Once the SSH terminal is ready, the server sends a ``ready`` status
   message.
3. The client sends terminal input and resize messages. The server streams
   terminal output to the client.
4. The session ends when the SSH shell exits, the client requests
   disconnection or the WebSocket connection closes.

Reconnecting opens a new SSH session. Previous sessions cannot be resumed.
Closing a session may interrupt running commands.

Idle sessions do not expire automatically. However, the server terminates
sessions when terminal input or output cannot be processed within the
specified time limits.

Client Messages
+++++++++++++++

The client sends JSON-encoded text messages. Each message contains a
``type`` field that identifies the operation.

Messages must not exceed **32,768 UTF-8 bytes**, including JSON syntax.

Malformed JSON, unknown message types, unexpected fields and binary
messages are rejected with close code ``4400``.

Terminal Input
^^^^^^^^^^^^^^

Carries terminal input from the client to the SSH session.

.. code-block:: json

    {
        "type": "input",
        "data": "uname -a\r"
    }

The ``data`` field contains a non-empty string of up to 16,384 UTF-8 bytes
before JSON escaping.

The string may contain terminal control characters, such as ``\r`` for
Enter and ``\u0003`` for Ctrl+C. The server encodes the input as UTF-8 and
forwards it to the SSH terminal without modifying it.

Terminal input is accepted after the server sends the ``ready`` status
message. Input received before the terminal is ready may be discarded or
rejected.

The server queues up to eight input messages. If the queue is full, the
session is terminated with the ``input_full`` error.

The server does not acknowledge input messages. Delivery of an input
message does not confirm that the command has been executed.

Terminal Resize
^^^^^^^^^^^^^^^

Updates the number of rows and columns of the SSH terminal.

.. code-block:: json

    {
        "type": "resize",
        "cols": 120,
        "rows": 40
    }

Both fields must contain integers:

- ``cols``: number of columns, between 1 and 500.
- ``rows``: number of rows, between 1 and 200.

Values outside these ranges are rejected.

The SSH terminal initially uses the ``xterm-256color`` terminal type with
80 columns and 24 rows.

Resize messages received before the SSH terminal has been created have no
effect.

Output Acknowledgment
^^^^^^^^^^^^^^^^^^^^^

Confirms that the client has processed terminal output. The server uses
these acknowledgments to determine when it can send more output.

.. code-block:: json

    {
        "type": "ack",
        "bytes": 16384
    }

The ``bytes`` field must be a positive integer. It represents the number
of newly processed output bytes.

An acknowledgment may cover one or more binary messages. The same bytes
cannot be acknowledged more than once.

The byte count must not exceed the amount of unacknowledged output.

The :ref:`webshell_websocket_terminal_output` section explains how the
server uses acknowledgments to manage terminal output.

Disconnect
^^^^^^^^^^

Requests the end of the SSH session.

.. code-block:: json

    {
        "type": "disconnect"
    }

The server closes the SSH connection and sends a ``closed`` status
message. If the SSH terminal has not yet been created, the server sends a
``cancelled`` status message instead.

The WebSocket connection is then closed with code ``1000``.

Server Messages
+++++++++++++++

The server sends two types of WebSocket messages:

- Binary messages containing terminal output.
- JSON-encoded text messages containing connection status and errors.

.. _webshell_websocket_terminal_output:

Terminal Output
^^^^^^^^^^^^^^^

The server streams raw SSH terminal output as binary messages. Standard
error (stderr) is merged into standard output (stdout).

Each binary message contains up to 16,384 bytes. The output may contain
terminal escape sequences used for formatting, cursor movement and other
terminal operations. UTF-8 characters may span multiple binary messages.

A device may produce output faster than the client can process it. The
server limits the amount of unacknowledged output to prevent excessive
memory usage.

Up to 65,536 bytes of terminal output can remain unacknowledged. When this
limit is reached, the server pauses reading output from the SSH connection
until the client acknowledges previously sent output.

The client acknowledges output after processing it. Acknowledgments count
the original binary bytes, not the number of decoded characters.

When the SSH shell exits normally, the server waits for the client to
acknowledge the remaining output before reporting that the session has
ended.

The session is terminated with the ``stalled`` error if any of the
following operations remain blocked for 15 seconds:

- Writing input to the SSH connection.
- Sending a WebSocket message.
- Waiting for acknowledgments when the output limit is reached.
- Waiting for the remaining output acknowledgments after the SSH shell
  exits.

Status Messages
^^^^^^^^^^^^^^^

Status messages indicate changes in the SSH session.

.. list-table::
    :header-rows: 1
    :widths: 40 60

    - - Payload
      - Meaning
    - - ``{"status": "ready"}``
      - The SSH terminal is ready to accept input.
    - - ``{"status": "closed"}``
      - The SSH session has ended normally.
    - - ``{"status": "cancelled"}``
      - The connection was cancelled before the SSH terminal was created.

Error Messages
^^^^^^^^^^^^^^

When an error occurs, the server usually sends a message containing the
error reason before closing the WebSocket connection.

.. code-block:: json

    {
        "status": "error",
        "reason": "authorization_revoked"
    }

.. list-table:: Error reasons
    :header-rows: 1
    :widths: 30 70

    - - Reason
      - Meaning
    - - ``authorization_denied``
      - Access was denied before the SSH terminal was created.
    - - ``authorization_revoked``
      - Access was denied after the SSH terminal was created.
    - - ``authorization_unavailable``
      - The authorization check failed or exceeded its time limit.
    - - ``no_connection``
      - Controller could not find a working SSH connection for the device.
    - - ``host_key``
      - SSH host key verification failed.
    - - ``authentication``
      - SSH authentication failed.
    - - ``setup_timeout``
      - Establishing the SSH connection and creating the terminal exceeded
        the 30-second time limit.
    - - ``stalled``
      - Terminal input, output or acknowledgments could not be processed
        within the specified time limit.
    - - ``device_lost``
      - The SSH connection to the device was interrupted.
    - - ``input_full``
      - The terminal input queue is full.

Some failures return a human-readable error message instead of an error
reason.

.. code-block:: json

    {
        "status": "error",
        "message": "SSH connection failed."
    }

Invalid messages and connection failures may cause the WebSocket
connection to close without an error message.

Close Codes
+++++++++++

.. list-table::
    :header-rows: 1
    :widths: 15 85

    - - Code
      - Meaning
    - - ``1000``
      - Normal shell exit, disconnection or cancellation.
    - - ``4400``
      - Invalid client message or field value.
    - - ``4403``
      - Authentication or authorization denied, or access revoked.
    - - ``4500``
      - Authorization check, SSH connection, input queue or terminal
        communication failure.

If the server rejects the connection before accepting the WebSocket, it
normally returns HTTP 403 instead of a WebSocket close code.

In this case, the browser may report a connection failure with code
``1006``.
