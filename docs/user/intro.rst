Web Shell: Features
===================

Web Shell provides access to the command line of managed devices directly
from the OpenWISP administration interface. Users do not need an SSH
client or access to SSH credentials.

To open a session, go to the device administration page and choose **Open
Web Shell** (on the device list, the terminal icon beside the device IP
address). The device must have an enabled SSH connection, and your user
must have permission to change the device in its organization. On the
device list the icon is shown only when the device has an enabled SSH
connection. On the device page the button is shown to users who may change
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
