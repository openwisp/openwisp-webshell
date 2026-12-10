Web Shell: Features
===================

Web Shell provides access to the command line of managed devices directly
from the OpenWISP administration interface. Users do not need an SSH
client or access to SSH credentials.

.. warning::

    This build is not ready for production devices. Controller's
    preliminary SSH probe accepts unknown host keys, so a device that
    impersonates a managed device could receive the stored SSH password
    during that probe. The host key check on the later terminal connection
    does not protect credentials already sent. Do not enable Web Shell on
    production devices until Controller provides an approved SSH host
    identity enrollment and probe policy.

To open a session, go to the device administration page and choose **Open
Web Shell** (on the device list, the terminal icon beside the device IP
address).

Access requires all of the following, so check them if the action is
missing:

- your user account is active and has staff access,
- your user has the ``config.change_device`` permission, and is either a
  superuser or a manager of the device's organization,
- the device is not deactivated, and
- the device has an enabled SSH connection.

An enabled SSH connection alone is not enough: a deactivated device never
shows the action, even with an enabled connection. On the device list the
icon is shown only when the enabled connection exists and you may change
the device. On the device page the button is shown to users who may change
the device; if the device has no enabled SSH connection, the button is
disabled and explains that you need to add SSH credentials to the device
and enable the connection.

- Interactive SSH terminal in the browser
- Multiple independent terminal sessions
- Support for copying and pasting text
- Automatic terminal resizing
- Fullscreen mode
- Search within terminal output
- Customizable terminal font size, cursor style and color scheme
- Connection status and feedback on connection failures
- Access control based on OpenWISP permissions
- No additional software required on managed devices
