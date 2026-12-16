# Agent Desktop Images

Run one signed-in Chrome profile on a lightweight Linux desktop. Multiple
trusted agents can use background Chrome tabs and separate native windows
(including foreground X11 input via CuaDriver) concurrently. A visible desktop
can be inspected over noVNC, and `desktop_acquire` remains available as an
opt-in exception when a workflow genuinely needs exclusive desktop control.

The container runs Chrome, Openbox, TigerVNC (`2560x1440`), noVNC, a shared
`cua-driver serve` daemon, and two MCP launchers.
[Agent Desktop Control](https://github.com/btli/agent-desktop-control) supplies
the Rust coordinator. The image runs without an Omnigent server. You can
register the tools in Omnigent or another MCP client.

## Build

Use Docker Buildx on Linux x86-64. The second context supplies the pinned
controller and page scoping adapter. The build uses public dependencies.

```sh
docker buildx build --load --platform linux/amd64 \
  --build-context "controls=https://github.com/btli/agent-desktop-control.git#$(cat controls.rev)" \
  -t agent-desktop .
```

For local development, substitute `--build-context controls=../agent-desktop-control`.
To install the optional LINE Chrome extension, add `--build-arg INSTALL_LINE=true`.
This enables a Chrome management policy.

## Run

Use a runtime that permits the unprivileged user namespaces required by the
Chrome sandbox. Some container hosts require a compatible seccomp policy.
Keep the sandbox enabled. Use a fresh private volume, one container per volume.
The home directory contains the profile and saved sign-ins, and the basic Chrome
password store offers limited protection at rest.

```sh
docker run -d --name agent-desktop --shm-size=1g \
  --mount source=agent-desktop-data,target=/data agent-desktop
docker logs agent-desktop
```

Chrome debugging, VNC and noVNC listen on container loopback. Keep them private.
For Kubernetes, forward the pod's port 6080 to localhost. For Docker, one
option is to run a local relay with socat on your workstation.

```sh
socat TCP-LISTEN:6080,bind=127.0.0.1,reuseaddr,fork \
  EXEC:'docker exec -i agent-desktop socat STDIO TCP:127.0.0.1:6080'
```

Open `http://127.0.0.1:6080/vnc.html`. Press Alt+Shift+F12 to pause
automation before signing in, and again to resume. Check with
`docker exec agent-desktop desktop-control status`. Alt+D opens applications,
Alt+O selects a window and Alt+T opens a terminal.

## Connect agent clients

Use one stdio process per client and server. With Docker on the client
host, register these MCP commands with your agent.

```json
{
  "mcpServers": {
    "chrome-devtools": {
      "command": "docker",
      "args": ["exec", "-i", "agent-desktop", "devtools-mcp"]
    },
    "cua-driver": {
      "command": "docker",
      "args": ["exec", "-i", "agent-desktop", "cua-driver", "mcp"]
    }
  }
}
```

For an Omnigent runner inside the container, register `/usr/local/bin/devtools-mcp`
and `/usr/local/bin/cua-driver mcp` directly with its harness. The wrapper
automatically connects to the shared `cua-driver serve` Unix socket so
concurrent MCP clients share `DesktopLane`, `PidLane`, and isolated per-client
sessions. See the [agent instructions](skills/chrome-devtools/SKILL.md) for the
tool sequence.

Try two client sessions. In each, call `new_page` with a different example
URL, then `list_pages`. Each should see only its own pages. Have the first
call `release_pages` and confirm the second still has its page. With CuaDriver,
both clients can observe windows and drive separate `window_id` targets
(including `delivery_mode: "foreground"`) without calling `desktop_acquire`.
Use `desktop_acquire` only when exclusive whole-desktop control is needed.

All clients share account state. These tools prevent accidental interference
between cooperating agents. Never use this setup for untrusted tenants or
expose the unauthenticated viewer or debugging port to a network.

## Checks and license

`python3 -m unittest discover` exercises session startup with stubs. Set
`DESKTOP_CONTROL_BIN` to the absolute path of a built controller to include
the relay tests. Image builds also check the patched MCP against fake targets.

Original code is MIT licensed. Third-party software, including Chrome,
CuaDriver and the Chrome DevTools MCP server, retains its own terms.
