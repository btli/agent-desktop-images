---
name: chrome-devtools
description: Drive the signed-in Chrome profile on agent-desktop through scoped Chrome DevTools MCP pages, borrow messaging apps, and coordinate multi-agent CuaDriver input.
---

# Agent desktop

Use the registered chrome-devtools MCP on this host. Each client has its own
page IDs. Sessions share site data, account state and the X11 display.
Never launch a second profile, read credential files, attach directly to the
debugging port, or use another client's pages.

## Browser tasks

- Open background tabs with `new_page`. Use `new_window` for a separate
  visible window, then `navigate_page` on the returned blank page.
- Use `list_pages` to recover current IDs. Always pass the explicit `pageId`.
  Prefer `take_snapshot` and structured DOM actions. For canvas widgets use
  `take_screenshot` and `click_at`. JavaScript evaluation is available.
- Background browser tab calls run concurrently and are never blocked by native
  CuaDriver work.
- Keep temporary files under the workspace or /tmp. Avoid recording private
  account data. Ask the user to handle authentication challenges.
- Use `close_page` for individual temporary pages or `release_pages` at the
  end of a task. Preserve personal and messaging windows.

## Messaging

Call `claim_app` with one of `whatsapp`, `line`, `messenger`, `instagram`,
`muse`, `telegram`, `slack`, `messages` or `discord`. This opens the app
on demand or borrows its existing page. If busy, wait or do independent work.
Opening a conversation can mark it read. Check the recipient and any existing
draft before editing. Only send messages when authorized.
Use `release_app` with the same name when finished, including on failure.

## Native input (multi-agent CuaDriver)

For LINE, extension popups, file choosers and other native UI, use the
`cua-driver` MCP directly without locking out other agents:

- **Read-only observation** (`list_windows`, `list_apps`, `get_window_state`,
  `verify_state`, `zoom`) runs concurrently without `desktop_acquire`. If a
  window is covered by another window, `get_window_state` automatically raises
  and restacks it for the capture.
- **Window-targeted actions** (`click`, `type_text`, `press_key`, `hotkey`,
  `scroll`, `drag`, `set_value`, `invoke_menu`, `bring_to_front`,
  `set_window_frame`, window-scoped `run_steps`) automatically claim the target
  `window_id` and queue briefly per call when foreground focus is needed.
  Always pass explicit `pid` and `window_id` so multiple agents can work on
  separate windows (including separate Chrome windows of the same PID).
- For Chrome, LINE, GTK, Electron or LibreOffice windows on X11, prefer AT-SPI
  element actions when available and use `delivery_mode: "foreground"` when
  pixel or keyboard input requires focus — CuaDriver activates, injects, and
  restores focus atomically per call.
- Call `claim_window` (optionally with `tile: "auto" | "left" | "right"`) to
  reserve and position a window side-by-side up front, and `release_window`
  when finished (claims also expire after 30 seconds idle).
- **Exclusive lock (exception only):** Call `desktop_acquire` only when you
  genuinely need exclusive control of the whole desktop — desktop-wide
  coordinates (`target: {kind: "desktop"}`), open context/dropdown menu chains
  across calls, clipboard writes (`clipboard_write`), `run_script`, or native
  file choosers. Always call `desktop_release` immediately afterward (expires
  after 30 seconds idle).
- If paused (`Alt+Shift+F12`), let the human finish. Never override a human
  pause.

For a single fallback command, `desktop-ui windows` lists X11 window IDs,
`desktop-ui focus <id>` activates a window, and `desktop-ui screenshot --full <path>`
captures the shared display. Each command queues on the foreground lock.
