OpenWISP Web Shell
==================

OpenWISP Web Shell adds an interactive SSH terminal to the OpenWISP admin.
It uses Django Channels, AsyncSSH, and xterm.js, and reuses Controller's
device permissions, organization access, and stored SSH connections.

The package is in early development and is not ready for production
devices. Controller's preliminary SSH probe currently accepts unknown host
keys. The optional host-key check on the later SSH connection does not
protect credentials sent during that probe. See the `developer
installation guide <docs/developer/installation.rst>`_ before using the
module.

User instructions are in the `Web Shell user guide
<docs/user/intro.rst>`_. Contributor setup, local services, and test
commands are in the `developer guide <docs/developer/installation.rst>`_.

The source code is available at `github.com/openwisp/openwisp-webshell
<https://github.com/openwisp/openwisp-webshell>`_.
