Quick Start Guide
=================

This guide explains how to access the shell of a managed device from the
OpenWISP admin, manage user access to Web Shell and troubleshoot common
connection issues.

.. contents:: **Table of contents**:
    :depth: 2
    :local:

Requirements
------------

- The device and its organization must be active.
- Web Shell must be enabled for the organization.
- The device must have an :doc:`enabled SSH connection with valid
  credentials </controller/user/push-operations>`.
- The device must be reachable from the OpenWISP server.
- The user must have an active account with the permissions and
  organization access described in :ref:`webshell_managing_access`.

.. _webshell_managing_access:

Managing Web Shell Permission
-----------------------------

OpenWISP allows administrators to control who can access the shell of
managed devices. To use Web Shell, a user needs the **Can open web shell**
permission. This permission is included in the default :doc:`Administrator
and Operator groups </users/user/basic-concepts>`. Users in these groups
can access Web Shell for devices in the organizations they manage.
Superusers can access devices across all organizations.

.. important::

    Web Shell requires **Custom Command** to be enabled for an
    organization. Disabling **Custom Command** prevents all users,
    including superusers, from accessing Web Shell for its devices.

    When **Custom Command** is enabled, Web Shell permits arbitrary
    commands. This applies even if the organization disables other command
    types.

    Web Shell is opt-in and disabled for organizations by default. An
    organization administrator can enable it in the **Web Shell settings**
    section of an organization's admin page. Disabling it terminates
    active sessions for that organization. See :ref:`webshell_enabled` and
    :ref:`webshell_configured` for deployment-wide settings.

    Organization-level command restrictions are configured using the
    :ref:`OPENWISP_CONTROLLER_ORGANIZATION_ENABLED_COMMANDS
    <openwisp_controller_organization_enabled_commands>` setting.

Granting Access
~~~~~~~~~~~~~~~

To grant Web Shell access to other users, assign them the **Can open web
shell** permission in the OpenWISP admin. You can assign this permission
directly to a user or through a group.

To open Web Shell from a device page, users must have access to the
OpenWISP admin. The WebSocket does not require staff status; it checks the
Web Shell permission and organization access instead.

Revoking Access
~~~~~~~~~~~~~~~

To revoke Web Shell access, remove the **Can open web shell** permission
or the user's access to the device's organization.

To revoke access for a superuser, deactivate their account or remove their
superuser status and any permissions that grant Web Shell access.

.. important::

    Active Web Shell sessions are automatically terminated if the user
    loses access to the device or if the device or its organization is
    deactivated.

Using Web Shell
---------------

Opening a Session
~~~~~~~~~~~~~~~~~

1. Navigate to the **Devices** page in the OpenWISP admin.
2. Click the terminal icon next to the device's IP address. Alternatively,
   open the device's administration page and click **Open Web Shell**.
3. Wait for the connection to be established before entering commands in
   the terminal.

Web Shell opens in a new browser tab. Multiple independent sessions can be
opened for the same device or different devices.

Terminal Controls
~~~~~~~~~~~~~~~~~

The following controls are available in Web Shell:

- **Search**: find text in the terminal output.
- **Fullscreen**: expand the terminal to fill the screen, if supported by
  the browser.
- **Appearance**: customize the font size, color scheme and cursor style.

The terminal automatically adjusts to the size of the browser window.

Ending a Session
~~~~~~~~~~~~~~~~

Click **Disconnect** and confirm to end an active session. If the
connection is still being established, click **Cancel** instead.

A session also ends when the user exits the shell, closes the browser tab
or navigates away from the Web Shell page.

.. warning::

    Disconnecting a session may interrupt commands running on the device.

Click **Connect** or **Retry** to start a new session after the previous
session has ended. Each new session starts with an empty terminal.

Troubleshooting
---------------

Web Shell Button Is Missing or Disabled
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Check that:

- The user has the required permissions and organization access.
- The device and its organization are active.
- The device has an enabled SSH connection configured.
- The device has an IP address, if accessing Web Shell from the device
  list.

Connection or Authentication Failed
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Check the :doc:`SSH connection configured for the device
</controller/user/push-operations>`. Ensure that the address, port and
credentials are correct.

Verify that the SSH service is running on the device and that the device
is reachable from the OpenWISP server.

SSH Host Key Verification Failed
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Ask your system administrator to verify the device's SSH host key and
update the known-hosts file configured in the
:ref:`OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE setting
<webshell_known_hosts_file>` if necessary.

Access Revoked or Could Not Be Verified
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Ask your administrator to verify your permissions and access to the
device's organization.

Connection Interrupted
~~~~~~~~~~~~~~~~~~~~~~

Check your network connection and try opening a new session. If the
problem persists, contact your system administrator.

If a connection is interrupted while running a command, check the device's
state before running the command again.
