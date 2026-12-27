import io
import json
import os
import runpy
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

from desktop import Hypr, rect, choose
from stream import capture, check_ack, session

cli = runpy.run_path("sidecar")
home = dict(id=0, name="eDP-1", width=1920, height=1200, scale=1.5, x=0, y=0)
other = dict(home, id=2, name="DP-1", x=-1280)


class IPC:
    def __init__(self, lua=True):
        self.lua = lua
        self.monitors = [dict(home), dict(other)]
        self.windows = []
        self.calls = []
        self.locked = False
        self.hold = False

    def __call__(self, program, *args):
        assert program == "hyprctl"
        self.calls.append(args)
        if args[0] == "-j":
            return json.dumps(
                dict(
                    version={"version": "fixture"},
                    locked={"locked": self.locked},
                    monitors=self.monitors,
                    clients=self.windows,
                )[args[1]]
            )
        if args[0] == "eval" and not self.lua:
            return "unknown request"
        if args[:2] == ("output", "create"):
            self.monitors.append(
                dict(home, id=3, name=args[3], width=1024, height=768, x=1280, scale=1)
            )
        if args[:2] == ("output", "remove"):
            assert self.monitors[-1]["name"] == args[2]
            assert not any(c["monitor"] == 3 for c in self.windows)
            self.monitors.pop()
        if "address:0xabc" in args[-1] and not self.hold:
            self.windows[0]["monitor"] = 0
        return "ok"


class Host(unittest.TestCase):
    def start(self, lua=True):
        ipc = IPC(lua)
        h = Hypr(None, ipc)
        h.preflight()
        h.create()
        ipc.windows = [
            dict(address="0xabc", monitor=3),
            dict(address="0xbeef", monitor=2),
        ]
        return h, ipc

    def test_fractional(self):
        self.assertEqual(choose([home, other])[1], (1280, 0, 1024, 768))
        self.assertEqual(rect(dict(home, transform=1)), (0, 0, 800, 1280))

    def test_occupied(self):
        with self.assertRaises(RuntimeError):
            choose([home, dict(other, x=1280)])

    def test_mirror_rejected(self):
        h, i = self.start()
        i.monitors[-1]["mirrorOf"] = "0"
        with self.assertRaises(RuntimeError):
            h.guard()

    def test_lock_and_unknown_denied(self):
        h, i = self.start()
        for locked in (True, None):
            i.locked = locked
            with self.assertRaises(RuntimeError):
                h.guard()

    def test_recovery_order_and_no_unrelated_changes(self):
        for lua in [True, False]:
            h, i = self.start(lua)
            h.cleanup()
            h.cleanup()
            self.assertEqual(i.monitors, [home, other])
            self.assertEqual(i.windows[1]["monitor"], 2)
            self.assertEqual(i.calls.count(("output", "remove", h.name)), 1)
            self.assertFalse(any("0xbeef" in str(x) for x in i.calls))
            self.assertIn("hl.dsp.window.move" if lua else "movewindow", str(i.calls))

    def test_twenty_cycles(self):
        ipc = IPC()
        for _ in range(20):
            h = Hypr(None, ipc)
            h.preflight()
            h.create()
            h.cleanup()
        self.assertEqual(ipc.monitors, [home, other])

    def test_replaced_output_never_removed(self):
        h, i = self.start()
        i.monitors[-1]["id"] = 4
        with self.assertRaises(RuntimeError):
            h.cleanup()
        self.assertTrue(h.owned)

    def test_no_home_never_removed(self):
        h, i = self.start()
        i.monitors.pop(0)
        with self.assertRaises(RuntimeError):
            h.cleanup()
        self.assertTrue(h.owned)

    def test_failed_recovery_never_removed(self):
        h, i = self.start()
        i.hold = True
        with self.assertRaises(RuntimeError):
            h.cleanup()
        self.assertTrue(h.owned)

    def test_local_probe(self):
        ipc = IPC()
        h = Hypr(None, ipc)
        frames = []
        session(h, None, lambda: "end", frames.append)
        self.assertEqual(frames, [h.name])
        self.assertEqual(ipc.monitors, [home, other])

    def test_capture_failure_rolls_back(self):
        ipc = IPC()
        h = Hypr(None, ipc)

        def denied(name):
            self.assertEqual(name, h.name)
            raise PermissionError

        with self.assertRaises(PermissionError):
            session(h, lambda: self.fail("opened stream"), lambda: "live", denied)
        self.assertEqual(ipc.monitors, [home, other])

    def test_capture_only_one_output(self):
        for width in (1024, 1200):

            def loader(cmd, **kw):
                self.assertEqual(cmd[cmd.index("-o") + 1], "only-me")
                return f"P6\n{width} 768\n255\n".encode() + bytes(width * 768 * 3)

            if width == 1024:
                self.assertEqual(
                    Image.open(io.BytesIO(capture("only-me", loader))).size, (1024, 768)
                )
            else:
                with self.assertRaises(RuntimeError):
                    capture("only-me", loader)


class Pairing(unittest.TestCase):
    def test_bad_target(self):
        for target in (
            "root@10.0.0.1",
            "x@0.0.0.0",
            "-p@10.0.0.2",
            "a@1.2.3.4",
            "ipad@10.0.0.3;id",
        ):
            with self.assertRaises(ValueError):
                cli["ssh"](target)
        with self.assertRaises(ValueError):
            cli["remote_view"]("wayland-1;id")

    def test_sh(self):
        for ds in (None, "wayland-1"):
            sp.run(["sh", "-n", "-c", cli["remote_view"](ds)], check=True)

    def test_pinned(self):
        with patch.dict(cli["ssh"].__globals__, run=lambda *a: '[{"dev":"wlan0"}]'):
            cmd = cli["ssh"]("ipad@192.168.0.9")
            for flag in (
                "-oStrictHostKeyChecking=yes",
                "-oBatchMode=yes",
                "-oClearAllForwardings=yes",
                "-oForwardAgent=no",
            ):
                self.assertIn(flag, cmd)

    def test_revoke_offline(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, XDG_STATE_HOME=tmp),
        ):
            target = "ipad@192.168.0.9"
            path = cli["grant"](target)
            path.parent.mkdir()
            path.touch()
            cli["permitted"](target)
            sp.run(["./sidecar", "revoke", target], check=True)
            self.assertFalse(path.exists())
            p = sp.run(["./sidecar", "connect", target], capture_output=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn(b"revoked", p.stderr)

    def test_touch_edges_forbidden(self):
        for data in (
            b"T 0 0",
            b"T 1023 767",
            b"T -1 100",
            b"Scroll",
            b"Key",
            b"Clipboard",
            b"\xff",
        ):
            r, w = os.pipe()
            os.write(w, data)
            os.close(w)
            with os.fdopen(r, "rb") as f:
                with self.assertRaises(RuntimeError):
                    check_ack(f, b"FD", 0.1)

    def test_controls(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, XDG_RUNTIME_DIR=tmp),
        ):
            a = cli["Controls"]()
            b = cli["Controls"]()
            try:
                self.assertTrue(a.acquire())
                self.assertFalse(b.acquire())
                a.stdin = False
                for state in ["pause", "live", "end"]:
                    b.send(state)
                    self.assertEqual(a(), state)
                self.assertEqual(a(), "end")
            finally:
                a.lock.close()
                b.lock.close()


if __name__ == "__main__":
    unittest.main()
