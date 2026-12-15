"""Exercise the native input wrappers with isolated files and stub processes."""

import fcntl
import json
import os
import select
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
if sys.argv[1:2] not in ([], ['mcp']):
    print(json.dumps([sys.argv[1:], os.getenv('DISPLAY'), os.getenv('XAUTHORITY'),
                      os.getenv('DBUS_SESSION_BUS_ADDRESS'), os.getenv('WAYLAND_DISPLAY')]))
    if 'block' in sys.argv:
        (runtime / 'started').touch()
        time.sleep(10)
    sys.exit()

for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request:
        continue
    result = {}
    if request['method'] == 'tools/list':
        result = {'tools': [{'name': 'inspect'}]}
    if request['method'] == 'tools/call':
        name = request['params']['name']
        if name == 'crash':
            sys.exit(2)
        if name == 'block':
            print(json.dumps({'jsonrpc':'2.0', 'method':'notifications/progress'}), flush=True)
            time.sleep(10)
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
        self.lock = self.root / "input.lock"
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

    def rpc(self, proc, name, method="tools/call"):
        self.uid += 1
        data = {
            "jsonrpc": "2.0",
            "id": self.uid,
            "method": method,
            "params": {"name": name},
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
        self.lock.touch()
        expected = [":1", str(self.root / "Xauthority"), "unix:path=stub", None]
        for args, forwarded in (
            ([self.driver, "call", "inspect"], ["call", "inspect"]),
            ([self.driver, "--text", "inspect"], ["--text", "inspect"]),
            ([self.ui, "windows"], ["-lx"]),
            ([self.ui, "focus", "0x42"], ["-ia", "0x42"]),
            ([self.ui, "xdo", "getactivewindow"], ["getactivewindow"]),
        ):
            self.assertEqual(json.loads(self.cli(*args)), [forwarded, *expected])
            with self.lock.open() as lock:
                fcntl.flock(lock, fcntl.LOCK_SH)
                self.cli(*args, ok=False)

    def test_metadata_without_runtime(self):
        self.env["DESKTOP_RUNTIME_DIR"] = str(self.root / "absent")
        for cmd in ("--version", "list-tools", "describe"):
            self.assertEqual(json.loads(self.cli(self.driver, cmd))[0], [cmd])

    def test_sequence_and_shared_lock(self):
        a = self.spawn(self.driver, "mcp", "--text-only")
        b = self.spawn(self.driver)
        self.assertEqual(self.rpc(a, "", "initialize"), {})
        tools = self.rpc(a, "", "tools/list")["tools"]
        self.assertEqual(
            [t["name"] for t in tools],
            ["inspect", "desktop_acquire", "desktop_release"],
        )
        self.assertTrue(self.rpc(a, "inspect")["isError"])
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            self.assertTrue(self.rpc(a, "desktop_acquire")["isError"])
            fcntl.flock(lock, fcntl.LOCK_UN)
            self.assertFalse(self.rpc(a, "desktop_acquire")["isError"])
            self.assertEqual(self.rpc(a, "inspect")["content"][0]["text"], "inspect")
            self.assertTrue(self.rpc(b, "desktop_acquire")["isError"])
            self.cli(self.driver, "inspect", ok=False)
            self.cli(self.ui, "windows", ok=False)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            self.assertEqual(self.rpc(a, "input")["content"][0]["text"], "input")
            self.assertFalse(self.rpc(a, "desktop_release")["isError"])
            self.assertFalse(self.rpc(b, "desktop_acquire")["isError"])
            b.stdin.close()
            b.wait(3)
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_browser_calls_share_input_but_yield_to_native_and_human(self):
        agent = self.spawn(self.control, "browser", self.root / "stub")
        other = self.spawn(self.control, "browser", self.root / "stub")
        driver = self.spawn(self.driver, "mcp")
        tools = self.rpc(agent, "", "tools/list")["tools"]
        self.assertIn("claim_app", [tool["name"] for tool in tools])
        self.assertEqual(self.rpc(agent, "block"), "notifications/progress")
        self.assertEqual(self.rpc(other, "inspect")["content"][0]["text"], "inspect")
        self.assertTrue(self.rpc(driver, "desktop_acquire")["isError"])
        agent.stdin.close()
        agent.wait(3)
        self.assertFalse(self.rpc(driver, "desktop_acquire")["isError"])
        self.assertTrue(self.rpc(other, "inspect")["isError"])
        self.assertFalse(self.rpc(driver, "desktop_release")["isError"])
        self.cli(self.control, "pause")
        self.assertTrue(self.rpc(other, "inspect")["isError"])
        self.cli(self.control, "resume")
        self.assertEqual(self.rpc(other, "inspect")["content"][0]["text"], "inspect")

    def test_driver_exit_frees_lease(self):
        agent = self.spawn(self.driver, "mcp")
        self.assertFalse(self.rpc(agent, "desktop_acquire")["isError"])
        self.assertIsNone(self.rpc(agent, "crash"))
        agent.wait(3)
        with self.lock.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_pause(self):
        a = self.spawn(self.driver, "mcp")
        self.assertFalse(self.rpc(a, "desktop_acquire")["isError"])
        self.assertEqual(self.cli(self.control, "toggle"), "paused")
        self.assertEqual(self.cli(self.control, "status"), "paused")
        self.assertTrue(self.rpc(a, "input")["isError"])
        self.assertTrue(self.rpc(a, "desktop_acquire")["isError"])
        self.cli(self.driver, "inspect", ok=False)
        self.cli(self.ui, "windows", ok=False)
        self.assertEqual(self.cli(self.control, "resume"), "running")
        self.assertTrue(self.rpc(a, "input")["isError"])
        self.assertFalse(self.rpc(a, "desktop_acquire")["isError"])
        self.assertEqual(self.rpc(a, "block"), "notifications/progress")
        self.assertTrue(self.rpc(a, "desktop_release")["isError"])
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
        self.cli(self.ui, "windows", ok=False)
        self.cli(self.control, "pause")
        self.assertNotEqual(proc.wait(3), 0)


if __name__ == "__main__":
    unittest.main()
