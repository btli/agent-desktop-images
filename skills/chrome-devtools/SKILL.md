---
name: chrome-devtools
description: Drive the signed-in Chrome profile on agent-desktop through scoped Chrome DevTools MCP pages, borrow messaging apps, and coordinate CuaDriver input.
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

## Native input

For LINE, extension popups, file choosers and other native UI, use the
cua-driver MCP. Call `desktop_acquire`, inspect `get_desktop_state`, verify
focus, act, check the result and always call `desktop_release` afterward.
Browser tools and other native clients are blocked during that sequence.
After 30 seconds idle, acquire again and take a fresh observation.
If paused, let the human finish. Never override a human pause.

For a single fallback command, `desktop-ui windows` lists X11 window IDs,
`desktop-ui focus <id>` activates a window, and `desktop-ui screenshot --full <path>`
captures the shared display. Each command is locked separately. Use the MCP
lease whenever an action depends on a previous observation.
