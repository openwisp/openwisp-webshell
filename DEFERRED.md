# Deferred work

## Terminal appearance

The terminal currently uses xterm.js's default dark theme. Revisit its colors, font, and scrollbar to make the terminal easier to read and bring it closer to the Web Shell mockups. Prefer existing OpenWISP styles where they apply; the mockups are a reference for usability, not a separate design system.

## Controller API for SSH candidates and the probed destination

Two CodeRabbit comments ask Controller to own more of the SSH selection logic
that Web Shell currently does itself: a public candidate operation for the
device list button, and a public operation that returns the destination the
Controller probe actually reached, instead of reading it from the probe
connection's transport in `openwisp_webshell/ssh.py`.

- https://github.com/openwisp/openwisp-webshell/pull/2#discussion_r4864402692
- https://github.com/openwisp/openwisp-webshell/pull/2#discussion_r4864402705

This is deferred because it needs new public API and invariant tests in
`openwisp-controller`, in a separate change. The current Web Shell code keeps
the duplication small and narrow: one `Exists` annotation for the button, and
the probed destination read immediately after Controller's own probe. Revisit
if Controller adds these operations, or if its candidate filters or connector
internals change in a way that makes the local queries wrong.

## SSH probe execution lane

A CodeRabbit comment asks for the blocking Controller probe to run on an
executor isolated from the shared authentication executor, so a stalled probe
cannot delay other WebSocket handshakes.

- https://github.com/openwisp/openwisp-webshell/pull/2#discussion_r4870019553

This is deferred because commit `0c875b5` deliberately replaced the previous
custom two-worker thread pool and probe semaphore with Channels'
`database_sync_to_async` adapter. That removed a per-process session cap and
`ProbeBusy` handling that had no agreed capacity policy behind them. The known
trade-off is that probes serialize on the Channels database lane, so a slow
probe can delay another session's setup. Revisit together with the open
capacity items in issue #1 (session and connection limits, including across
workers), where an executor size or queue policy can be chosen on purpose
instead of restoring the old arbitrary limits. The related older comments
about probe slots and `ProbeBusy` describe the removed implementation and no
longer apply to the current code.
