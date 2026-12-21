"""Exercise Web Shell controls in the OpenWISP admin using a browser."""

import os
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from channels.testing import ChannelsLiveServerTestCase
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.urls import reverse
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select

from openwisp_controller.connection import settings as connection_settings
from openwisp_controller.connection.models import Credentials, DeviceConnection
from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_utils.tests import SeleniumTestMixin


class WebShellSeleniumMixin(CreateConnectionsMixin, SeleniumTestMixin):
    browser = "chrome"

    def _open_shell_window(self, device, timeout=5):
        self.open(reverse("admin:config_device_change", args=[device.pk]))
        original_window = self.web_driver.current_window_handle
        self.addCleanup(self._close_shell, original_window)
        self.find_element(
            By.CSS_SELECTOR,
            ".webshell-change-action button",
            timeout=timeout,
        ).click()
        self._switch_to_new_window({original_window}, timeout=timeout)
        self.wait_for_presence(By.CSS_SELECTOR, "#terminal .xterm", timeout=timeout)

    def _close_shell(self, original_window):
        for handle in self.web_driver.window_handles:
            if handle != original_window:
                self.web_driver.switch_to.window(handle)
                self.web_driver.close()
        self.web_driver.switch_to.window(original_window)

    def _create_shell_device(self, **device_fields):
        self._create_admin(username=self.admin_username, password=self.admin_password)
        device = self._create_device(organization=self._get_org(), **device_fields)
        self._create_device_connection(
            device=device,
            update_strategy=connection_settings.CONFIG_UPDATE_MAPPING[
                "netjsonconfig.OpenWrt"
            ],
        )
        return device

    def _switch_to_new_window(self, original_windows, timeout=5):
        self.wait_until(EC.new_window_is_opened(original_windows), timeout=timeout)
        shell_window = next(
            handle
            for handle in self.web_driver.window_handles
            if handle not in original_windows
        )
        self.web_driver.switch_to.window(shell_window)

    def _wait_for_connection_state(self, state, timeout=5):
        self.wait_until(
            lambda driver: driver.find_element(By.ID, "connection-state").text == state,
            timeout=timeout,
        )


@tag("selenium_tests")
class TestWebShell(WebShellSeleniumMixin, StaticLiveServerTestCase):
    def setUp(self):
        self.device = self._create_shell_device(last_ip=None)
        self.login()
        self._open_shell_window(self.device)
        # Let the initial WSGI WebSocket 404 settle so status and button updates
        # cannot shift layout during UI geometry and hover assertions.
        self._wait_for_connection_failure()

    def _wait_for_connection_failure(self):
        self._wait_for_connection_state("Connection failed")

    def _receive_status(self, status, **fields):
        self.web_driver.execute_script(
            "testSocket.receiveStatus(arguments[0]);", {"status": status, **fields}
        )

    def _receive_output(self, text):
        # Wait for xterm to process queued writes before inspecting its output.
        self.web_driver.execute_async_script(
            'testSocket.receiveOutput(arguments[0]); testTerminal.write("", arguments[1]);',
            text,
        )

    def _sent_messages(self, message_type):
        return self.web_driver.execute_script(
            "return testSocket.sentMessages(arguments[0]);", message_type
        )

    def _start_controlled_socket(self):
        self._wait_for_connection_failure()
        # The WSGI live server cannot serve WebSockets; keep xterm and the DOM real.
        self.web_driver.execute_script("""
            // Capture library instances without exposing production internals.
            window.Terminal = class extends window.Terminal {
                constructor(options) {
                    super(options);
                    window.testTerminal = this;
                }
            };
            window.FitAddon.FitAddon = class extends window.FitAddon.FitAddon {
                constructor() {
                    super();
                    window.testFit = this;
                }
            };
            const NativeWebSocket = window.WebSocket;
            window.WebSocket = class {
                static OPEN = 1;
                constructor(url, protocols) {
                    // Notification reconnects must not replace the terminal test socket.
                    if (!new URL(url, location.href).pathname.startsWith('/ws/webshell/')) {
                        return new NativeWebSocket(url, protocols);
                    }
                    this.url = url;
                    this.readyState = 1;
                    this.bufferedAmount = 0;
                    this.messages = [];
                    window.testSocket = this;
                }
                send(message) { this.messages.push(JSON.parse(message)); }
                receiveStatus(message) {
                    this.onmessage({data: JSON.stringify(message)});
                }
                receiveOutput(text) {
                    this.onmessage({data: new TextEncoder().encode(text).buffer});
                }
                sentMessages(type) {
                    return this.messages.filter(message => message.type === type);
                }
                close() { this.readyState = 3; this.closed = true; }
            };
            document.getElementById('relaunch').click();
        """)

    def test_bookmarked_page_waits_for_an_explicit_start(self):
        open_windows = set(self.web_driver.window_handles)
        bookmarked_url = reverse(
            "admin:config_device_open_terminal", args=[self.device.pk]
        )
        self.web_driver.execute_script(
            "window.open(arguments[0], '_blank');", bookmarked_url
        )
        self._switch_to_new_window(open_windows)
        self._wait_for_connection_state("Not connected")
        # The admin theme displays object-tool labels in uppercase.
        self.assertEqual(
            self.find_element(By.ID, "relaunch").get_attribute("textContent"),
            "Start session",
        )

    def test_connection_failure_offers_a_new_session(self):
        self._wait_for_connection_failure()
        self.assertEqual(
            self.find_element(By.ID, "relaunch").get_attribute("textContent"), "Retry"
        )
        self.assertEqual(
            self.find_element(By.ID, "terminal-placeholder").is_displayed(), True
        )

    def test_search_finds_terminal_output_and_closes_with_escape(self):
        self._start_controlled_socket()
        self._receive_output("OpenWrt router\r\nOpenWrt device")
        self.find_element(By.ID, "search-toggle").click()
        search = self.find_element(By.ID, "search-input")
        search.send_keys("missing")
        self.assertEqual(self.find_element(By.ID, "search-result").text, "No matches")
        search.clear()
        search.send_keys("OpenWrt")
        self.wait_until(
            lambda driver: driver.find_element(By.ID, "search-result").text == "1 of 2",
            timeout=5,
        )
        self.find_element(By.ID, "search-next").click()
        self.wait_until(
            lambda driver: driver.find_element(By.ID, "search-result").text == "2 of 2",
            timeout=5,
        )
        search.send_keys(Keys.ESCAPE)
        self.assertEqual(
            self.web_driver.find_element(By.ID, "search-panel").is_displayed(), False
        )

    def test_terminal_preferences_are_applied(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self.find_element(By.ID, "preferences-toggle").click()
        self.find_element(By.CSS_SELECTOR, '#font-size label:has([value="18"])').click()
        self.find_element(
            By.CSS_SELECTOR, '#cursor-style label:has([value="bar"])'
        ).click()
        Select(self.find_element(By.ID, "color-scheme")).select_by_value("light")
        self.assertEqual(
            self.web_driver.execute_script(
                "return [testTerminal.options.fontSize, testTerminal.options.cursorStyle, "
                "getComputedStyle(document.querySelector('#terminal')).backgroundColor];"
            ),
            [18, "bar", "rgb(255, 255, 255)"],
        )
        self.find_element(By.ID, "preferences-reset").click()
        self.assertEqual(
            self.web_driver.execute_script(
                "return [testTerminal.options.fontSize, testTerminal.options.cursorStyle, "
                "document.getElementById('color-scheme').value];"
            ),
            [14, "block", "dark"],
        )
        # Clicking inside the terminal dismisses the preferences panel.
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.ID, "terminal")
        ).click().perform()
        self.assertEqual(
            self.web_driver.find_element(By.ID, "preferences-panel").is_displayed(),
            False,
        )
        # Escape dismisses it too, without reaching the SSH session.
        self.find_element(By.ID, "preferences-toggle").click()
        self.web_driver.execute_script("testTerminal.focus();")
        self.web_driver.switch_to.active_element.send_keys(Keys.ESCAPE)
        self.assertEqual(
            self.web_driver.find_element(By.ID, "preferences-panel").is_displayed(),
            False,
        )
        self.assertEqual(self._sent_messages("input"), [])

    def test_fullscreen_can_be_entered_and_exited(self):
        toggle = self.find_element(By.ID, "fullscreen-toggle")
        toggle.click()
        self.wait_for_script("return !!document.fullscreenElement", timeout=5)
        self.find_element(By.CSS_SELECTOR, '#fullscreen-toggle[aria-pressed="true"]')
        self.assertEqual(
            self.find_element(By.ID, "fullscreen-label").is_displayed(), True
        )
        toggle.click()
        self.wait_for_script("return !document.fullscreenElement", timeout=5)
        self.find_element(By.CSS_SELECTOR, '#fullscreen-toggle[aria-pressed="false"]')

    def test_disconnect_confirmation_can_be_cancelled_or_confirmed(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("Output before disconnect")
        self.find_element(By.ID, "disconnect").click()
        dialog = self.find_element(By.ID, "disconnect-dialog")
        self.assertEqual(dialog.get_attribute("open"), "true")
        confirm = self.find_element(By.ID, "disconnect-confirm")
        self.assertIn("danger-btn", confirm.get_attribute("class").split())
        self.assertEqual(confirm.text, "Disconnect")
        self.assertEqual(self.find_element(By.ID, "disconnect-cancel").text, "Cancel")
        self.assertNotEqual(
            confirm.value_of_css_property("background-color"),
            self.find_element(By.ID, "disconnect-cancel").value_of_css_property(
                "background-color"
            ),
        )
        self.find_element(By.ID, "disconnect-cancel").click()
        self.assertEqual(dialog.is_displayed(), False)
        self.assertEqual(self.find_element(By.ID, "connection-state").text, "Connected")
        self.find_element(By.ID, "disconnect").click()
        self.find_element(By.ID, "disconnect-confirm").click()
        self.assertEqual(dialog.is_displayed(), False)
        self.assertEqual(
            self.find_element(By.ID, "connection-state").text, "Disconnecting"
        )
        self.assertEqual(
            self.find_element(By.ID, "terminal-placeholder").is_displayed(), True
        )
        self.assertEqual(
            self.web_driver.execute_script(
                "return document.getElementById('terminal').inert"
            ),
            True,
        )
        self._receive_status("closed")
        self.assertEqual(
            self.find_element(By.ID, "placeholder-message").text,
            "Session disconnected. Start a new session to reconnect.",
        )

    def test_shell_exit_ends_session_like_disconnect(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("logout")
        self.find_element(By.ID, "search-toggle").click()
        self._receive_status("closed")
        self.assertEqual(
            self.find_element(By.ID, "placeholder-message").text,
            "Session disconnected. Start a new session to reconnect.",
        )
        self.assertEqual(
            self.web_driver.execute_script(
                "return document.getElementById('terminal').inert"
            ),
            True,
        )
        self.assertEqual(
            self.web_driver.find_element(By.ID, "search-panel").is_displayed(),
            False,
            "Search must close when the shell exits, as it does after Disconnect.",
        )
        self.assertEqual(self.find_element(By.ID, "relaunch").is_displayed(), True)

    def test_disconnect_dialog_escape_returns_focus_without_disconnecting(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        disconnect = self.find_element(By.ID, "disconnect")
        disconnect.click()
        dialog = self.find_element(By.ID, "disconnect-dialog")
        self.assertEqual(dialog.get_attribute("open"), "true")
        self.web_driver.switch_to.active_element.send_keys(Keys.ESCAPE)
        self.assertEqual(dialog.is_displayed(), False)
        self.assertEqual(self.find_element(By.ID, "connection-state").text, "Connected")
        self.assertEqual(self.web_driver.switch_to.active_element, disconnect)

    def test_slow_connection_remains_cancellable(self):
        self._wait_for_connection_failure()
        # The WSGI test server cannot hold a WebSocket open while SSH connects.
        # Capture the slow-connection timer instead of waiting ten seconds.
        self.web_driver.execute_script("""
            const originalWebSocket = window.WebSocket;
            const originalSetTimeout = window.setTimeout;
            const originalClearTimeout = window.clearTimeout;
            let slowWarning;
            window.setTimeout = (callback, delay) => {
                if (delay === 10000) slowWarning = callback;
                return 12345;
            };
            window.clearTimeout = () => {};
            window.WebSocket = class {
                close() {}
            };
            try {
                document.getElementById('relaunch').click();
                slowWarning();
            } finally {
                window.WebSocket = originalWebSocket;
                window.setTimeout = originalSetTimeout;
                window.clearTimeout = originalClearTimeout;
            }
            """)
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            f"Connection is taking longer than expected. Still attempting to reach "
            f"{self.device.name}. You can cancel and try again.",
        )
        self.find_element(By.ID, "disconnect").click()
        self.assertEqual(
            self.find_element(By.ID, "connection-state").text, "Session ended"
        )
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            "Connection cancelled. Start a new session to try again.",
        )

    def test_search_reports_a_lower_bound_when_highlight_limit_is_reached(self):
        self._start_controlled_socket()
        self._receive_output("matchword\r\n" * 1001)
        self.find_element(By.ID, "search-toggle").click()
        self.find_element(By.ID, "search-input").send_keys("matchword")
        self.wait_until(
            lambda driver: "of at least 1000"
            in driver.find_element(By.ID, "search-result").text,
            timeout=10,
        )

    def test_search_bar_overlays_the_terminal_without_changing_its_size(self):
        terminal = self.find_element(By.ID, "terminal")
        original_bounds = terminal.rect
        self.find_element(By.ID, "search-toggle").click()
        panel = self.find_element(By.ID, "search-panel")
        panel_bounds = panel.rect
        self.assertEqual(terminal.rect, original_bounds)
        self.assertGreaterEqual(panel_bounds["x"], original_bounds["x"])
        self.assertGreaterEqual(panel_bounds["y"], original_bounds["y"])
        self.assertLessEqual(
            panel_bounds["x"] + panel_bounds["width"],
            original_bounds["x"] + original_bounds["width"],
        )
        self.assertEqual(
            self.find_element(By.ID, "search-previous").accessible_name,
            "Previous match",
        )
        self.assertEqual(
            self.find_element(By.ID, "search-next").accessible_name, "Next match"
        )
        self.assertEqual(
            self.find_element(By.ID, "search-close").accessible_name, "Close search"
        )
        # The scrollbar (the xterm viewport) reaches the bottom of #terminal.
        terminal_bottom, viewport_bottom = self.web_driver.execute_script(
            "const terminal = document.getElementById('terminal');"
            "return [terminal.getBoundingClientRect().bottom,"
            " terminal.querySelector('.xterm-viewport').getBoundingClientRect().bottom];"
        )
        self.assertLessEqual(abs(terminal_bottom - viewport_bottom), 1)

    def test_search_icon_hover_and_pressed_states_use_theme_colors(self):
        toggle = self.find_element(By.ID, "search-toggle")
        default_color = toggle.value_of_css_property("color")
        ActionChains(self.web_driver).move_to_element(toggle).perform()
        self.assertNotEqual(toggle.value_of_css_property("color"), default_color)
        toggle.click()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        next_button = self.find_element(By.ID, "search-next")
        ActionChains(self.web_driver).move_to_element(next_button).perform()
        hovered = next_button.value_of_css_property("color")
        ActionChains(self.web_driver).click_and_hold(next_button).perform()
        self.assertEqual(next_button.value_of_css_property("color"), hovered)
        ActionChains(self.web_driver).release().perform()

    def test_search_controls_fit_on_a_narrow_screen(self):
        original_size = self.web_driver.get_window_size()
        self.addCleanup(
            self.web_driver.set_window_size,
            original_size["width"],
            original_size["height"],
        )
        self.web_driver.set_window_size(375, 800)
        self.find_element(By.ID, "search-toggle").click()
        search = self.find_element(By.ID, "search-input")
        search.send_keys("missing")
        self.assertEqual(self.find_element(By.ID, "search-result").text, "No matches")
        # The input must stay usable at this width, not collapse to nothing.
        self.assertGreaterEqual(search.rect["width"], 80)
        panel_bounds = self.find_element(By.ID, "search-panel").rect
        close = self.find_element(By.ID, "search-close")
        close_bounds = close.rect
        self.assertLessEqual(
            close_bounds["x"] + close_bounds["width"],
            panel_bounds["x"] + panel_bounds["width"],
        )
        close.click()
        self.assertEqual(
            self.web_driver.find_element(By.ID, "search-panel").is_displayed(), False
        )

    def test_preferences_panel_fits_on_a_narrow_screen(self):
        original_size = self.web_driver.get_window_size()
        self.addCleanup(
            self.web_driver.set_window_size,
            original_size["width"],
            original_size["height"],
        )
        self.web_driver.set_window_size(375, 800)
        self.find_element(By.ID, "preferences-toggle").click()
        panel = self.find_element(By.ID, "preferences-panel")
        panel_bounds = panel.rect
        viewport_width = self.web_driver.execute_script("return window.innerWidth")
        self.assertGreaterEqual(panel_bounds["x"], 0)
        self.assertLessEqual(panel_bounds["x"] + panel_bounds["width"], viewport_width)

    def test_failed_connection_uses_admin_error_notice(self):
        self._wait_for_connection_failure()
        status = self.find_element(By.ID, "status")
        self.assertIn("error", status.get_attribute("class").split())
        self.assertIn("Start a new session", status.text)
        self.assertIn("icon-no.svg", status.value_of_css_property("background-image"))

    def test_preferences_panel_closes_after_clicking_outside(self):
        toggle = self.find_element(By.ID, "preferences-toggle")
        default_color = toggle.value_of_css_property("color")
        default_background = toggle.value_of_css_property("background-color")
        toggle.click()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.CSS_SELECTOR, ".webshell-heading h1")
        ).click().perform()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
        self.assertEqual(
            self.web_driver.find_element(By.ID, "preferences-panel").is_displayed(),
            False,
        )
        # The button background transitions back to its default shade.
        self.wait_until(
            lambda driver: toggle.value_of_css_property("background-color")
            == default_background,
            timeout=5,
        )
        self.assertEqual(toggle.value_of_css_property("color"), default_color)

    def test_fullscreen_button_is_not_highlighted_after_clicking_outside(self):
        toggle = self.find_element(By.ID, "fullscreen-toggle")
        default_color = toggle.value_of_css_property("color")
        default_background = toggle.value_of_css_property("background-color")
        toggle.click()
        self.wait_for_script("return !!document.fullscreenElement", timeout=5)
        self.find_element(By.CSS_SELECTOR, '#fullscreen-toggle[aria-pressed="true"]')
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.CSS_SELECTOR, ".webshell-heading h1")
        ).click().perform()
        self.find_element(By.CSS_SELECTOR, '#fullscreen-toggle[aria-pressed="true"]')
        self.assertEqual(toggle.value_of_css_property("color"), default_color)
        self.assertEqual(
            toggle.value_of_css_property("background-color"), default_background
        )
        self.web_driver.execute_script("return document.exitFullscreen()")
        self.wait_for_script("return !document.fullscreenElement", timeout=5)

    def test_open_search_button_stays_highlighted_after_clicking_outside(self):
        toggle = self.find_element(By.ID, "search-toggle")
        default_color = toggle.value_of_css_property("color")
        default_background = toggle.value_of_css_property("background-color")
        toggle.click()
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.CSS_SELECTOR, ".webshell-heading h1")
        ).click().perform()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        self.assertNotEqual(toggle.value_of_css_property("color"), default_color)
        self.assertNotEqual(
            toggle.value_of_css_property("background-color"), default_background
        )

    def test_controlled_socket_uses_device_and_disables_input_until_ready(self):
        self._start_controlled_socket()
        self.assertEqual(
            self.web_driver.execute_script(
                "return [testSocket.url, testTerminal.options.disableStdin]"
            ),
            [
                f"ws://{self.live_server_url.split('://', 1)[1]}"
                f"/ws/webshell/{self.device.pk}/",
                True,
            ],
        )
        self._receive_status("ready")
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.options.disableStdin"),
            False,
        )
        self._receive_status("closed")
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.options.disableStdin"),
            True,
        )
        self.assertEqual(
            self.find_element(By.ID, "relaunch").get_attribute("textContent"), "Connect"
        )

    def test_oversized_unicode_paste_is_rejected_before_sending(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self.web_driver.execute_script('testTerminal.paste("🙂".repeat(8193));')
        self.assertEqual(
            self._sent_messages("input"),
            [],
        )
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            "Input was not sent. Send a smaller paste or wait for the connection to catch up.",
        )

    def test_selected_terminal_text_is_copied_on_select(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("copy this line")
        # Headless Chrome cannot grant clipboard permission, so capture the
        # text handed to the clipboard API instead of reading it back.
        copied = self.web_driver.execute_script("""
            window.copiedText = "";
            navigator.clipboard.writeText = (text) => {
                window.copiedText = text;
                return Promise.resolve();
            };
            testTerminal.focus();
            testTerminal.select(0, 0, 14);
            return window.copiedText;
            """)
        self.assertEqual(copied, "copy this line")
        # A successful copy confirms with a toast, without moving focus.
        self.wait_until(
            lambda driver: (
                driver.find_elements(By.CSS_SELECTOR, ".webshell-toast")
                and driver.find_element(By.CSS_SELECTOR, ".webshell-toast").text
                == "Copied to clipboard"
            ),
            timeout=5,
        )
        self.assertEqual(
            self.web_driver.execute_script(
                "return document.activeElement === testTerminal.textarea;"
            ),
            True,
        )
        # Copying again replaces the toast instead of stacking a second one.
        self.web_driver.execute_script(
            "testTerminal.clearSelection(); testTerminal.select(0, 0, 14);"
        )
        self.wait_until(
            lambda driver: len(driver.find_elements(By.CSS_SELECTOR, ".webshell-toast"))
            == 1,
            timeout=5,
        )
        # Clicking the toast dismisses it.
        self.find_element(By.CSS_SELECTOR, ".webshell-toast").click()
        self.assertEqual(
            self.web_driver.find_elements(By.CSS_SELECTOR, ".webshell-toast"),
            [],
        )
        # A failed clipboard write tells the user how to copy manually.
        self.web_driver.execute_script("""
            navigator.clipboard.writeText = () =>
                Promise.reject(new Error("denied"));
            testTerminal.focus();
            testTerminal.clearSelection();
            testTerminal.select(0, 0, 5);
            """)
        self.wait_until(
            lambda driver: (
                driver.find_elements(By.CSS_SELECTOR, ".webshell-toast")
                and driver.find_element(By.CSS_SELECTOR, ".webshell-toast").text
                == "Could not copy. Allow clipboard access or copy manually."
            ),
            timeout=5,
        )
        # Without a selection, Ctrl+C still interrupts the session. The
        # helper textarea sits off-screen, so find it without waiting for
        # visibility.
        self.web_driver.execute_script("testTerminal.clearSelection();")
        self.web_driver.find_element(
            By.CSS_SELECTOR, ".xterm-helper-textarea"
        ).send_keys(Keys.CONTROL + "c")
        self.assertEqual(
            [message["data"] for message in self._sent_messages("input")],
            ["\x03"],
        )

    def test_reconnecting_clears_terminal_and_preserves_preferences(self):
        self._start_controlled_socket()
        self.find_element(By.ID, "preferences-toggle").click()
        self.find_element(By.CSS_SELECTOR, '#font-size label:has([value="18"])').click()
        self._receive_status("ready")
        self._receive_output("old output")
        self._receive_status("closed")
        self.assertEqual(
            self.find_element(By.ID, "placeholder-message").text,
            "Session disconnected. Start a new session to reconnect.",
        )
        self.web_driver.execute_script("window.previousTerminal = testTerminal")
        self.find_element(By.ID, "relaunch").click()
        self.assertEqual(
            self.web_driver.execute_script(
                "return [testTerminal === previousTerminal, testTerminal.options.fontSize, "
                "testTerminal.buffer.active.getLine(0).translateToString(true)]"
            ),
            [False, 18, ""],
        )

    def test_interrupted_session_keeps_output_and_closes_confirmation(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("device output")
        self.find_element(By.ID, "disconnect").click()
        self._receive_status("error", reason="device_lost")
        self.assertEqual(
            self.web_driver.find_element(By.ID, "disconnect-dialog").is_displayed(),
            False,
        )
        self.assertEqual(
            self.find_element(By.ID, "connection-state").text, "Connection interrupted"
        )
        self.assertEqual(
            self.web_driver.find_element(By.ID, "terminal-placeholder").is_displayed(),
            False,
        )
        self.assertIn(
            "Previous terminal output", self.find_element(By.ID, "status").text
        )

    def test_cancelled_confirmation_does_not_send_disconnect(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self.find_element(By.ID, "disconnect").click()
        self.find_element(By.ID, "disconnect-cancel").click()
        self.assertEqual(
            len(self._sent_messages("disconnect")),
            0,
        )
        self.find_element(By.ID, "disconnect").click()
        self.find_element(By.ID, "disconnect-confirm").click()
        self.assertEqual(
            len(self._sent_messages("disconnect")),
            1,
        )

    def test_terminal_resize_is_clamped_before_sending(self):
        self._start_controlled_socket()
        self.web_driver.execute_script("""
            testFit.proposeDimensions = () => ({cols: 720, rows: 240});
            testSocket.receiveStatus({status: "ready"});
        """)
        self.assertEqual(
            self._sent_messages("resize"),
            [{"type": "resize", "cols": 500, "rows": 200}],
        )
        self.assertEqual(
            self.web_driver.execute_script(
                "return [testTerminal.cols, testTerminal.rows]"
            ),
            [500, 200],
        )

    def test_ready_connection_cancels_slow_warning(self):
        self._start_controlled_socket()
        self.find_element(By.ID, "disconnect").click()
        result = self.web_driver.execute_script("""
            const originalSetTimeout = window.setTimeout;
            const originalClearTimeout = window.clearTimeout;
            let warning;
            let cancelled = false;
            window.setTimeout = (callback, delay) => {
                warning = callback;
                return 12345;
            };
            window.clearTimeout = timer => {
                if (timer === 12345) cancelled = true;
            };
            try {
                document.getElementById('relaunch').click();
                testSocket.receiveStatus({status: "ready"});
                warning();
                return [cancelled, document.getElementById("connection-state").textContent];
            } finally {
                window.setTimeout = originalSetTimeout;
                window.clearTimeout = originalClearTimeout;
            }
        """)
        self.assertEqual(result, [True, "Connected"])

    def test_buffered_input_is_rejected_without_partial_delivery(self):
        self._start_controlled_socket()
        self.web_driver.execute_script("""
            testSocket.receiveStatus({status: "ready"});
            testSocket.bufferedAmount = 65536;
            testTerminal.paste("show version");
        """)
        self.assertEqual(
            self._sent_messages("input"),
            [],
        )
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            "Input was not sent. Send a smaller paste or wait for the connection to catch up.",
        )

    def test_output_is_acknowledged_after_xterm_processes_it(self):
        self._start_controlled_socket()
        # Hold xterm's write callback: no ACK may be sent until it runs.
        result = self.web_driver.execute_script("""
            testSocket.receiveStatus({status: "ready"});
            let writeCallback;
            testTerminal.write = (data, callback) => {
                writeCallback = callback;
            };
            testSocket.receiveOutput("A🙂");
            const before = testSocket.sentMessages("ack");
            writeCallback();
            const after = testSocket.sentMessages("ack");
            return [before, after];
        """)
        # "A🙂" is two characters but five UTF-8 bytes.
        self.assertEqual(result, [[], [{"type": "ack", "bytes": 5}]])

    def test_notification_socket_does_not_replace_controlled_terminal_socket(self):
        self._start_controlled_socket()
        result = self.web_driver.execute_script("""
            const terminalSocket = testSocket;
            const notificationSocket = new WebSocket(
                `ws://${location.host}/ws/notification/`
            );
            notificationSocket.close();
            return testSocket === terminalSocket;
        """)
        self.assertEqual(
            result,
            True,
            "Notification reconnects must not replace the controlled terminal socket.",
        )

    def test_authorization_unavailable_error_explains_why_the_terminal_closed(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_status("error", reason="authorization_unavailable")
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            "Your access could not be verified. The terminal has been disconnected. "
            "Start a new session to try again.",
        )
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.options.disableStdin"),
            True,
        )

    def test_access_revoked_error_explains_why_the_terminal_closed(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("previous line\r\n" * 60 + "device output")
        self._receive_status("error", reason="authorization_revoked")
        self.assertEqual(
            self.find_element(By.ID, "connection-state").text, "Access revoked"
        )
        self.assertEqual(
            self.find_element(By.ID, "connection-state").get_attribute("data-state"),
            "error",
        )
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            "Your access to this device has been revoked. The session has ended. "
            "You can still view the previous terminal output.",
        )
        self.assertEqual(self.find_element(By.ID, "relaunch").is_enabled(), False)
        self.assertEqual(
            self.find_element(By.ID, "relaunch").value_of_css_property("cursor"),
            "not-allowed",
        )
        self.assertEqual(self.find_element(By.ID, "search-toggle").is_enabled(), True)
        self.wait_until(
            lambda driver: not driver.find_elements(By.CSS_SELECTOR, ".xterm-cursor"),
            timeout=5,
        )
        self.assertEqual(
            self.web_driver.execute_script("""
                    testTerminal.paste("should not send");
                    testTerminal.selectAll();
                    return [testTerminal.options.disableStdin,
                        testTerminal.getSelection().includes("device output"),
                        document.getElementById("terminal").inert,
                        testSocket.sentMessages("input").length];
                """),
            [True, True, False, 0],
        )
        self.assertEqual(
            self.web_driver.execute_script("""
                    testTerminal.scrollToTop();
                    const top = testTerminal.buffer.active.viewportY;
                    testTerminal.scrollToBottom();
                    return [top, testTerminal.buffer.active.viewportY > top];
                """),
            [0, True],
        )
        self.find_element(By.ID, "search-toggle").click()
        self.find_element(By.ID, "search-input").send_keys("device output")
        self.wait_until(
            lambda driver: driver.find_element(By.ID, "search-result").text == "1 of 1",
            timeout=5,
        )
        self.find_element(By.ID, "preferences-toggle").click()
        self.find_element(By.CSS_SELECTOR, '#font-size label:has([value="18"])').click()
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.options.fontSize"),
            18,
        )
        self.find_element(By.ID, "fullscreen-toggle").click()
        self.wait_for_script("return !!document.fullscreenElement", timeout=5)

    def test_search_and_preferences_are_exclusive_and_highlight_the_open_panel(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        search_toggle = self.find_element(By.ID, "search-toggle")
        preferences_toggle = self.find_element(By.ID, "preferences-toggle")
        search_color = search_toggle.value_of_css_property("background-color")
        preferences_color = preferences_toggle.value_of_css_property("background-color")
        search_toggle.click()
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.ID, "terminal")
        ).perform()
        self.assertEqual(search_toggle.get_attribute("aria-expanded"), "true")
        self.assertNotEqual(
            search_toggle.value_of_css_property("background-color"), search_color
        )
        preferences_toggle.click()
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.ID, "terminal")
        ).perform()
        self.assertEqual(search_toggle.get_attribute("aria-expanded"), "false")
        self.assertEqual(
            self.web_driver.find_element(By.ID, "search-panel").is_displayed(), False
        )
        self.assertEqual(
            search_toggle.value_of_css_property("background-color"), search_color
        )
        self.assertEqual(preferences_toggle.get_attribute("aria-expanded"), "true")
        self.assertNotEqual(
            preferences_toggle.value_of_css_property("background-color"),
            preferences_color,
        )
        search_toggle.click()
        self.assertEqual(preferences_toggle.get_attribute("aria-expanded"), "false")
        self.assertEqual(
            self.web_driver.find_element(By.ID, "preferences-panel").is_displayed(),
            False,
        )
        self.assertEqual(search_toggle.get_attribute("aria-expanded"), "true")

    def test_search_refresh_does_not_copy_its_selection(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("OpenWrt router\r\n")
        self.web_driver.execute_script("""
            window.copiedSelections = [];
            navigator.clipboard.writeText = (text) => {
                window.copiedSelections.push(text);
                return Promise.resolve();
            };
        """)
        self.find_element(By.ID, "search-toggle").click()
        self.find_element(By.ID, "search-input").send_keys("OpenWrt")
        self.wait_until(
            lambda driver: driver.find_element(By.ID, "search-result").text == "1 of 1",
            timeout=5,
        )
        self.web_driver.execute_script("""
            testTerminal.focus();
            testTerminal.select(0, 0, 3);
            window.copiedSelections = [];
        """)
        self._receive_output("OpenWrt device\r\n")
        self.wait_until(
            lambda driver: driver.find_element(By.ID, "search-result").text.endswith(
                "of 2"
            ),
            timeout=5,
        )
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.getSelection();"),
            "OpenWrt",
        )
        self.assertEqual(
            self.web_driver.execute_script("return window.copiedSelections;"), []
        )

    def test_fullscreen_clipboard_fallback_uses_console_and_reports_failure(self):
        self._start_controlled_socket()
        self._receive_status("ready")
        self._receive_output("copy this line")
        self.find_element(By.ID, "fullscreen-toggle").click()
        self.wait_for_script("return !!document.fullscreenElement", timeout=5)
        result = self.web_driver.execute_script("""
            Object.defineProperty(navigator, "clipboard", {value: undefined});
            document.execCommand = (command) => {
                window.fallbackCopy = {
                    command,
                    value: document.activeElement.value,
                    inFullscreen: document.fullscreenElement.contains(document.activeElement)
                };
                return true;
            };
            testTerminal.focus();
            testTerminal.select(0, 0, 14);
            return window.fallbackCopy;
        """)
        self.assertEqual(
            result,
            {"command": "copy", "value": "copy this line", "inFullscreen": True},
        )
        self.assertEqual(
            self.find_element(By.CSS_SELECTOR, ".webshell-toast").text,
            "Copied to clipboard",
        )
        self.web_driver.execute_script("""
            document.execCommand = () => false;
            testTerminal.clearSelection();
            testTerminal.select(0, 0, 5);
        """)
        self.assertEqual(
            self.find_element(By.CSS_SELECTOR, ".webshell-toast").text,
            "Could not copy. Allow clipboard access or copy manually.",
        )


@tag("selenium_tests", "ssh_e2e")
@skipUnless(os.environ.get("WEBSHELL_SSH_E2E") == "1", "SSH container not enabled")
class TestWebShellEndToEnd(WebShellSeleniumMixin, ChannelsLiveServerTestCase):
    retry_max = 0

    @classmethod
    def setUpClass(cls):
        home = TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        environment = patch.dict("os.environ", {"HOME": home.name, "SSH_AUTH_SOCK": ""})
        environment.start()
        cls.addClassCleanup(environment.stop)
        super().setUpClass()

    def test_admin_sends_input_and_receives_ssh_output(self):
        organization = self._get_org()
        device = self._create_device(
            organization=organization, management_ip="127.0.0.1"
        )
        credentials = Credentials.objects.create(
            organization=organization,
            name="Disposable SSH container",
            connector="openwisp_controller.connection.connectors.ssh.Ssh",
            auto_add=False,
            params={
                "username": "webshell",
                "password": "webshell-test-only",
                "port": int(os.environ.get("WEBSHELL_SSH_PORT", "2222")),
            },
        )
        DeviceConnection.objects.create(
            device=device,
            credentials=credentials,
            enabled=True,
            update_strategy=connection_settings.CONFIG_UPDATE_MAPPING[
                "netjsonconfig.OpenWrt"
            ],
        )
        self.login()
        self._open_shell_window(device, timeout=20)
        self._wait_for_connection_state("Connected", timeout=20)
        terminal_input = self.web_driver.find_element(
            By.CSS_SELECTOR, ".xterm-helper-textarea"
        )
        terminal_input.send_keys("printf '\\127EBSHELL_E2E_OK\\n'", Keys.ENTER)
        self.wait_until(
            lambda driver: "WEBSHELL_E2E_OK"
            in driver.find_element(By.CSS_SELECTOR, ".xterm-screen").text,
            timeout=20,
        )
        terminal_input.send_keys("exit", Keys.ENTER)
        self._wait_for_connection_state("Session ended", timeout=20)
        self.assertEqual(
            self.find_element(By.ID, "placeholder-message").text,
            "Session disconnected. Start a new session to reconnect.",
        )


@tag("selenium_tests")
class TestDeviceChangePageWebShellButton(
    WebShellSeleniumMixin, StaticLiveServerTestCase
):
    """Keep this separate from browser tests that open a shell in setUp."""

    retry_max = 0

    def setUp(self):
        self.device = self._create_shell_device(management_ip="192.0.2.1")
        self.login()

    def test_open_shell_button_starts_shell_in_new_tab(self):
        self.open(reverse("admin:config_device_change", args=[self.device.pk]))
        button = self.find_element(By.CSS_SELECTOR, ".webshell-change-action button")
        self.assertEqual(button.is_enabled(), True)
        self.assertEqual(button.get_attribute("textContent"), "Open Shell")
        self.assertEqual(button.get_attribute("type"), "submit")
        icon = button.find_element(By.CSS_SELECTOR, ".webshell-open-shell-icon")
        self.assertEqual(
            self.web_driver.execute_script(
                "return [arguments[0].getBoundingClientRect().width,"
                " getComputedStyle(arguments[0]).backgroundColor];",
                icon,
            ),
            [16, "rgb(255, 255, 255)"],
        )

        original_window = self.web_driver.current_window_handle
        self.addCleanup(self._close_shell, original_window)
        button.click()
        self._switch_to_new_window({original_window})
        self.wait_for_presence(By.ID, "status", timeout=5)
        console = self.find_element(By.ID, "webshell-console")
        self.assertEqual(console.get_attribute("data-autostart"), "true")

    def test_device_without_connection_disables_change_page_button(self):
        DeviceConnection.objects.filter(device=self.device).delete()
        self.open(reverse("admin:config_device_change", args=[self.device.pk]))
        action_container = self.find_element(By.CSS_SELECTOR, ".webshell-change-action")
        self.assertEqual(action_container.value_of_css_property("margin-top"), "-2px")
        action = self.find_element(
            By.CSS_SELECTOR,
            'button[aria-label^="Open Shell. Add or enable SSH credentials"]',
        )
        self.assertEqual(action.is_enabled(), False)
        self.assertEqual(action.get_attribute("textContent"), "Open Shell")
        # The reason is on the list item, because browsers do not show
        # tooltips for disabled buttons.
        self.assertEqual(
            action_container.get_attribute("title"),
            "Add or enable SSH credentials for this device to open Web Shell.",
        )
        self.assertEqual(
            action.find_element(
                By.CSS_SELECTOR, ".webshell-open-shell-icon"
            ).is_displayed(),
            True,
        )
        # On narrow screens the button spans the full width of its list item,
        # like the other object-tools actions.
        original_size = self.web_driver.get_window_size()
        self.addCleanup(
            self.web_driver.set_window_size,
            original_size["width"],
            original_size["height"],
        )
        self.web_driver.set_window_size(375, 800)
        self.open(reverse("admin:config_device_change", args=[self.device.pk]))
        action_container = self.find_element(By.CSS_SELECTOR, ".webshell-change-action")
        action = self.find_element(By.CSS_SELECTOR, ".webshell-change-action button")
        self.assertAlmostEqual(
            action.rect["width"], action_container.rect["width"], delta=1
        )
