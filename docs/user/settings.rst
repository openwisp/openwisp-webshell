Settings
========

.. include:: /partials/settings-note.rst

.. _webshell_configured:

``OPENWISP_WEBSHELL_CONFIGURED``
--------------------------------

============ ========
**type**:    ``bool``
**default**: ``True``
============ ========

Controls whether Web Shell is available in this deployment. Set it to
``False`` to disable Web Shell for the entire project. The terminal HTTP
and WebSocket routes are not registered when this setting is ``False``.

.. _webshell_enabled:

``OPENWISP_WEBSHELL_ENABLED``
-----------------------------

============ =========
**type**:    ``bool``
**default**: ``False``
============ =========

Web Shell can be enabled or disabled separately for each organization.
This setting controls whether it is enabled for organizations that use the
project default. By default, Web Shell is disabled, so an organization
administrator must enable it before users can open a session.

Set this to ``True`` to enable Web Shell by default for all organizations,
while allowing individual organizations to be disabled. This requires
:ref:`OPENWISP_WEBSHELL_CONFIGURED <webshell_configured>` to be ``True``.

An organization setting saved equal to the project default follows later
changes to that default. For example, if the default is ``False``, saving
``False`` for an organization does not keep it disabled when the default
later changes to ``True``. A different value saved as an override remains
in effect even if the default later matches it. Review organization
settings when changing the project default.

.. _webshell_known_hosts_file:

``OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE``
--------------------------------------

============ ===================
**type**:    ``str`` or ``None``
**default**: ``None``
============ ===================

Path to an OpenSSH-format known-hosts file used to verify the SSH host
keys of managed devices.

When this setting is ``None``, which is the default, Web Shell passes
``None`` to AsyncSSH for the interactive SSH connection. AsyncSSH then
does not check the device host key.

When a file is configured, the interactive SSH connection is refused if
the device host key is missing from the file or does not match. The file
must be readable by the OpenWISP server. It must contain the host keys
corresponding to the IP addresses and SSH ports used to connect to
devices. Always verify host keys through a trusted channel before adding
them to the file.

Controller first probes the SSH connection to select a working
destination. This setting does not apply to that earlier probe.

Example:

.. code-block:: python

    OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE = "/etc/openwisp/webshell_known_hosts"
