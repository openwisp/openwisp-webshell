/* One terminal per tab. Acknowledge output only after xterm has parsed it. */
"use strict";

django.jQuery(function ($) {
  const $viewport = $("#terminal");
  const $status = $("#status");
  const $stateLabel = $("#connection-state");
  const $placeholder = $("#terminal-placeholder");
  const $placeholderMessage = $("#placeholder-message");
  const $loader = $("#terminal-loader");
  const $placeholderIcon = $("#terminal-placeholder-icon");
  const $disconnect = $("#disconnect");
  const $disconnectDialog = $("#disconnect-dialog");
  const $relaunch = $("#relaunch");
  const $consolePanel = $("#webshell-console");
  const $searchToggle = $("#search-toggle");
  const $searchPanel = $("#search-panel");
  const $searchInput = $("#search-input");
  const $searchResult = $("#search-result");
  const $preferencesToggle = $("#preferences-toggle");
  const $preferencesPanel = $("#preferences-panel");
  const $fontSize = $("#font-size");
  const $cursorStyle = $("#cursor-style");
  const $colorScheme = $("#color-scheme");
  const $fullscreen = $("#fullscreen-toggle");
  const $controlsMessage = $("#controls-message");
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const encoder = new TextEncoder();
  const output = $status.data();
  const errors = {
    setup_timeout: output.timeout,
    stalled: output.stalled,
    device_lost: output.deviceLost,
    input_full: output.inputFull,
    no_connection: output.noConnection,
    authentication: output.authentication,
    host_key: output.hostKey,
    authorization_denied: output.accessDenied,
    authorization_revoked: output.accessRevoked,
    authorization_unavailable: output.authorizationUnavailable,
  };
  const searchHighlightLimit = 1000;
  let terminal;
  let fit;
  let search;
  let socket;
  let state;
  let lastSize;
  let hasOutput = false;
  let copiedText = "";
  let selectingSearch = false;
  let sessionClosed = false;
  let accessRevoked = false;
  let slowTimer;

  // Session presentation
  function updateConnectionState(nextState, message, failed = false) {
    const wasConnected = state === "ready" || state === "closing";
    let label = nextState;
    if (accessRevoked) label = "revoked";
    else if (failed) label = wasConnected ? "interrupted" : "failed";
    state = nextState;
    if (state !== "connecting") clearTimeout(slowTimer);
    if (state !== "ready" && $disconnectDialog.prop("open")) {
      $disconnectDialog[0].close();
    }
    // CSS reads these attributes; jQuery's data cache would not update them.
    $stateLabel
      .attr("data-state", failed ? "error" : state)
      .text($stateLabel.data(label));
    if (state === "ended" && !accessRevoked) {
      if (hasOutput && !sessionClosed) message += ` ${output.outputPreserved}`;
      message += ` ${output.newSession}`;
    }
    $status
      .attr("data-state", failed ? "error" : state)
      .attr("class", failed ? "error" : "")
      .text(message)
      .prop("hidden", state === "ready");
    terminal.options.disableStdin = state !== "ready";
    updatePlaceholder();
    updateSessionControls(label);
  }

  // Show connection progress or an empty-session message over the terminal.
  // Keep output readable after a failure, but block it after the session closes.
  function updatePlaceholder() {
    let message = $placeholder.data("empty");
    if (sessionClosed) {
      message =
        state === "closing" ? output.disconnecting : $placeholder.data("disconnected");
    } else if (state === "connecting") {
      message = $placeholder.data("connecting");
    }
    $placeholder.prop(
      "hidden",
      !sessionClosed && (state === "ready" || hasOutput || accessRevoked),
    );
    $loader.prop("hidden", state !== "connecting");
    $placeholderIcon.prop("hidden", state === "connecting");
    $placeholderMessage.text(message);
    $viewport.prop("inert", sessionClosed);
  }

  // Offer only the actions that make sense for the current connection state:
  // cancel setup, disconnect a live session, or start a new one after it ends.
  function updateSessionControls(label) {
    $searchToggle.prop("disabled", sessionClosed);
    $disconnect
      .prop("disabled", state === "closing" || state === "ended")
      .prop("hidden", state === "idle" || state === "ended")
      .text(state === "connecting" ? output.cancel : output.disconnect);
    let action = $relaunch.data("connect");
    if (state === "idle") action = $relaunch.data("startSession");
    else if (label === "failed") action = $relaunch.data("retry");
    $relaunch
      .prop("hidden", state !== "idle" && state !== "ended")
      .prop("disabled", accessRevoked)
      .text(action);
  }

  function showSlowConnection(peer) {
    if (peer !== socket || state !== "connecting") return;
    $stateLabel.text($stateLabel.data("slow")).attr("data-state", "slow");
    $status.attr("data-state", "slow").attr("class", "warning").text(output.slow);
  }

  function showInputLimit() {
    $status
      .text(output.inputLimit)
      .attr("data-state", "warning")
      .attr("class", "warning")
      .prop("hidden", false);
  }

  // Terminal lifecycle and transport
  function sendSocketMessage(peer, message) {
    if (peer.readyState === WebSocket.OPEN) peer.send(JSON.stringify(message));
  }

  function syncTerminalSize() {
    const size = fit.proposeDimensions();
    if (!size) return;
    const cols = Math.max(1, Math.min(500, size.cols));
    const rows = Math.max(1, Math.min(200, size.rows));
    const key = `${cols},${rows}`;
    if (terminal.cols !== cols || terminal.rows !== rows) terminal.resize(cols, rows);
    if (state === "ready" && key !== lastSize) {
      sendSocketMessage(socket, { type: "resize", cols, rows });
      lastSize = key;
    }
  }

  function forwardTerminalInput(data) {
    if (state !== "ready" || socket.readyState !== WebSocket.OPEN) return;
    if (!data) return;
    if (data.length > 32768 || encoder.encode(data).byteLength > 32768) {
      showInputLimit();
      return;
    }
    const frames = [];
    let chunk = "";
    // Keep each Unicode character intact, including across chunk boundaries.
    for (const character of data) {
      if (chunk.length + character.length > 4096) {
        frames.push(JSON.stringify({ type: "input", data: chunk }));
        chunk = "";
      }
      chunk += character;
    }
    if (chunk) frames.push(JSON.stringify({ type: "input", data: chunk }));
    const size = frames.reduce(
      (bytes, frame) => bytes + encoder.encode(frame).byteLength,
      0,
    );
    // Reject the whole paste before sending, including JSON framing overhead.
    if (socket.bufferedAmount + size > 65536) {
      showInputLimit();
      return;
    }
    frames.forEach((frame) => socket.send(frame));
    $status.text(output.ready).prop("hidden", true);
  }

  // Attach the toast to the console so it remains visible in fullscreen.
  function showCopyToast(success) {
    $(".webshell-toast").remove();
    const $toast = $('<div class="webshell-toast" role="status"></div>');
    const $message = $('<div class="webshell-toast-message"></div>');
    const $progress = $('<div class="webshell-toast-progress"></div>');
    if (success) {
      $message.append('<span class="webshell-toast-icon" aria-hidden="true"></span>');
    }
    $message.append(
      document.createTextNode($consolePanel.data(success ? "copied" : "copyFailed")),
    );
    $toast.append($message, $progress).appendTo($consolePanel);
    setTimeout(() => {
      $toast.css("opacity", "1");
    }, 10);
    setTimeout(() => {
      $progress.css("width", "0%");
    }, 10);
    setTimeout(() => {
      $toast.css("opacity", "0");
      setTimeout(() => $toast.remove(), 500);
    }, 3000);
    $toast.on("click", () => $toast.remove());
  }

  // Copy on selection because browsers may reserve Ctrl+Shift+C.
  // Leave Ctrl+C and Ctrl+Shift+V to xterm.
  function copySelection() {
    if (selectingSearch) return;
    if (!terminal.hasSelection() || document.activeElement !== terminal.textarea) {
      copiedText = "";
      return;
    }
    const text = terminal.getSelection();
    // Selection changes fire repeatedly while dragging over the same text.
    if (!text || text === copiedText) return;
    copiedText = text;
    if (navigator.clipboard?.writeText) {
      // Only confirm once the clipboard has accepted the text.
      navigator.clipboard
        .writeText(text)
        .then(() => showCopyToast(true))
        .catch(() => showCopyToast(false));
    } else {
      // Fallback where the async clipboard API is unavailable (for
      // example, a non-secure origin). Restore terminal focus afterwards.
      const $textarea = $("<textarea>")
        .val(text)
        .css({ position: "fixed", opacity: 0 })
        .appendTo($consolePanel);
      $textarea[0].select();
      const copied = document.execCommand("copy");
      $textarea.remove();
      terminal.focus();
      showCopyToast(copied);
    }
  }

  /**
   * Create an empty terminal so output from separate SSH sessions is not mixed.
   * Dispose the previous terminal and clear search and session state, while
   * keeping the user's font, cursor and color choices.
   */
  function prepareTerminal() {
    if (terminal) terminal.dispose();
    terminal = new Terminal({
      // Search decorations require xterm's proposed decoration API.
      allowProposedApi: true,
      cursorBlink: true,
      scrollback: 2000,
      disableStdin: true,
      fontSize: Number($fontSize.find(":checked").val()),
      cursorStyle: $cursorStyle.find(":checked").val(),
      theme: terminalTheme(),
    });
    fit = new FitAddon.FitAddon();
    search = new SearchAddon.SearchAddon({ highlightLimit: searchHighlightLimit });
    // The addon also selects matches when output refreshes, even if the terminal
    // has focus. Do not copy those selections over the user's clipboard.
    ["findNext", "findPrevious"].forEach((method) => {
      const find = search[method].bind(search);
      search[method] = (...args) => {
        selectingSearch = true;
        try {
          return find(...args);
        } finally {
          selectingSearch = false;
        }
      };
    });
    terminal.loadAddon(fit);
    terminal.loadAddon(search);
    search.onDidChangeResults(updateSearchResults);
    $searchInput.val("");
    $searchResult.text("");
    terminal.open($viewport[0]);
    terminal.onData(forwardTerminalInput);
    terminal.onSelectionChange(copySelection);
    hasOutput = false;
    copiedText = "";
    sessionClosed = false;
    lastSize = undefined;
  }

  function startSession() {
    if (accessRevoked) return;
    prepareTerminal();
    updateConnectionState("connecting", output.connecting);
    const peer = new WebSocket(
      `${scheme}//${location.host}/ws/webshell/${$viewport.data("deviceId")}/`,
    );
    socket = peer;
    // Show progress before the server's 30-second SSH setup timeout.
    slowTimer = setTimeout(() => showSlowConnection(peer), 10000);
    peer.binaryType = "arraybuffer";
    peer.onmessage = (event) => handleSocketMessage(peer, event.data);
    peer.onclose = (event) => {
      if (peer === socket && state !== "ended") {
        updateConnectionState(
          "ended",
          event.code === 4400 ? output.failed : output.socketLost,
          true,
        );
      }
    };
  }

  /**
   * Route terminal bytes to xterm and JSON status messages to the connection UI.
   * Ignore old sessions and acknowledge bytes only after xterm parses them, so
   * the server cannot send output faster than the browser can process it.
   */
  function handleSocketMessage(peer, data) {
    if (peer !== socket || state === "ended") return;
    if (data instanceof ArrayBuffer) {
      hasOutput = true;
      if (!sessionClosed) $placeholder.prop("hidden", true);
      terminal.write(new Uint8Array(data), () => {
        sendSocketMessage(peer, { type: "ack", bytes: data.byteLength });
      });
      return;
    }
    const message = JSON.parse(data);
    if (message.status === "ready" && state === "connecting") {
      updateConnectionState("ready", output.ready);
      syncTerminalSize();
      if ($searchPanel.prop("hidden") && $preferencesPanel.prop("hidden"))
        terminal.focus();
    } else if (message.status === "closed") {
      // A shell exit (for example Ctrl+D) ends the session like Disconnect.
      closeSession();
      updateConnectionState("ended", output.closed);
    } else if (message.status === "cancelled") {
      updateConnectionState("ended", output.cancelled);
    } else if (message.status === "error") {
      if (message.reason === "authorization_revoked") {
        accessRevoked = true;
        sessionClosed = false;
        // Hide the cursor without changing the saved output or terminal theme.
        terminal.write("\x1b[?25l");
      }
      updateConnectionState("ended", errors[message.reason] || output.failed, true);
    }
  }

  /**
   * Cancel connection setup immediately, or ask before ending a live session.
   * Confirmation protects commands that may still be running on the device.
   */
  function requestDisconnect() {
    if (state === "connecting") {
      updateConnectionState("ended", output.cancelled);
      socket.close();
    } else if (state === "ready") {
      $disconnectDialog[0].showModal();
    }
  }

  function closeSession() {
    if (!$searchPanel.prop("hidden")) closeSearch();
    sessionClosed = true;
  }

  function confirmDisconnect() {
    $disconnectDialog[0].close();
    if (state !== "ready") return;
    closeSession();
    updateConnectionState("closing", output.disconnecting);
    sendSocketMessage(socket, { type: "disconnect" });
  }

  // Search
  function togglePanel($panel, $button, open) {
    $panel.prop("hidden", !open);
    $button.attr("aria-expanded", String(open));
  }

  function updateSearchResults({ resultIndex, resultCount }) {
    if (!$searchInput.val()) return;
    if (!resultCount) {
      $searchResult.text($searchResult.data("noMatches"));
      return;
    }
    const limited = resultCount >= searchHighlightLimit;
    let label;
    if (resultIndex < 0) {
      label = $searchResult.data(limited ? "matchesLimit" : "matches");
    } else {
      label = $searchResult.data(limited ? "matchLimit" : "matchCount");
      label = label.replace("{current}", resultIndex + 1);
    }
    $searchResult.text(label.replace("{total}", resultCount));
  }

  function find(direction, incremental = false) {
    const term = $searchInput.val();
    if (!term) {
      search.clearDecorations();
      terminal.clearSelection();
      $searchResult.text("");
      return;
    }
    // The addon emits match counts only when decorations are enabled.
    const decorations = {
      matchBackground: "#665c00",
      activeMatchBackground: "#b38600",
      matchOverviewRuler: "#665c00",
      activeMatchColorOverviewRuler: "#b38600",
    };
    const found =
      direction === "previous"
        ? search.findPrevious(term, { decorations })
        : search.findNext(term, { incremental, decorations });
    if (!found) $searchResult.text($searchResult.data("noMatches"));
  }

  function closeSearch() {
    togglePanel($searchPanel, $searchToggle, false);
    search.clearDecorations();
    terminal.clearSelection();
    $searchResult.text("");
    terminal.focus();
  }

  function initSearch() {
    $searchToggle.on("click", () => {
      if (!$searchPanel.prop("hidden")) {
        closeSearch();
        return;
      }
      togglePanel($preferencesPanel, $preferencesToggle, false);
      togglePanel($searchPanel, $searchToggle, true);
      $searchInput.trigger("focus");
    });
    $searchInput.on("input", () => find("next", true));
    $searchInput.on("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        find(event.shiftKey ? "previous" : "next");
      } else if (event.key === "Escape") {
        event.preventDefault();
        closeSearch();
      }
    });
    $("#search-previous").on("click", () => find("previous"));
    $("#search-next").on("click", () => find("next"));
    $("#search-close").on("click", closeSearch);
  }

  // Preferences
  function terminalTheme() {
    if ($colorScheme.val() === "light") {
      return { background: "#ffffff", foreground: "#000000", cursor: "#000000" };
    }
    return {};
  }

  function applyColorScheme() {
    terminal.options.theme = terminalTheme();
    $consolePanel.attr("data-scheme", $colorScheme.val());
    // The unused space below xterm must match its current background.
    $viewport.css("background-color", terminal.options.theme.background || "");
  }

  function resetPreferences() {
    $fontSize.find('[value="14"]').prop("checked", true);
    $cursorStyle.find('[value="block"]').prop("checked", true);
    $colorScheme.val("dark");
    terminal.options.fontSize = 14;
    terminal.options.cursorStyle = "block";
    applyColorScheme();
    syncTerminalSize();
  }

  function closePreferences() {
    togglePanel($preferencesPanel, $preferencesToggle, false);
  }

  function initPreferences() {
    $preferencesToggle.on("click", () => {
      if ($preferencesPanel.prop("hidden") && !$searchPanel.prop("hidden"))
        closeSearch();
      togglePanel(
        $preferencesPanel,
        $preferencesToggle,
        $preferencesPanel.prop("hidden"),
      );
    });
    // Capture Escape before it reaches xterm, so dismissing the panel does
    // not forward the keypress to the SSH session.
    document.addEventListener(
      "keydown",
      (event) => {
        if (event.key !== "Escape" || $preferencesPanel.prop("hidden")) return;
        event.preventDefault();
        event.stopPropagation();
        closePreferences();
        terminal?.focus();
      },
      true,
    );
    // Clicks inside the terminal bubble here too, so they dismiss the
    // panel like any other click outside it.
    $(document).on("click", (event) => {
      if ($preferencesPanel.prop("hidden")) return;
      if (
        $preferencesPanel[0].contains(event.target) ||
        $preferencesToggle[0].contains(event.target)
      ) {
        return;
      }
      closePreferences();
    });
    $fontSize.on("change", () => {
      terminal.options.fontSize = Number($fontSize.find(":checked").val());
      syncTerminalSize();
    });
    $cursorStyle.on("change", () => {
      terminal.options.cursorStyle = $cursorStyle.find(":checked").val();
    });
    $colorScheme.on("change", applyColorScheme);
    $("#preferences-reset").on("click", resetPreferences);
  }

  // Fullscreen
  async function toggleFullscreen() {
    $controlsMessage.text("");
    try {
      if (document.fullscreenElement === $consolePanel[0]) {
        await document.exitFullscreen();
      } else {
        await $consolePanel[0].requestFullscreen();
      }
    } catch {
      $controlsMessage.text($fullscreen.data("error"));
    }
  }

  function updateFullscreen() {
    const active = document.fullscreenElement === $consolePanel[0];
    const label = $fullscreen.data(active ? "exit" : "enter");
    $("#fullscreen-label").text(label);
    $fullscreen.attr("title", label).attr("aria-pressed", String(active));
    syncTerminalSize();
  }

  function initFullscreen() {
    $fullscreen
      .prop("hidden", !document.fullscreenEnabled)
      .on("click", toggleFullscreen);
    $(document).on("fullscreenchange", updateFullscreen);
  }

  initSearch();
  initPreferences();
  initFullscreen();
  $disconnect.on("click", requestDisconnect);
  $("#disconnect-cancel").on("click", () => $disconnectDialog[0].close());
  $("#disconnect-confirm").on("click", confirmDisconnect);
  $relaunch.on("click", startSession);
  $(window).on("pagehide", () => socket?.close());
  if ($consolePanel.attr("data-autostart") === "true") {
    startSession();
  } else {
    prepareTerminal();
    updateConnectionState("idle", output.idle);
  }
  new ResizeObserver(syncTerminalSize).observe($viewport[0]);
});
