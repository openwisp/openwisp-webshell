/* One terminal per tab. Acknowledge output only after xterm has parsed it. */
"use strict";
const viewport = document.getElementById("terminal");
const status = document.getElementById("status");
const stateLabel = document.getElementById("connection-state");
const placeholder = document.getElementById("terminal-placeholder");
const placeholderMessage = document.getElementById("placeholder-message");
const loader = document.getElementById("terminal-loader");
const placeholderIcon = document.getElementById("terminal-placeholder-icon");
const disconnect = document.getElementById("disconnect");
const disconnectDialog = document.getElementById("disconnect-dialog");
const relaunch = document.getElementById("relaunch");
const consolePanel = document.getElementById("webshell-console");
const searchToggle = document.getElementById("search-toggle");
const searchPanel = document.getElementById("search-panel");
const searchInput = document.getElementById("search-input");
const searchResult = document.getElementById("search-result");
const settingsToggle = document.getElementById("settings-toggle");
const settingsPanel = document.getElementById("settings-panel");
const fontSize = document.getElementById("font-size");
const cursorStyle = document.getElementById("cursor-style");
const colorScheme = document.getElementById("color-scheme");
const fullscreen = document.getElementById("fullscreen-toggle");
const controlsMessage = document.getElementById("controls-message");
const scheme = location.protocol === "https:" ? "wss:" : "ws:";
const encoder = new TextEncoder();
const output = status.dataset;
let terminal;
let fit;
let search;
let socket;
let state;
let lastSize;
let hasOutput = false;
let userDisconnected = false;
// xterm limits highlighted search results to this many matches.
const searchHighlightLimit = 1000;
let slowTimer;

function show(nextState, message, failed = false) {
  const wasConnected = state === "ready" || state === "closing";
  const label = failed ? (wasConnected ? "interrupted" : "failed") : nextState;
  state = nextState;
  if (state !== "connecting") clearTimeout(slowTimer);
  if (state !== "ready" && disconnectDialog.open) disconnectDialog.close();
  stateLabel.dataset.state = failed ? "error" : state;
  stateLabel.textContent = stateLabel.dataset[label];
  status.dataset.state = failed ? "error" : state;
  status.className = failed ? "error" : "";
  status.textContent = message;
  if (state === "ended") {
    if (hasOutput && !userDisconnected)
      status.textContent += ` ${output.outputPreserved}`;
    status.textContent += ` ${output.newSession}`;
  }
  status.hidden = state === "ready";
  placeholder.hidden = !userDisconnected && (state === "ready" || hasOutput);
  loader.hidden = state !== "connecting";
  placeholderIcon.hidden = state === "connecting";
  viewport.inert = userDisconnected;
  searchToggle.disabled = userDisconnected;
  placeholderMessage.textContent = userDisconnected
    ? state === "closing"
      ? output.disconnecting
      : placeholder.dataset.disconnected
    : state === "connecting"
      ? placeholder.dataset.connecting
      : placeholder.dataset.empty;
  terminal.options.disableStdin = state !== "ready";
  disconnect.disabled = state === "closing" || state === "ended";
  disconnect.hidden = state === "idle" || state === "ended";
  disconnect.textContent = state === "connecting" ? output.cancel : output.disconnect;
  relaunch.hidden = state !== "idle" && state !== "ended";
  relaunch.textContent =
    state === "idle"
      ? relaunch.dataset.startSession
      : label === "failed"
        ? relaunch.dataset.retry
        : relaunch.dataset.connect;
}

function send(peer, message) {
  if (peer.readyState === WebSocket.OPEN) peer.send(JSON.stringify(message));
}

function resize() {
  const size = fit.proposeDimensions();
  if (!size) return;
  const cols = Math.max(1, Math.min(500, size.cols));
  const rows = Math.max(1, Math.min(200, size.rows));
  const key = `${cols},${rows}`;
  if (terminal.cols !== cols || terminal.rows !== rows) terminal.resize(cols, rows);
  if (state === "ready" && key !== lastSize) {
    send(socket, { type: "resize", cols, rows });
    lastSize = key;
  }
}

function writeInput(data) {
  if (state !== "ready" || socket.readyState !== WebSocket.OPEN) return;
  if (!data) return;
  if (data.length > 32768 || encoder.encode(data).byteLength > 32768) {
    status.textContent = output.inputLimit;
    status.dataset.state = "warning";
    status.className = "warning";
    status.hidden = false;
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
  if (socket.bufferedAmount + size > 65536) {
    status.textContent = output.inputLimit;
    status.dataset.state = "warning";
    status.className = "warning";
    status.hidden = false;
    return;
  }
  frames.forEach((frame) => socket.send(frame));
  status.textContent = output.ready;
  status.hidden = true;
}

function prepareTerminal() {
  const previous = terminal;
  if (previous) previous.dispose();
  terminal = new Terminal({
    // Search decorations require xterm's proposed decoration API.
    allowProposedApi: true,
    cursorBlink: true,
    scrollback: 2000,
    disableStdin: true,
    fontSize: Number(fontSize.querySelector(":checked").value),
    cursorStyle: cursorStyle.querySelector(":checked").value,
    theme: terminalTheme(),
  });
  fit = new FitAddon.FitAddon();
  search = new SearchAddon.SearchAddon({ highlightLimit: searchHighlightLimit });
  terminal.loadAddon(fit);
  terminal.loadAddon(search);
  search.onDidChangeResults(({ resultIndex, resultCount }) => {
    if (!searchInput.value) return;
    if (!resultCount) {
      searchResult.textContent = searchResult.dataset.noMatches;
    } else if (resultIndex < 0) {
      const label =
        resultCount >= searchHighlightLimit
          ? searchResult.dataset.matchesLimit
          : searchResult.dataset.matches;
      searchResult.textContent = label.replace("{total}", resultCount);
    } else {
      const label =
        resultCount >= searchHighlightLimit
          ? searchResult.dataset.matchLimit
          : searchResult.dataset.matchCount;
      searchResult.textContent = label
        .replace("{current}", resultIndex + 1)
        .replace("{total}", resultCount);
    }
  });
  searchInput.value = "";
  searchResult.textContent = "";
  terminal.open(viewport);
  terminal.onData(writeInput);
  hasOutput = false;
  userDisconnected = false;
  lastSize = undefined;
}

function start() {
  prepareTerminal();
  show("connecting", output.connecting);
  const peer = new WebSocket(
    `${scheme}//${location.host}/ws/webshell/${viewport.dataset.deviceId}/`,
  );
  socket = peer;
  // Show progress before the server's 30-second SSH setup timeout.
  slowTimer = setTimeout(() => {
    if (peer !== socket || state !== "connecting") return;
    stateLabel.textContent = stateLabel.dataset.slow;
    stateLabel.dataset.state = "slow";
    status.dataset.state = "slow";
    status.className = "warning";
    status.textContent = output.slow;
  }, 10000);
  peer.binaryType = "arraybuffer";
  const errors = {
    busy: output.busy,
    setup_timeout: output.timeout,
    stalled: output.stalled,
    device_lost: output.deviceLost,
    input_full: output.inputFull,
    no_connection: output.noConnection,
    authentication: output.authentication,
    host_key: output.hostKey,
  };
  peer.onmessage = (event) => {
    if (peer !== socket || state === "ended") return;
    if (event.data instanceof ArrayBuffer) {
      hasOutput = true;
      if (!userDisconnected) placeholder.hidden = true;
      terminal.write(new Uint8Array(event.data), () => {
        send(peer, { type: "ack", bytes: event.data.byteLength });
      });
      return;
    }
    const message = JSON.parse(event.data);
    if (message.status === "ready" && state === "connecting") {
      show("ready", output.ready);
      resize();
      if (searchPanel.hidden && settingsPanel.hidden) terminal.focus();
    } else if (message.status === "closed" || message.status === "cancelled") {
      show("ended", output[message.status]);
    } else if (message.status === "error") {
      show("ended", errors[message.reason] || output.failed, true);
    }
  };
  peer.onclose = (event) => {
    if (peer === socket && state !== "ended") {
      show("ended", event.code === 4400 ? output.failed : output.socketLost, true);
    }
  };
}

function terminalTheme() {
  if (colorScheme.value === "light") {
    return { background: "#ffffff", foreground: "#000000", cursor: "#000000" };
  }
  return {};
}

function togglePanel(panel, button, open) {
  panel.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
}

function find(direction, incremental = false) {
  const term = searchInput.value;
  if (!term) {
    search.clearDecorations();
    terminal.clearSelection();
    searchResult.textContent = "";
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
  if (!found) searchResult.textContent = searchResult.dataset.noMatches;
}

function closeSearch() {
  togglePanel(searchPanel, searchToggle, false);
  search.clearDecorations();
  terminal.clearSelection();
  searchResult.textContent = "";
  terminal.focus();
}

searchToggle.addEventListener("click", () => {
  if (!searchPanel.hidden) {
    closeSearch();
    return;
  }
  togglePanel(searchPanel, searchToggle, true);
  searchInput.focus();
});
searchInput.addEventListener("input", () => find("next", true));
searchInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    find(event.shiftKey ? "previous" : "next");
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeSearch();
  }
});
document
  .getElementById("search-previous")
  .addEventListener("click", () => find("previous"));
document.getElementById("search-next").addEventListener("click", () => find("next"));
document.getElementById("search-close").addEventListener("click", closeSearch);
settingsToggle.addEventListener("click", () => {
  togglePanel(settingsPanel, settingsToggle, settingsPanel.hidden);
});
fontSize.addEventListener("change", () => {
  terminal.options.fontSize = Number(fontSize.querySelector(":checked").value);
  resize();
});
cursorStyle.addEventListener("change", () => {
  terminal.options.cursorStyle = cursorStyle.querySelector(":checked").value;
});
function applyColorScheme() {
  terminal.options.theme = terminalTheme();
  consolePanel.dataset.scheme = colorScheme.value;
  // The unused space below xterm must match its current background.
  viewport.style.backgroundColor = terminal.options.theme.background || "";
}
colorScheme.addEventListener("change", applyColorScheme);
document.getElementById("settings-reset").addEventListener("click", () => {
  fontSize.querySelector('[value="14"]').checked = true;
  cursorStyle.querySelector('[value="block"]').checked = true;
  colorScheme.value = "dark";
  terminal.options.fontSize = 14;
  terminal.options.cursorStyle = "block";
  applyColorScheme();
  resize();
});
fullscreen.hidden = !document.fullscreenEnabled;
fullscreen.addEventListener("click", async () => {
  controlsMessage.textContent = "";
  try {
    if (document.fullscreenElement === consolePanel) {
      await document.exitFullscreen();
    } else {
      await consolePanel.requestFullscreen();
    }
  } catch {
    controlsMessage.textContent = fullscreen.dataset.error;
  }
});
document.addEventListener("fullscreenchange", () => {
  const active = document.fullscreenElement === consolePanel;
  document.getElementById("fullscreen-label").textContent = active
    ? fullscreen.dataset.exit
    : fullscreen.dataset.enter;
  fullscreen.title = active ? fullscreen.dataset.exit : fullscreen.dataset.enter;
  fullscreen.setAttribute("aria-pressed", String(active));
  resize();
});

disconnect.addEventListener("click", () => {
  if (state === "connecting") {
    show("ended", output.cancelled);
    socket.close();
  } else if (state === "ready") {
    disconnectDialog.showModal();
  }
});
document.getElementById("disconnect-cancel").addEventListener("click", () => {
  disconnectDialog.close();
});
document.getElementById("disconnect-confirm").addEventListener("click", () => {
  disconnectDialog.close();
  if (state !== "ready") return;
  if (!searchPanel.hidden) closeSearch();
  userDisconnected = true;
  show("closing", output.disconnecting);
  send(socket, { type: "disconnect" });
});
relaunch.addEventListener("click", start);
window.addEventListener("pagehide", () => socket?.close());
if (consolePanel.dataset.autostart === "true") {
  start();
} else {
  prepareTerminal();
  show("idle", output.idle);
}
new ResizeObserver(resize).observe(viewport);
