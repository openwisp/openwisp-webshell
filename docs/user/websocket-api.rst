WebSocket API Reference
=======================

.. contents:: **Table of contents**:
    :depth: 2
    :local:

Overview
--------

The Web Shell WebSocket API provides interactive SSH access to devices
managed by OpenWISP. It handles terminal input, terminal output, terminal
resizing and connection status updates.

OpenWISP selects the SSH destination and credentials. The client cannot
supply or override them.

Authentication and Authorization
--------------------------------

The WebSocket API requires an authenticated user. Authentication relies on
the standard Django session cookie sent during the WebSocket handshake.

API tokens, query-string tokens and SSH credentials are not accepted as
authentication.

The hostname of the WebSocket request's
`Origin header <https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Origin>`_
must be allowed by Django's
`ALLOWED_HOSTS <https://docs.djangoproject.com/en/stable/ref/settings/#allowed-hosts>`_
setting. This validation checks the hostname, not the scheme or port.
A missing origin is rejected unless ``ALLOWED_HOSTS`` contains ``*``.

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

An interactive SSH session for a single device.

Each WebSocket connection opens an independent SSH session. Multiple
sessions can run simultaneously.

Authorization
+++++++++++++

Access to the WebSocket endpoint follows the permissions described in
:ref:`webshell_managing_access`, except that staff status is not required.

Authorization is enforced throughout the session. The session is
terminated if the user loses access or if authorization cannot be
verified.

Logging out of OpenWISP or changing the device's SSH credentials
does not automatically terminate an established session.

Session Lifecycle
+++++++++++++++++

1. The server accepts the WebSocket connection and starts establishing the
   SSH connection.
2. Once the SSH terminal is ready, the server sends a ``ready`` status
   message.
3. The client sends terminal input and resize messages. The server streams
   terminal output to the client.
4. The session ends when the SSH shell exits, the client requests
   disconnection or the WebSocket connection closes.

Reconnecting opens a new SSH session. Previous sessions cannot be resumed.
Closing a session may interrupt running commands.

There is no idle-session timeout. However, the server terminates sessions
that cannot process terminal input or output within the specified time
limits.

Client Messages
+++++++++++++++

The client sends JSON-encoded text messages. Each message contains a
``type`` field that identifies the operation.

Messages must not exceed **32,768 UTF-8 bytes**, including JSON syntax.

Malformed JSON, unknown message types, unexpected fields and binary
messages are rejected with close code ``4400``.

Terminal Input
^^^^^^^^^^^^^^

Sends keyboard input to the SSH terminal.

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

Updates the dimensions of the SSH terminal.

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

Notifies the server that terminal output has been processed by the client.
Acknowledgments allow the server to control the rate at which it streams
terminal output.

.. code-block:: json

    {
        "type": "ack",
        "bytes": 16384
    }

The ``bytes`` field must be a positive integer. It represents the number
of newly processed output bytes.

An acknowledgment may cover one or more binary messages. The same bytes
cannot be acknowledged more than once.

The acknowledged byte count must not exceed the amount of output sent by
the server that has not yet been acknowledged.

The :ref:`webshell_websocket_terminal_output` section explains how the
server uses acknowledgments to manage terminal output.

Disconnect
^^^^^^^^^^

Requests termination of the SSH session.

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

The server limits the amount of unacknowledged output to prevent excessive
memory usage when the client cannot process output as quickly as the
device produces it.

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
