"""Exercise the native input wrappers with isolated files and stub processes."""

import fcntl
import json
import os
import select
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

STUB = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

runtime = Path(os.environ['DESKTOP_RUNTIME_DIR'])
argv = sys.argv[1:]
if argv[:1] not in ([], ['mcp']):
    print(json.dumps([argv, os.getenv('DISPLAY'), os.getenv('XAUTHORITY'),
                      os.getenv('DBUS_SESSION_BUS_ADDRESS'), os.getenv('WAYLAND_DISPLAY')]))
    if 'block' in argv:
        (runtime / 'started').touch()
        time.sleep(10)
    sys.exit()

for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request:
        continue
    result = {}
    if request['method'] == 'tools/list':
        result = {'tools': [{'name': 'list_windows'}, {'name': 'click'}]}
    if request['method'] == 'tools/call':
        name = request['params']['name']
        if name == 'crash':
            sys.exit(2)
        if name == 'block':
            print(json.dumps({'jsonrpc':'2.0', 'method':'notifications/progress'}), flush=True)
            time.sleep(10)
        if name == 'echo_argv':
            result = {'content': [{'type': 'text', 'text': json.dumps(argv)}]}
        else:
            result = {'content': [{'type': 'text', 'text': name}]}
    print(json.dumps({'jsonrpc':'2.0', 'id':request['id'], 'result':result}), flush=True)
"""


CONTROLLER = os.environ.get("DESKTOP_CONTROL_BIN")


@unittest.skipUnless(CONTROLLER, "Set DESKTOP_CONTROL_BIN to the compiled controller")
class NativeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(
            os.environ,
            PATH=f"{self.root}:{os.environ['PATH']}",
            DESKTOP_RUNTIME_DIR=str(self.root),
            WAYLAND_DISPLAY="stale",
            DISPLAY=":0",
            DBUS_SESSION_BUS_ADDRESS="stale",
        )
        (self.root / "cua-session").write_text("unix:path=stub\n")
        self.fg_lock = self.root / "fg.lock"
        self.exclusive_lock = self.root / "exclusive.lock"
        self.driver = self.root / "cua-driver"
        self.control = self.root / "desktop-control"
        for name in ("stub", "xdotool", "wmctrl"):
            self.install(self.root / name, STUB)
        self.install(
            self.driver,
            (HERE / "cua-driver")
            .read_text()
            .replace("/opt/cua-driver/cua-driver", str(self.root / "stub")),
        )
        self.control.symlink_to(CONTROLLER)
        self.ui = self.root / "desktop-ui"
        self.install(self.ui, (HERE / "desktop-ui").read_text())
        self.uid = 0

    def install(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def cli(self, *args, ok=True):
        result = subprocess.run(
            args, capture_output=True, text=True, env=self.env, timeout=4, check=False
        )
        self.assertEqual(result.returncode == 0, ok, result)
        return result.stdout.strip()

    def spawn(self, *args):
        proc = subprocess.Popen(
            args, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        self.addCleanup(self.stop, proc)
        return proc

    def stop(self, proc):
        proc.stdin.close()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
        finally:
            proc.stdout.close()

    def rpc(self, proc, name, method="tools/call", arguments=None):
        self.uid += 1
        params = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        data = {
            "jsonrpc": "2.0",
            "id": self.uid,
            "method": method,
            "params": params,
        }
        proc.stdin.write(json.dumps(data).encode() + b"\n")
        proc.stdin.flush()
        self.assertTrue(select.select([proc.stdout], [], [], 3)[0], name)
        line = proc.stdout.readline()
        if not line:
            return None
        response = json.loads(line)
        if "method" in response:
            return response["method"]
        self.assertEqual(response["id"], self.uid)
        return response["result"]

    def test_cli_and_ui(self):
        self.exclusive_lock.touch()
        expected = [":1", str(self.root / "Xauthority"), "unix:path=stub", None]
        for args, forwarded in (
            ([self.driver, "call", "inspect"], ["call", "inspect"]),
            ([self.driver, "--text", "inspect"], ["--text", "inspect"]),
            ([self.ui, "windows"], ["-lx"]),
            ([self.ui, "focus", "0x42"], ["-ia", "0x42"]),
            ([self.ui, "xdo", "getactivewindow"], ["getactivewindow"]),
        ):
            self.assertEqual(json.loads(self.cli(*args)), [forwarded, *expected])
            with self.exclusive_lock.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.cli(*args, ok=False)

    def test_socket_auto_injection_when_daemon_present(self):
        sock_path = self.root / "cua-driver.sock"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(srv.close)
        srv.bind(str(sock_path))
        srv.listen(1)

        # CLI status/tool calls inherit --socket automatically.
        status_out = json.loads(self.cli(self.driver, "status"))[0]
        self.assertEqual(status_out, ["status", "--socket", str(sock_path)])

        # MCP wrapper also passes --socket automatically when daemon socket exists.
        proc = self.spawn(self.driver, "mcp")
        res = self.rpc(proc, "echo_argv", arguments={"pid": 1, "window_id": 10})
        self.assertEqual(
            json.loads(res["content"][0]["text"]),
            ["mcp", "--socket", str(sock_path)],
        )

    def test_metadata_without_runtime(self):
        self.env["DESKTOP_RUNTIME_DIR"] = str(self.root / "absent")
        for cmd in ("--version", "list-tools", "describe"):
            self.assertEqual(json.loads(self.cli(self.driver, cmd))[0], [cmd])

    def test_multi_agent_foreground_and_optional_exclusive_lock(self):
        a = self.spawn(self.driver, "mcp", "--text-only")
        b = self.spawn(self.driver)
        self.assertEqual(self.rpc(a, "", "initialize"), {})
        tools = self.rpc(a, "", "tools/list")["tools"]
        self.assertEqual(
            [t["name"] for t in tools],
            [
                "list_windows",
                "click",
                "claim_window",
                "release_window",
                "desktop_acquire",
                "desktop_release",
            ],
        )
        # Tier 0 observation and Tier 1 per-window foreground work WITHOUT desktop_acquire.
        self.assertEqual(
            self.rpc(a, "list_windows", arguments={})["content"][0]["text"],
            "list_windows",
        )
        self.assertEqual(
            self.rpc(
                a,
                "click",
                arguments={"pid": 10, "window_id": 101, "delivery_mode": "foreground"},
            )["content"][0]["text"],
            "click",
        )
        # Agent B concurrently drives a DIFFERENT window of the same PID!
        self.assertEqual(
            self.rpc(
                b,
                "click",
                arguments={"pid": 10, "window_id": 202, "delivery_mode": "foreground"},
            )["content"][0]["text"],
            "click",
        )
        # Agent B trying to hit Agent A's claimed window 101 is refused cleanly.
        self.assertTrue(
            self.rpc(
                b,
                "click",
                arguments={"pid": 10, "window_id": 101, "delivery_mode": "foreground"},
            )["isError"]
        )
        # Global desktop-scoped action still requires explicit desktop_acquire.
        self.assertTrue(
            self.rpc(a, "clipboard_write", arguments={"text": "x"})["isError"]
        )
        self.assertFalse(self.rpc(a, "desktop_acquire", arguments={})["isError"])
        self.assertEqual(
            self.rpc(a, "clipboard_write", arguments={"text": "x"})["content"][0]["text"],
            "clipboard_write",
        )
        # While A holds exclusive lease, B's desktop_acquire and foreground actions fail fast.
        self.assertTrue(self.rpc(b, "desktop_acquire", arguments={})["isError"])
        self.assertTrue(
            self.rpc(
                b,
                "click",
                arguments={"pid": 10, "window_id": 202, "delivery_mode": "foreground"},
            )["isError"]
        )
        self.cli(self.driver, "inspect", ok=False)
        self.cli(self.ui, "windows", ok=False)
        self.assertFalse(self.rpc(a, "desktop_release", arguments={})["isError"])
        self.assertFalse(self.rpc(b, "desktop_acquire", arguments={})["isError"])
        b.stdin.close()
        b.wait(3)
        with self.exclusive_lock.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_background_browser_runs_during_native_while_window_ops_and_pause_coordinate(self):
        agent = self.spawn(self.control, "browser", self.root / "stub")
        other = self.spawn(self.control, "browser", self.root / "stub")
        driver = self.spawn(self.driver, "mcp")
        tools = self.rpc(agent, "", "tools/list")["tools"]
        self.assertIn("claim_app", [tool["name"] for tool in tools])
        self.assertFalse(self.rpc(driver, "desktop_acquire", arguments={})["isError"])
        # Background Chrome CDP calls are NOT blocked by native desktop_acquire.
        self.assertEqual(
            self.rpc(other, "list_pages", arguments={})["content"][0]["text"],
            "list_pages",
        )
        # Window-raising Chrome calls yield to native desktop_acquire.
        self.assertTrue(
            self.rpc(
                other,
                "select_page",
                arguments={"pageId": 1, "bringToFront": True},
            )["isError"]
        )
        self.assertFalse(self.rpc(driver, "desktop_release", arguments={})["isError"])
        self.assertEqual(
            self.rpc(
                other,
                "select_page",
                arguments={"pageId": 1, "bringToFront": True},
            )["content"][0]["text"],
            "select_page",
        )
        # Human pause blocks everything (including background browser calls).
        self.cli(self.control, "pause")
        self.assertTrue(self.rpc(other, "list_pages", arguments={})["isError"])
        self.cli(self.control, "resume")
        self.assertEqual(
            self.rpc(other, "list_pages", arguments={})["content"][0]["text"],
            "list_pages",
        )

    def test_driver_exit_frees_lease(self):
        agent = self.spawn(self.driver, "mcp")
        self.assertFalse(self.rpc(agent, "desktop_acquire", arguments={})["isError"])
        self.assertIsNone(self.rpc(agent, "crash", arguments={}))
        agent.wait(3)
        with self.exclusive_lock.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_pause(self):
        a = self.spawn(self.driver, "mcp")
        self.assertFalse(self.rpc(a, "desktop_acquire", arguments={})["isError"])
        self.assertEqual(self.cli(self.control, "toggle"), "paused")
        self.assertEqual(self.cli(self.control, "status"), "paused")
        self.assertTrue(self.rpc(a, "list_windows", arguments={})["isError"])
        self.assertTrue(self.rpc(a, "desktop_acquire", arguments={})["isError"])
        self.cli(self.driver, "inspect", ok=False)
        self.cli(self.ui, "windows", ok=False)
        self.assertEqual(self.cli(self.control, "resume"), "running")
        # Exclusive lease was dropped on pause, so global action fails until re-acquired.
        self.assertTrue(self.rpc(a, "clipboard_write", arguments={"text": "x"})["isError"])
        self.assertFalse(self.rpc(a, "desktop_acquire", arguments={})["isError"])
        self.assertEqual(self.rpc(a, "block", arguments={}), "notifications/progress")
        self.assertTrue(self.rpc(a, "desktop_release", arguments={})["isError"])
        self.cli(self.control, "pause")
        a.wait(3)
        self.assertEqual(self.cli(self.control, "toggle"), "running")

    def test_pause_interrupts_cli(self):
        proc = self.spawn(self.driver, "call", "block")
        for _ in range(100):
            if (self.root / "started").exists():
                break
            time.sleep(0.02)
        else:
            self.fail("stub did not start")
        self.cli(self.control, "pause")
        self.assertNotEqual(proc.wait(3), 0)
        self.cli(self.ui, "windows", ok=False)


if __name__ == "__main__":
    unittest.main()
