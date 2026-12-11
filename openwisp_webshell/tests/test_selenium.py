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
from selenium.webdriver.support.ui import Select, WebDriverWait

from openwisp_controller.connection import settings as connection_settings
from openwisp_controller.connection.models import Credentials, DeviceConnection
from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_utils.tests import SeleniumTestMixin


class WebShellSeleniumMixin(CreateConnectionsMixin, SeleniumTestMixin):
    browser = "chrome"

    def login(self, username=None, password=None, driver=None):
        driver = driver or self.web_driver
        super().login(username=username, password=password, driver=driver)
        # With Chrome's eager page load strategy, SeleniumTestMixin.login() can
        # return while the login POST is still on /admin/login/, letting the
        # late redirect to /admin/ overwrite the next self.open() navigation.
        self.wait_until(
            lambda current_driver: "admin/login" not in current_driver.current_url,
            timeout=10,
            driver=driver,
        )
        self._wait_until_page_ready(driver=driver, timeout=10)

    def _open_shell_window(self, device, timeout=5):
        self.open(reverse("admin:config_device_change", args=[device.pk]))
        original_window = self.web_driver.current_window_handle
        self.addCleanup(self._close_shell, original_window)
        self.find_element(
            By.CSS_SELECTOR,
            'form[action*="/config/device/"][action$="/webshell/"] button',
            timeout=timeout,
        ).click()
        WebDriverWait(self.web_driver, timeout).until(EC.number_of_windows_to_be(2))
        shell_window = next(
            handle
            for handle in self.web_driver.window_handles
            if handle != original_window
        )
        self.web_driver.switch_to.window(shell_window)
        self.wait_for_presence(By.CSS_SELECTOR, "#terminal .xterm", timeout=timeout)

    def _close_shell(self, original_window):
        for handle in self.web_driver.window_handles:
            if handle != original_window:
                self.web_driver.switch_to.window(handle)
                self.web_driver.close()
        self.web_driver.switch_to.window(original_window)


@tag("selenium_tests")
class TestWebShell(WebShellSeleniumMixin, StaticLiveServerTestCase):
    def setUp(self):
        self._create_admin(username=self.admin_username, password=self.admin_password)
        self.device = self._create_device(organization=self._get_org(), last_ip=None)
        self._create_device_connection(
            device=self.device,
            update_strategy=connection_settings.CONFIG_UPDATE_MAPPING[
                "netjsonconfig.OpenWrt"
            ],
        )
        self.login()
        self._open_shell_window(self.device)
        # Let the initial WSGI WebSocket 404 settle so status and button updates
        # cannot shift layout during UI geometry and hover assertions.
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.find_element(By.ID, "connection-state").text
            == "Connection failed"
        )

    def test_bookmarked_page_waits_for_an_explicit_start(self):
        open_windows = set(self.web_driver.window_handles)
        bookmarked_url = reverse(
            "admin:config_device_open_terminal", args=[self.device.pk]
        )
        self.web_driver.execute_script(
            "window.open(arguments[0], '_blank');", bookmarked_url
        )
        WebDriverWait(self.web_driver, 5).until(EC.number_of_windows_to_be(3))
        bookmark_window = next(
            handle
            for handle in self.web_driver.window_handles
            if handle not in open_windows
        )
        self.web_driver.switch_to.window(bookmark_window)
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.find_element(By.ID, "connection-state").text
            == "Not connected"
        )
        # The admin theme displays object-tool labels in uppercase.
        self.assertEqual(
            self.find_element(By.ID, "relaunch").get_attribute("textContent"),
            "Start session",
        )

    def test_connection_failure_offers_a_new_session(self):
        state = self.find_element(By.ID, "connection-state")
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: state.text == "Connection failed"
        )
        self.assertEqual(
            self.find_element(By.ID, "relaunch").get_attribute("textContent"), "Retry"
        )
        self.assertEqual(
            self.find_element(By.ID, "terminal-placeholder").is_displayed(), True
        )

    def test_search_finds_terminal_output_and_closes_with_escape(self):
        self._start_controlled_socket()
        self.web_driver.execute_async_script("""
            const done = arguments[0];
            testSocket.onmessage({data: new TextEncoder().encode(
                'OpenWrt router\\r\\nOpenWrt device'
            ).buffer});
            testTerminal.write('', done);
        """)
        self.find_element(By.ID, "search-toggle").click()
        search = self.find_element(By.ID, "search-input")
        search.send_keys("missing")
        self.assertEqual(self.find_element(By.ID, "search-result").text, "No matches")
        search.clear()
        search.send_keys("OpenWrt")
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.find_element(By.ID, "search-result").text == "1 of 2"
        )
        self.find_element(By.ID, "search-next").click()
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.find_element(By.ID, "search-result").text == "2 of 2"
        )
        search.send_keys(Keys.ESCAPE)
        self.assertEqual(
            self.web_driver.find_element(By.ID, "search-panel").is_displayed(), False
        )

    def test_settings_change_terminal_appearance(self):
        self._start_controlled_socket()
        self.find_element(By.ID, "settings-toggle").click()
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
        self.find_element(By.ID, "settings-reset").click()
        self.assertEqual(
            self.web_driver.execute_script(
                "return [testTerminal.options.fontSize, testTerminal.options.cursorStyle, "
                "document.getElementById('color-scheme').value];"
            ),
            [14, "block", "dark"],
        )

    def test_fullscreen_can_be_entered_and_exited(self):
        toggle = self.find_element(By.ID, "fullscreen-toggle")
        toggle.click()
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.execute_script("return !!document.fullscreenElement")
        )
        self.find_element(By.CSS_SELECTOR, '#fullscreen-toggle[aria-pressed="true"]')
        self.assertEqual(
            self.find_element(By.ID, "fullscreen-label").is_displayed(), True
        )
        toggle.click()
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: not driver.execute_script(
                "return !!document.fullscreenElement"
            )
        )
        self.find_element(By.CSS_SELECTOR, '#fullscreen-toggle[aria-pressed="false"]')

    def test_disconnect_confirmation_can_be_cancelled_or_confirmed(self):
        self._start_controlled_socket()
        self.web_driver.execute_async_script("""
            const done = arguments[0];
            testSocket.onmessage({data: JSON.stringify({status: 'ready'})});
            testSocket.onmessage({data: new TextEncoder().encode('Output before disconnect').buffer});
            testTerminal.write('', done);
        """)
        self.find_element(By.ID, "disconnect").click()
        dialog = self.find_element(By.ID, "disconnect-dialog")
        self.assertEqual(dialog.get_attribute("open"), "true")
        confirm = self.find_element(By.ID, "disconnect-confirm")
        self.assertIn("danger-btn", confirm.get_attribute("class").split())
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
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "closed"})})'
        )
        self.assertEqual(
            self.find_element(By.ID, "placeholder-message").text,
            "Session disconnected. Start a new session to reconnect.",
        )

    def test_shell_exit_ends_session_like_disconnect(self):
        self._start_controlled_socket()
        self.web_driver.execute_async_script("""
            const done = arguments[0];
            testSocket.onmessage({data: JSON.stringify({status: 'ready'})});
            testSocket.onmessage({data: new TextEncoder().encode('logout').buffer});
            testTerminal.write('', done);
        """)
        self.find_element(By.ID, "search-toggle").click()
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "closed"})})'
        )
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
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "ready"})})'
        )
        disconnect = self.find_element(By.ID, "disconnect")
        disconnect.click()
        dialog = self.find_element(By.ID, "disconnect-dialog")
        self.assertEqual(dialog.get_attribute("open"), "true")
        self.web_driver.switch_to.active_element.send_keys(Keys.ESCAPE)
        self.assertEqual(dialog.is_displayed(), False)
        self.assertEqual(self.find_element(By.ID, "connection-state").text, "Connected")
        self.assertEqual(self.web_driver.switch_to.active_element, disconnect)

    def test_slow_connection_remains_cancellable(self):
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.find_element(By.ID, "connection-state").text
            == "Connection failed"
        )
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
        self.web_driver.execute_async_script("""
            const done = arguments[0];
            testSocket.onmessage({data: new TextEncoder().encode(
                'matchword\\r\\n'.repeat(1001)
            ).buffer});
            testTerminal.write('', done);
        """)
        self.find_element(By.ID, "search-toggle").click()
        self.find_element(By.ID, "search-input").send_keys("matchword")
        WebDriverWait(self.web_driver, 10).until(
            lambda driver: "of at least 1000"
            in driver.find_element(By.ID, "search-result").text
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
        self.assertNotEqual(next_button.value_of_css_property("color"), hovered)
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

    def test_settings_panel_fits_on_a_narrow_screen(self):
        original_size = self.web_driver.get_window_size()
        self.addCleanup(
            self.web_driver.set_window_size,
            original_size["width"],
            original_size["height"],
        )
        self.web_driver.set_window_size(375, 800)
        self.find_element(By.ID, "settings-toggle").click()
        panel = self.find_element(By.ID, "settings-panel")
        panel_bounds = panel.rect
        viewport_width = self.web_driver.execute_script("return window.innerWidth")
        self.assertGreaterEqual(panel_bounds["x"], 0)
        self.assertLessEqual(panel_bounds["x"] + panel_bounds["width"], viewport_width)

    def test_failed_connection_uses_admin_error_notice(self):
        state = self.find_element(By.ID, "connection-state")
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: state.text == "Connection failed"
        )
        status = self.find_element(By.ID, "status")
        self.assertIn("error", status.get_attribute("class").split())
        self.assertIn("Start a new session", status.text)
        self.assertIn("icon-no.svg", status.value_of_css_property("background-image"))

    def test_open_settings_button_is_not_highlighted_after_clicking_outside(self):
        toggle = self.find_element(By.ID, "settings-toggle")
        default_color = toggle.value_of_css_property("color")
        default_background = toggle.value_of_css_property("background-color")
        toggle.click()
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.CSS_SELECTOR, ".webshell-heading h1")
        ).click().perform()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        self.assertEqual(toggle.value_of_css_property("color"), default_color)
        self.assertEqual(
            toggle.value_of_css_property("background-color"), default_background
        )

    def test_fullscreen_button_is_not_highlighted_after_clicking_outside(self):
        toggle = self.find_element(By.ID, "fullscreen-toggle")
        default_color = toggle.value_of_css_property("color")
        default_background = toggle.value_of_css_property("background-color")
        toggle.click()
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.execute_script("return !!document.fullscreenElement")
        )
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
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: not driver.execute_script(
                "return !!document.fullscreenElement"
            )
        )

    def test_open_search_button_is_not_highlighted_after_clicking_outside(self):
        toggle = self.find_element(By.ID, "search-toggle")
        default_color = toggle.value_of_css_property("color")
        default_background = toggle.value_of_css_property("background-color")
        toggle.click()
        ActionChains(self.web_driver).move_to_element(
            self.find_element(By.CSS_SELECTOR, ".webshell-heading h1")
        ).click().perform()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        self.assertEqual(toggle.value_of_css_property("color"), default_color)
        self.assertEqual(
            toggle.value_of_css_property("background-color"), default_background
        )

    def _start_controlled_socket(self):
        WebDriverWait(self.web_driver, 5).until(
            lambda driver: driver.find_element(By.ID, "connection-state").text
            == "Connection failed"
        )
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
                close() { this.readyState = 3; this.closed = true; }
            };
            document.getElementById('relaunch').click();
        """)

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
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "ready"})})'
        )
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.options.disableStdin"),
            False,
        )
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "closed"})})'
        )
        self.assertEqual(
            self.web_driver.execute_script("return testTerminal.options.disableStdin"),
            True,
        )
        self.assertEqual(
            self.find_element(By.ID, "relaunch").get_attribute("textContent"), "Connect"
        )

    def test_oversized_unicode_paste_is_rejected_before_sending(self):
        self._start_controlled_socket()
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "ready"})});'
            'testTerminal.paste("🙂".repeat(8193));'
        )
        self.assertEqual(
            self.web_driver.execute_script(
                'return testSocket.messages.filter(message => message.type === "input")'
            ),
            [],
        )
        self.assertEqual(
            self.find_element(By.ID, "status").text,
            "Input was not sent. Send a smaller paste or wait for the connection to catch up.",
        )

    def test_reconnecting_clears_terminal_and_preserves_appearance(self):
        self._start_controlled_socket()
        self.find_element(By.ID, "settings-toggle").click()
        self.find_element(By.CSS_SELECTOR, '#font-size label:has([value="18"])').click()
        self.web_driver.execute_async_script("""
            const done = arguments[0];
            testSocket.onmessage({data: JSON.stringify({status: "ready"})});
            testSocket.onmessage({data: new TextEncoder().encode("old output").buffer});
            testTerminal.write("", done);
        """)
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "closed"})})'
        )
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
        self.web_driver.execute_async_script("""
            const done = arguments[0];
            testSocket.onmessage({data: JSON.stringify({status: "ready"})});
            testSocket.onmessage({data: new TextEncoder().encode("device output").buffer});
            testTerminal.write("", done);
        """)
        self.find_element(By.ID, "disconnect").click()
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "error", reason: "device_lost"})})'
        )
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
        self.web_driver.execute_script(
            'testSocket.onmessage({data: JSON.stringify({status: "ready"})})'
        )
        self.find_element(By.ID, "disconnect").click()
        self.find_element(By.ID, "disconnect-cancel").click()
        self.assertEqual(
            self.web_driver.execute_script(
                'return testSocket.messages.filter(message => message.type === "disconnect").length'
            ),
            0,
        )
        self.find_element(By.ID, "disconnect").click()
        self.find_element(By.ID, "disconnect-confirm").click()
        self.assertEqual(
            self.web_driver.execute_script(
                'return testSocket.messages.filter(message => message.type === "disconnect").length'
            ),
            1,
        )

    def test_terminal_resize_is_clamped_before_sending(self):
        self._start_controlled_socket()
        self.web_driver.execute_script("""
            testFit.proposeDimensions = () => ({cols: 720, rows: 240});
            testSocket.onmessage({data: JSON.stringify({status: "ready"})});
        """)
        self.assertEqual(
            self.web_driver.execute_script(
                'return testSocket.messages.filter(message => message.type === "resize")'
            ),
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
                testSocket.onmessage({data: JSON.stringify({status: "ready"})});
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
            testSocket.onmessage({data: JSON.stringify({status: "ready"})});
            testSocket.bufferedAmount = 65536;
            testTerminal.paste("show version");
        """)
        self.assertEqual(
            self.web_driver.execute_script(
                'return testSocket.messages.filter(message => message.type === "input")'
            ),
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
            testSocket.onmessage({data: JSON.stringify({status: "ready"})});
            let writeCallback;
            testTerminal.write = (data, callback) => {
                writeCallback = callback;
            };
            const output = new TextEncoder().encode("A🙂");
            testSocket.onmessage({data: output.buffer});
            const before = testSocket.messages.filter(
                message => message.type === "ack"
            );
            writeCallback();
            const after = testSocket.messages.filter(
                message => message.type === "ack"
            );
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

    def test_authorization_errors_explain_why_the_terminal_closed(self):
        self._start_controlled_socket()

        with self.subTest("authorization unavailable"):
            self.web_driver.execute_script("""
                testSocket.onmessage({data: JSON.stringify({status: "ready"})});
                testSocket.onmessage({data: JSON.stringify({
                    status: "error", reason: "authorization_unavailable"
                })});
            """)
            self.assertEqual(
                self.find_element(By.ID, "status").text,
                "Your access could not be verified. The terminal has been disconnected. "
                "Start a new session to try again.",
            )
            self.assertEqual(
                self.web_driver.execute_script(
                    "return testTerminal.options.disableStdin"
                ),
                True,
            )

        with self.subTest("access revoked"):
            self.find_element(By.ID, "relaunch").click()
            self.web_driver.execute_async_script("""
                const done = arguments[0];
                testSocket.onmessage({data: JSON.stringify({status: "ready"})});
                testSocket.onmessage({data: new TextEncoder().encode(
                    "previous line\\r\\n".repeat(60) + "device output"
                ).buffer});
                testTerminal.write("", done);
            """)
            self.web_driver.execute_script("""
                testSocket.onmessage({data: JSON.stringify({
                    status: "error", reason: "authorization_revoked"
                })});
            """)
            self.assertEqual(
                self.find_element(By.ID, "connection-state").text, "Access revoked"
            )
            self.assertEqual(
                self.find_element(By.ID, "connection-state").get_attribute(
                    "data-state"
                ),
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
            self.assertEqual(
                self.find_element(By.ID, "search-toggle").is_enabled(), True
            )
            WebDriverWait(self.web_driver, 5).until(
                lambda driver: not driver.find_elements(
                    By.CSS_SELECTOR, ".xterm-cursor"
                )
            )
            self.assertEqual(
                self.web_driver.execute_script("""
                    testTerminal.paste("should not send");
                    testTerminal.selectAll();
                    return [testTerminal.options.disableStdin,
                        testTerminal.getSelection().includes("device output"),
                        document.getElementById("terminal").inert,
                        testSocket.messages.filter(message => message.type === "input").length];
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
            WebDriverWait(self.web_driver, 5).until(
                lambda driver: driver.find_element(By.ID, "search-result").text
                == "1 of 1"
            )
            self.find_element(By.ID, "settings-toggle").click()
            self.find_element(
                By.CSS_SELECTOR, '#font-size label:has([value="18"])'
            ).click()
            self.assertEqual(
                self.web_driver.execute_script("return testTerminal.options.fontSize"),
                18,
            )
            self.find_element(By.ID, "fullscreen-toggle").click()
            WebDriverWait(self.web_driver, 5).until(
                lambda driver: driver.execute_script(
                    "return !!document.fullscreenElement"
                )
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
        wait = WebDriverWait(self.web_driver, 20)
        wait.until(
            lambda driver: driver.find_element(By.ID, "connection-state").text
            == "Connected"
        )
        terminal_input = self.web_driver.find_element(
            By.CSS_SELECTOR, ".xterm-helper-textarea"
        )
        terminal_input.send_keys("printf '\\127EBSHELL_E2E_OK\\n'", Keys.ENTER)
        wait.until(
            lambda driver: "WEBSHELL_E2E_OK"
            in driver.find_element(By.CSS_SELECTOR, ".xterm-screen").text
        )
        terminal_input.send_keys("exit", Keys.ENTER)
        wait.until(
            lambda driver: driver.find_element(By.ID, "connection-state").text
            == "Session ended"
        )
        self.assertEqual(
            self.find_element(By.ID, "placeholder-message").text,
            "Session disconnected. Start a new session to reconnect.",
        )


@tag("selenium_tests")
class TestDeviceChangelistWebShellButton(
    WebShellSeleniumMixin, StaticLiveServerTestCase
):
    """Keep this separate from browser tests that open a shell in setUp."""

    retry_max = 0

    def setUp(self):
        self._create_admin(username=self.admin_username, password=self.admin_password)
        self.device = self._create_device(
            organization=self._get_org(), management_ip="192.0.2.1"
        )
        self._create_device_connection(
            device=self.device,
            update_strategy=connection_settings.CONFIG_UPDATE_MAPPING[
                "netjsonconfig.OpenWrt"
            ],
        )
        self.login()

    def test_clicking_button_starts_shell_in_new_tab(self):
        self.open(reverse("admin:config_device_changelist"))
        self.assertIn("webshell/js/changelist.js", self.web_driver.page_source)
        submit_form = self.web_driver.find_element(
            By.CSS_SELECTOR, "body > form[hidden]"
        )
        button = self.find_element(By.CSS_SELECTOR, "button.webshell-changelist-button")
        dimensions = self.web_driver.execute_script(
            "return [arguments[0].getBoundingClientRect().width, "
            "arguments[0].getBoundingClientRect().height];",
            button,
        )
        self.assertEqual(dimensions, [24, 24])
        self.assertIn("toggle-btn", button.get_attribute("class"))
        self.assertEqual(button.get_attribute("type"), "button")
        self.assertEqual(button.get_attribute("aria-label"), "Open Web Shell")
        self.assertEqual(
            button.get_attribute("data-webshell-url"),
            reverse("admin:config_device_open_terminal", args=[self.device.pk]),
        )
        self.assertNotEqual(button.get_attribute("data-csrf-token"), "")
        glyph = button.find_element(By.CSS_SELECTOR, ".webshell-changelist-glyph")
        self.assertEqual(
            self.web_driver.execute_script(
                "return getComputedStyle(arguments[0]).backgroundColor;", glyph
            ),
            "rgb(119, 119, 119)",
        )
        ActionChains(self.web_driver).move_to_element(button).perform()
        self.assertEqual(
            self.web_driver.execute_script(
                "return getComputedStyle(arguments[0]).backgroundColor;", glyph
            ),
            "rgb(223, 93, 67)",
        )
        ActionChains(self.web_driver).move_to_element(
            self.web_driver.find_element(By.ID, "header")
        ).perform()
        self.web_driver.execute_script("arguments[0].focus();", button)
        self.assertEqual(
            self.web_driver.execute_script(
                "return getComputedStyle(arguments[0]).backgroundColor;", glyph
            ),
            "rgb(223, 93, 67)",
        )
        ip_cell = button.find_element(By.XPATH, "../..")
        self.assertEqual(ip_cell.tag_name, "td")
        self.assertIn("field-ip", ip_cell.get_attribute("class"))
        self.assertIn("192.0.2.1", ip_cell.text)

        original_window = self.web_driver.current_window_handle
        self.addCleanup(self._close_shell, original_window)
        button.click()
        terminal_url = reverse(
            "admin:config_device_open_terminal", args=[self.device.pk]
        )
        self.assertEqual(
            submit_form.get_attribute("action"),
            f"{self.live_server_url}{terminal_url}",
        )
        WebDriverWait(self.web_driver, 5).until(EC.number_of_windows_to_be(2))
        shell_window = next(
            handle
            for handle in self.web_driver.window_handles
            if handle != original_window
        )
        self.web_driver.switch_to.window(shell_window)
        self.wait_for_presence(By.ID, "status", timeout=5)
        console = self.find_element(By.ID, "webshell-console")
        self.assertEqual(console.get_attribute("data-autostart"), "true")

    def test_device_without_connection_hides_list_button_and_explains_disabled_action(
        self,
    ):
        DeviceConnection.objects.filter(device=self.device).delete()
        self.open(reverse("admin:config_device_changelist"))
        self.assertEqual(
            self.web_driver.find_elements(
                By.CSS_SELECTOR, "button.webshell-changelist-button"
            ),
            [],
        )
        self.open(reverse("admin:config_device_change", args=[self.device.pk]))
        action_container = self.find_element(By.CSS_SELECTOR, ".webshell-change-action")
        self.assertEqual(action_container.value_of_css_property("margin-top"), "-2px")
        action = self.find_element(
            By.CSS_SELECTOR, 'button[aria-label^="Open Web Shell. Add SSH credentials"]'
        )
        self.assertEqual(action.is_enabled(), False)
        self.assertEqual(action.get_attribute("textContent"), "Open Web Shell")
        self.assertEqual(
            action.get_attribute("title"),
            "Add SSH credentials to this device and enable the connection.",
        )
        self.assertEqual(
            action.find_element(By.XPATH, "..").get_attribute("title"),
            "Add SSH credentials to this device and enable the connection.",
        )
