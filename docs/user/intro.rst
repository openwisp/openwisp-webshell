Using Web Shell
===============

Open a device in the OpenWISP admin and choose **Open Web Shell**. The
terminal opens in a new tab and shows the device name. It uses the
device's configured Controller connection, so you do not need to choose an
SSH connection or enter credentials. Wait for **Connected** before typing.
Choose **Cancel** to stop setup. You can bookmark this page; opening the
bookmark shows an idle terminal, and **Start session** begins SSH. If the
connection takes longer than expected, Web Shell shows a slow connection
message while it continues trying.

Type and paste as you would in a local terminal. If a paste is rejected,
send a smaller block or wait for the connection to catch up. Resize the
window to resize the terminal.

Use **Search** to find text in the terminal output, including scrollback.
The search controls show the selected match and the number of matches. Use
**Settings** to change the terminal font size, cursor style, or color
scheme for this tab, or **Reset to defaults** to restore the original
settings. These choices also apply when you start a new session in the
same tab. **Fullscreen** expands the terminal; press Escape or use **Exit
fullscreen** to return to the admin layout.

Choose **Disconnect** and confirm, or exit the device shell to end the
session. After you confirm **Disconnect**, the terminal output is covered.
If the session ends on the device or the connection is interrupted, output
stays visible until you close the tab or choose **Connect**. Choose
**Retry** if the initial connection fails. Web Shell does not reconnect
automatically or resend input.

If the connection drops, some of the last command may have reached the
device. Check the device state before running the command again. If Web
Shell is busy, try later. If no working SSH connection is available, ask
an administrator to check the device's stored connection and network
reachability.

.. warning::

    This early development build is not ready for production devices.
    Controller's preliminary SSH probe currently accepts unknown host
    keys. The optional host-key check for the later connection does not
    cover that probe. See the :doc:`developer installation guide
    <../developer/installation>`.
