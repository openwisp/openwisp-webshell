**Web Shell broadly follows the shape of an OpenWISP module, but it is not yet as mature or as consistently integrated as Firmware Upgrader.** The largest gaps are in browser-test execution, some test setup, and integration with Controller's admin template and connection API.
The comparison is against the local `openwisp-firmware-upgrader` checkout at commit `560dbfd`. A difference from that module is not automatically a convention breach: Firmware Upgrader is a mature, model-heavy application, while Web Shell is an early-stage interactive terminal.

## Findings

### 1. Browser tests are excluded from Web Shell CI

**Evidence:** Web Shell's [`runtests`](runtests#L5) excludes `selenium_tests`, and [CI](.github/workflows/ci.yml#L86) runs that wrapper without a separate Selenium step. Firmware Upgrader's `runtests` runs browser tests as part of its full CI suite.
This matters because much of Web Shell's behavior is browser-facing. The existing Selenium suite covers the terminal controls, but CI does not exercise it. There is also a visible stale expectation: [`test_selenium.py:257`](openwisp_webshell/tests/test_selenium.py#L257) expects a different slow-connection message from the one supplied by [`terminal.html:90`](openwisp_webshell/templates/webshell/terminal.html#L90).
**Alignment:** Add a browser-test CI path and correct stale expectations. Web Shell uses Chrome in its Selenium class, so the runner needs a compatible browser and driver. The current Selenium tests also simulate some WebSocket events because their WSGI live server cannot serve the terminal socket. That is useful UI coverage, but it is not an end-to-end browser-to-SSH test.

### 2. Some tests bypass the project's required permission helpers

**Evidence:** [`test_authorization.py:59`](openwisp_webshell/tests/test_authorization.py#L59) and `:73` create users and assign `change_device` directly. The repository's `AGENTS.md` requires `_create_operator()` or `_create_administrator()` for permission-controlled behavior, unless a test explains why default groups cannot be used.
**Alignment:** Use the existing role helpers for normal allowed and denied cases. Keep direct permission manipulation only where the test specifically needs an unusual permission state, with the required explanation. This is a straightforward convention correction, subject to verifying the default groups and the intended scenarios.

### 3. Web Shell copies part of Controller's device template

**Evidence:** [`openwisp_webshell/templates/admin/config/device/change_form.html`](openwisp_webshell/templates/admin/config/device/change_form.html#L11) reproduces Controller's deactivation message and activation form. The corresponding Controller template contains the same blocks.
This override is needed to add the Web Shell action in the current arrangement, but copying Controller's blocks creates a maintenance risk: a Controller change can be missed in Web Shell. It also relies on Web Shell preceding Controller in `INSTALLED_APPS`, as documented in [`installation.rst`](docs/developer/installation.rst#L73).
**Alignment:** Prefer a Controller-owned extension point or another supported way to add the action without replacing the device-specific template. The blocker is finding or adding an extension point that preserves Controller's existing template behavior and works with other modules that customize the same page. I would not simply remove the copied blocks without resolving that integration.

### 4. The WebSocket integration differs from the usual composable route pattern

**Evidence:** Firmware Upgrader exposes `get_routes()` in `openwisp_firmware_upgrader/routing.py`, and its test project combines those routes with Controller's. Web Shell instead exposes a middleware-wrapped `terminal_application()` in [`channels/routing.py`](openwisp_webshell/channels/routing.py#L40), mounted under a prefix in [`tests/openwisp2/routing.py`](tests/openwisp2/routing.py#L14). The browser hard-codes that prefix in [`terminal.js:185`](openwisp_webshell/static/webshell/terminal.js#L185).
**Alignment:** Consider a route interface and URL configuration that are easier to compose with other OpenWISP modules. The fixed path is a real integration constraint if a deployment mounts Web Shell elsewhere.
**What prevents a direct copy:** Web Shell's wrapper also applies its per-process session limit, authentication and origin validation. Any change to match `get_routes()` must preserve those boundaries and avoid accidentally applying incompatible or duplicated middleware. Firmware Upgrader also uses fixed WebSocket paths, so the hard-coded path is not unique to Web Shell.

### 5. The disconnect dialog differs visually from the existing OpenWISP pattern

**Evidence:** Web Shell uses a native `<dialog>` in [`terminal.html:78`](openwisp_webshell/templates/webshell/terminal.html#L78) with its own CSS. Firmware Upgrader's cancellation dialog uses the `ow-overlay` and `ow-dialog-*` styling pattern in `static/firmware-upgrader/js/upgrade-progress.js`.
**Alignment:** The terminal dialog can be brought closer to the existing OpenWISP appearance. Before replacing the native dialog, compare keyboard focus, Escape handling and screen-reader behavior. Matching the visual convention does not necessarily require discarding native dialog semantics.

### 6. Test configuration has apparent stale assertions

The checked-in values do not match in two places:
[`test_settings.py:35`](openwisp_webshell/tests/test_settings.py#L35) expects Redis database `/3`, while [`tests/openwisp2/settings.py:119`](tests/openwisp2/settings.py#L119) configures `/7`.
[`test_settings.py:83`](openwisp_webshell/tests/test_settings.py#L83) expects `openwisp-webshell-tests.db`, while [`settings.py:27`](tests/openwisp2/settings.py#L27) specifies `openwisp-webshell-test.db`.
Local settings may override defaults, but the checked-in test and defaults are inconsistent. These are not stylistic differences from Firmware Upgrader. They are evidence that the Web Shell test setup needs reconciliation before relying on its suite.

## Where Web Shell already follows the conventions

**Project structure:** Both have a Django app package, `tests/openwisp2/` integration project, package tests, developer and user documentation, migrations directory, `setup.py`, and OpenWISP QA tooling. Web Shell does not need Firmware Upgrader's models, REST API, tasks, or sample apps merely to look similar.
**Admin and translations:** The terminal extends the Django admin layout, uses named HTTP URLs, and marks visible template strings for translation.
**Frontend styling:** Web Shell uses OpenWISP and Django theme variables, admin message classes, buttons, and the OpenWISP loader. Its CSS is namespaced around the terminal. Firmware Upgrader likewise combines shared theme variables with feature-specific CSS.
**Frontend implementation:** Both use plain JavaScript and project static assets. Firmware Upgrader uses Django's jQuery in much of its UI, while Web Shell uses browser APIs directly. I found no reason to introduce jQuery solely for similarity.
**Authorization:** Web Shell checks device access at both HTTP and WebSocket boundaries, including active-user, staff, permission and organization checks. That is consistent with the security goals, though the test setup needs the correction above.
**Testing tools:** Web Shell has focused Django, WebSocket, JavaScript, package-asset and Selenium tests. The main gap is making the relevant checks reliable and routinely executed, not a lack of test categories.

## Differences worth keeping

**A live SSH PTY is not a firmware progress feed.** Firmware Upgrader can reconnect to a WebSocket and request the current state of a persisted operation. Web Shell's socket owns an interactive session. Automatically reconnecting or replaying input could repeat a command, so copying Firmware Upgrader's reconnect behavior would be unsafe.
**AsyncSSH, flow control and session limits are terminal-specific.** The bounded input queue, output acknowledgements, setup timeouts and cleanup in [`consumers.py`](openwisp_webshell/channels/consumers.py) address a long-lived bidirectional byte stream. Firmware Upgrader's progress consumers solve a different problem.
**Yarn and asset packaging have a specific purpose.** Web Shell packages xterm.js and its addons with Python distributions. Firmware Upgrader does not need the same terminal dependency pipeline. Removing it solely for structural similarity would make releases less reliable.
**The production host-identity blocker remains separate from conventions.** Controller's preliminary probe currently accepts unknown host keys. Web Shell's later AsyncSSH host-key check cannot protect credentials sent during that probe. Alignment with another module does not resolve this; an approved Controller enrollment and probe policy is needed before production use.

## Recommended order

Reconcile the stale test expectations and permission-helper usage.
Run and add Selenium coverage to CI, while retaining focused JavaScript tests.
Investigate a Controller-supported device-action extension point.
Make WebSocket routing easier to integrate without weakening its security and resource limits.
Align the disconnect dialog's appearance while preserving accessible native behavior.
This was a **read-only comparison**, not a visual browser audit or a test run. The previously observed local QA blocker remains: the available environment lacks the required `openwisp_utils` QA components. Also, `docs/developer/installation.rst` omits `python tests/test_package_assets.py`, which is present in `.github/workflows/ci.yml`; I have left that existing documentation difference unchanged.
