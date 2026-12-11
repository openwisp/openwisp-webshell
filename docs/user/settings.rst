Settings
========

.. include:: /partials/settings-note.rst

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

Example:

.. code-block:: python

    OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE = "/etc/openwisp/webshell_known_hosts"
