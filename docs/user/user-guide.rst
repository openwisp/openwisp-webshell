Web Shell: User Guide
=====================

Web Shell allows authorized users to access the shell of managed devices
directly from the OpenWISP admin.

.. contents:: **Table of contents**:
    :depth: 2
    :local:

Requirements
------------

- The device and its organization must be active.
- The device must have an :doc:`enabled SSH connection with valid
  credentials </controller/user/push-operations>`.
- The device must be reachable from the OpenWISP server.
- The user must have an active account with the permissions and
  organization access described in :ref:`webshell_managing_access`.

.. _webshell_managing_access:

Managing Web Shell Access
-------------------------

Managing Web Shell Access
-------------------------

Web Shell access requires the **Can open web shell** permission.

By default, users in the Administrator and Operator groups have this
permission.

.. important::

    Web Shell allows users to execute arbitrary commands on a device.
    Therefore, **Custom Command** must be allowed for the device's
    organization in the
    :ref:`OPENWISP_CONTROLLER_ORGANIZATION_ENABLED_COMMANDS
    <openwisp_controller_organization_enabled_commands>` setting.

    This restriction applies to all users, including superusers.

Users can only access devices in organizations they administer. Superusers
can access devices across all organizations.

Opening the terminal page in the Django admin also requires staff status,
because Django admin only allows staff users to access its pages. This is
an admin page requirement only. Web Shell does not add a separate
staff-status rule to the WebSocket connection.

To grant Web Shell access to other users, assign them the **Can open web
shell** permission in the OpenWISP admin. You can assign it directly to a
user or through a group. Users who only have the permission to create
device commands cannot open Web Shell.

To revoke access, remove the **Can open web shell** permission or the
user's access to the device's organization. Superusers bypass the
permission check, so for a superuser, first deactivate the account or
remove superuser status. Then remove the permission or the user's access
to the device's organization.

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
