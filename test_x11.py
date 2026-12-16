"""Exercise the desktop entrypoint with no display, browser or network access."""

import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUS = "unix:path=/run/test-bus,guid=abc"


class X11SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()

    def boot(self, *command, fail=""):
        # Only file utilities are on PATH. Stub all desktop processes and join
        # every background stub before examining the captured arguments.
        for name in ("mkdir", "chmod", "rm"):
            (self.root / name).symlink_to("/bin/" + name)
        session = (HERE / "desktop-session").read_text()
        stubs = r"""
mcookie() { echo test-cookie; }
xauth() { echo "$@" > "$XAUTHORITY"; }
Xtigervnc() { echo "$@" > "$HOME/server"; }
xdpyinfo() { [[ "$FAIL" != xdpyinfo ]]; }
dbus-update-activation-environment() { :; }
openbox() { echo "$@" > "$HOME/wm"; }
wmctrl() { [[ "$FAIL" != wmctrl ]]; }
xsetroot() { :; }
messaging-apps() { echo ready > "$HOME/apps"; }
tint2() { :; }
websockify() { echo "$@" > "$HOME/bridge"; }
cua-driver-bin() { echo "$@" > "$HOME/cua-daemon"; }
google-chrome() { echo "$@" > "$HOME/chrome"; }
sleep() { [[ "$1" == 0.25 ]] || exit 0; }
bootstrap() {
    printf '%s\n' "$DISPLAY" "$XAUTHORITY" "$DBUS_SESSION_BUS_ADDRESS" "$@" > "$HOME/cmd"
}
wait() { builtin wait; }
"""
        return subprocess.run(
            ["/bin/bash", "-c", stubs + session, "desktop-session", *command],
            check=False,
            env={
                "HOME": str(self.root),
                "PATH": str(self.root),
                "XDG_RUNTIME_DIR": str(self.runtime),
                "DBUS_SESSION_BUS_ADDRESS": BUS,
                "CUA_DRIVER_BIN": "cua-driver-bin",
                "FAIL": fail,
            },
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_authenticated_shared_display_and_loopback_bridge(self):
        result = self.boot()
        self.assertEqual(result.returncode, 0, result.stderr)
        auth = self.runtime / "Xauthority"
        self.assertEqual(auth.read_text(), "add :1 MIT-MAGIC-COOKIE-1 test-cookie\n")
        server = (self.root / "server").read_text().split()
        self.assertEqual(server[0], ":1")
        self.assertNotIn("-ac", server)
        self.assertIn("-localhost", server)
        self.assertIn("-AlwaysShared", server)
        for option, value in {
            "-auth": str(auth),
            "-nolisten": "tcp",
            "-geometry": "2560x1440",
            "-rfbport": "5900",
            "-SecurityTypes": "None",
        }.items():
            self.assertEqual(server[server.index(option) + 1], value)
        self.assertEqual(
            (self.root / "bridge").read_text().split(),
            ["--web=/usr/share/novnc/", "127.0.0.1:6080", "127.0.0.1:5900"],
        )
        self.assertEqual(
            (self.root / "wm").read_text().strip(),
            "--config-file /etc/agent-desktop/openbox.xml",
        )
        self.assertEqual((self.root / "apps").read_text(), "ready\n")
        self.assertEqual(
            (self.root / "cua-daemon").read_text().split(),
            [
                "serve",
                "--socket",
                str(self.runtime / "cua-driver.sock"),
                "--pid-file",
                str(self.runtime / "cua-driver.pid"),
            ],
        )
        chrome = (self.root / "chrome").read_text().split()
        self.assertIn(f"--user-data-dir={self.root}/.personal-chrome", chrome)
        self.assertIn("--remote-debugging-address=127.0.0.1", chrome)
        self.assertIn("--remote-debugging-port=9222", chrome)
        self.assertNotIn("--no-sandbox", chrome)
        self.assertEqual(self.runtime.stat().st_mode & 0o777, 0o700)
        handoff = self.runtime / "cua-session"
        self.assertEqual(handoff.read_text(), BUS + "\n")
        for path in (handoff, auth):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_bootstrap_inherits_session_and_literal_arguments(self):
        args = ["with spaces", "", "*", "$(exit 1)", "--option"]
        result = self.boot("bootstrap", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (self.root / "cmd").read_text().splitlines(),
            [":1", str(self.runtime / "Xauthority"), BUS, *args],
        )

    def test_stale_profile_socket(self):
        profile = self.root / ".personal-chrome"
        profile.mkdir()
        for name in ("SingletonSocket", "SingletonCookie", "SingletonLock"):
            (profile / name).symlink_to(profile / "missing")
        (profile / "Preferences").touch()
        result = self.boot()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(profile.iterdir()), [profile / "Preferences"])

    def test_failed_display_does_not_publish_stale_session(self):
        handoff = self.runtime / "cua-session"
        handoff.write_text("old bus\n")
        result = self.boot("bootstrap", fail="xdpyinfo")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out waiting for xdpyinfo", result.stderr)
        self.assertFalse(handoff.exists())
        self.assertFalse((self.root / "wm").exists())

    def test_failed_window_manager_blocks_bootstrap(self):
        result = self.boot("bootstrap", fail="wmctrl")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out waiting for wmctrl", result.stderr)
        self.assertFalse((self.root / "cmd").exists())
        self.assertFalse((self.runtime / "cua-session").exists())

    def test_openbox_shortcuts(self):
        config = ET.parse(HERE / "openbox.xml")
        commands = {
            key: binding.findtext("{*}action[@name='Execute']/{*}command")
            for binding in config.findall("{*}keyboard/{*}keybind")
            for key in binding.attrib["key"].split()
        }
        self.assertFalse(any("C" in key.split("-")[:-1] for key in commands))
        self.assertEqual(commands["A-S-F12"], "/usr/local/bin/desktop-control toggle")
        self.assertEqual(commands["A-d"], "rofi -show drun")
        self.assertEqual(commands["A-e"], "thunar")
        self.assertTrue(commands["A-t"].startswith("alacritty "))
        self.assertEqual(commands["A-S-Tab"], "rofi -show window")
        self.assertEqual(commands["A-o"], "rofi -show window")
        self.assertIn(
            "button_lclick_command = " + commands["A-d"], (HERE / "tint2rc").read_text()
        )


if __name__ == "__main__":
    unittest.main()
