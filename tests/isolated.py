"""Real multi-output Wayland integration test. Run from the source root, outside Sway."""

import argparse
import io
import json
import os
import shlex
import subprocess as sp
import sys
import tempfile
import threading
import time
from pathlib import Path
from PIL import Image, ImageChops

sys.path.insert(0, str(Path.cwd()))
import stream


class Desk:
    def __init__(self, n=2):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(
            os.environ,
            XDG_RUNTIME_DIR=self.tmp.name,
            WLR_RENDERER="pixman",
            WLR_BACKENDS="headless",
            WLR_HEADLESS_OUTPUTS=str(n),
            WLR_LIBINPUT_NO_DEVICES="1",
        )
        self.env.pop("SWAYSOCK", None)
        self.env.pop("WAYLAND_DISPLAY", None)
        self.env.pop("WAYLAND_SOCKET", None)
        self.proc = sp.Popen(
            ["sway", "-c", str(Path("tests/sway.conf").resolve())], env=self.env
        )
        for _ in range(60):
            socks = list(Path(self.tmp.name).glob("sway-ipc.*.sock"))
            if socks:
                break
            time.sleep(0.05)
        self.env.update(SWAYSOCK=str(socks[0]), WAYLAND_DISPLAY="wayland-1")
        if n == 1:
            self.cmd("output HEADLESS-1 mode 1024x768 scale 1")

    def cmd(self, cmd="", kind=0):
        args = ["swaymsg", "-r"] + (
            ["-t", {3: "get_outputs", 4: "get_tree"}[kind]] if kind else [cmd]
        )
        return json.loads(sp.check_output(args, env=self.env))

    def launch(self, args, run=sp.Popen, **kw):
        return run(args, env=self.env, **kw)

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=3)
        self.tmp.cleanup()


def windows(node, screen=None):
    if node["type"] == "output":
        screen = node["name"]
    if node.get("app_id"):
        yield node["app_id"], (screen, node["id"], node["pid"])
    for child in node["nodes"] + node["floating_nodes"]:
        yield from windows(child, screen)


class Extension:
    def __init__(self, host):
        self.d = host
        self.lock = False
        self.name = None

    def preflight(self):
        self.before = self.layout()
        assert self.before["HEADLESS-1"] == (0, 0, 1280, 800, 1.25)
        assert len(self.before) == 2

    def layout(self):
        return {
            m["name"]: tuple(m["rect"][k] for k in ["x", "y", "width", "height"])
            + (m["scale"],)
            for m in self.d.cmd(kind=3)
        }

    def create(self):
        self.d.cmd("create_output")
        (self.name,) = set(self.layout()) - self.before.keys()
        self.d.cmd("output " + self.name + " mode 1024x768 pos 1280 0 scale 1")
        self.guard()

    def guard(self):
        assert self.layout() == dict(
            self.before, **{self.name: (1280, 0, 1024, 768, 1)}
        )
        self.unlocked()

    def unlocked(self):
        if self.lock:
            raise RuntimeError("simulated host lock")

    def cleanup(self):
        if self.name is None:
            return
        for _, (screen, ident, _) in windows(self.d.cmd(kind=4)):
            if screen == self.name:
                self.d.cmd(
                    f"[con_id={ident}] move container to output HEADLESS-1, move position 526 172"
                )
        assert not any(s == self.name for _, (s, _, _) in windows(self.d.cmd(kind=4)))
        self.d.cmd("output " + self.name + " unplug")
        assert self.layout() == self.before


def wait(fn, timeout=5):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if fn():
            return
        time.sleep(0.04)
    raise TimeoutError(str(fn))


def run(Host, viewer, dest, trial):
    host, tablet = Host(2), Host(1)
    d = Extension(host)
    mode = ["live"]
    result = []
    procs = []
    viewer_proc = []
    recorders = []
    token = tempfile.TemporaryDirectory()
    proof = Path(token.name) / "pid"

    def shot(w, name=None, both=False, output="HEADLESS-1"):
        region = ["-g", "0,0 2304x800"] if both else ["-o", output]
        data = w.launch(["grim", "-s", "1", *region, "-"], sp.check_output, timeout=3)
        if name:
            (dest / (name + ".png")).write_bytes(data)
        return Image.open(io.BytesIO(data)).convert("RGB")

    def trigger(text):
        host.launch(
            ["wtype", "-s", "120", "-d", "24", " " + text, "-k", "Return"],
            sp.check_call,
        )
        time.sleep(0.22)

    sender = stream.Sender(args.sender, host.launch) if args.sender else None

    def grab(name):
        if sender:
            return sender(name)
        return stream.capture(
            name, lambda args, **kw: host.launch(args, sp.check_output, **kw)
        )

    def launch():
        p = tablet.launch(viewer, stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0)
        viewer_proc.append(p)
        if os.getenv("LOOP_SSH"):
            relay = sp.Popen(
                shlex.split(os.environ["LOOP_SSH"]),
                stdin=sp.PIPE,
                stdout=p.stdin,
                bufsize=0,
            )
            p.stdin.close()
            p.stdin = relay.stdin
            procs.append(relay)
        return p

    def worker():
        try:
            stream.session(d, launch, lambda: mode[0], grab)
        except Exception as exc:
            result.append(exc)

    thread = threading.Thread(target=worker, daemon=True)

    def tree():
        return dict(windows(host.cmd(kind=4)))

    def foot(app, cmd):
        host.cmd("focus output HEADLESS-1")
        procs.append(
            host.launch(["foot", "-c", "tests/foot.ini", "-a", app, "-T", app, *cmd])
        )
        wait(lambda: app in tree())
        time.sleep(0.6)

    try:
        host.cmd("focus output HEADLESS-1")
        for w in [host, tablet]:
            procs.append(w.launch(["swaybg", "-c", "#101320"]))
        if trial == "demo":
            foot("Clock", ["./clock"])
            host.cmd(
                "[app_id=Clock] floating enable, border pixel 0, resize set width 460 px height 310 px, move position 32 250"
            )
            foot(
                "Terminal",
                [
                    "env",
                    "PROOF=" + str(proof),
                    "bash",
                    "--rcfile",
                    "tests/demo.bash",
                    "-i",
                ],
            )
            host.cmd(
                "[app_id=Terminal] floating enable, border normal 2, resize set width 720 px height 450 px, move position 526 172"
            )
            time.sleep(0.3)
            trigger('echo "Shell PID  $$"')
            wait(lambda: proof.exists() and len(proof.read_text().splitlines()) >= 2)
            trigger("uname -sm")
            before = proof.read_text().split()[0]
            assert all(x == before + " 0" for x in proof.read_text().splitlines())
            terminal = tree()["Terminal"]
            assert terminal[0] == "HEADLESS-1"
            print("BEFORE", terminal, before.strip())
        if trial in ("crash", "lock", "loss", "letterbox"):
            foot("Spare", ["sleep", "30"])
            host.cmd(
                "[app_id=Spare] floating enable, resize set width 560 px height 360 px, move position 500 180"
            )
            spare = tree()["Spare"]
        time.sleep(0.3)
        untouched = shot(host, output="HEADLESS-2")
        thread.start()
        wait(lambda: viewer_proc or result)
        if result:
            raise result[0]
        wait(lambda: "dev.tcballard.Sidecar" in dict(windows(tablet.cmd(kind=4))))
        time.sleep(0.42)
        if trial in ("loss", "crash", "lock", "letterbox"):
            host.cmd("[app_id=Spare] move container to output " + d.name)
            wait(lambda: tree()["Spare"][0] == d.name)
            wait(lambda: shot(tablet).getextrema()[2][1] > 80)
            assert not result
        if trial == "demo":
            if os.getenv("RECORD"):
                for w, label in [(host, "host"), (tablet, "viewer")]:
                    recorders.append(
                        w.launch(
                            [
                                "wf-recorder",
                                "-y",
                                "--no-dmabuf",
                                "-D",
                                "-o",
                                "HEADLESS-1",
                                "-r",
                                "15",
                                "-p",
                                "preset=ultrafast",
                                "-p",
                                "threads=2",
                                "-p",
                                "crf=12",
                                "-f",
                                str(dest / (label + ".mkv")),
                            ]
                        )
                    )
                time.sleep(1.6)
            shot(host, "01-before", True)
            host.cmd("seat seat0 cursor set 650 182")
            host.cmd("seat seat0 cursor press button1")
            for i in range(18):
                host.launch(["wlrctl", "pointer", "move", "50", "0"], sp.check_call)
                time.sleep(0.080)
                if i == 7:
                    shot(host, "02-drag", True)
            host.cmd("seat seat0 cursor release button1")
            wait(lambda: tree()["Terminal"][0] == d.name)
            assert tree()["Clock"][0] == "HEADLESS-1"
            trigger('echo "Still PID  $$"')
            trigger('printf "\\nHello from the second screen.\\n"')
            assert len(proof.read_text().splitlines()) >= 5
            assert all(x == before + " 0" for x in proof.read_text().splitlines())
            assert tree()["Terminal"][1:] == terminal[1:]
            print("EXTENDED", tree()["Terminal"], proof.read_text().splitlines()[-1])
            time.sleep(0.6)
            shot(host, "03-extended", True)
            rx = shot(tablet, "04-receiver")
            tx = shot(host, output=d.name)
            assert rx.size == (1024, 768)
            import PIL.ImageStat

            error = sum(PIL.ImageStat.Stat(ImageChops.difference(rx, tx)).mean) / 3
            print("Receiver/source RGB mean absolute difference", round(error, 3))
            assert error < 6 and rx.getextrema()[0][1] > 150
            time.sleep(1)
            mode[0] = "pause"
            time.sleep(0.45)
            assert not shot(tablet).getbbox()
            mode[0] = "live"
            time.sleep(1.1)
            assert shot(tablet).getextrema()[0][1] > 150
            mode[0] = "end"
        elif trial == "letterbox":
            tablet.cmd("output HEADLESS-1 mode 1280x720 scale 1")
            time.sleep(0.6)
            view = shot(tablet)
            assert view.size == (1280, 720)
            assert view.getbbox() == (160, 0, 1120, 720)
            tablet.cmd("output HEADLESS-1 mode 768x1024 scale 1")
            time.sleep(0.6)
            portrait = shot(tablet)
            assert portrait.getbbox() == (0, 224, 768, 800)
            print(
                "Letterbox:",
                view.getbbox(),
                view.getpixel((5, 360)),
                view.getpixel((640, 360)),
            )
            mode[0] = "end"
        elif trial == "crash":
            viewer_proc[0].kill()
        elif trial == "lock":
            d.lock = True
        elif trial == "loss":
            import signal

            os.kill(
                procs[-1].pid if os.getenv("LOOP_SSH") else viewer_proc[0].pid,
                signal.SIGSTOP,
            )
            time.sleep(0.95)
            if os.getenv("LOOP_SSH"):
                assert not shot(tablet).getbbox()
        elif trial == "run":
            time.sleep(6)
            mode[0] = "end"
        else:
            mode[0] = "end"
        thread.join(6)
        assert not thread.is_alive()
        if trial in ("crash", "loss", "lock"):
            assert result, "expected fail-closed stop"
            print("Expected stop:", repr(result[0]))
            if trial == "lock":
                assert "simulated host lock" in str(result[0])
        elif result:
            raise result[0]
        if trial in ("loss", "crash", "lock", "letterbox"):
            assert tree()["Spare"] == spare
            print("Window recovered", spare)
        assert d.layout() == d.before
        assert not ImageChops.difference(
            untouched, shot(host, output="HEADLESS-2")
        ).getbbox()
        if trial == "demo":
            wait(lambda: tree()["Terminal"] == terminal)
            host.cmd("[app_id=Terminal] focus")
            trigger('echo "Back on the laptop  $$"')
            time.sleep(0.35)
            assert len(proof.read_text().splitlines()) >= 6 and all(
                x == before + " 0" for x in proof.read_text().splitlines()
            )
            shot(host, "05-recovered")
            time.sleep(1.3)
            print("RECOVERED", tree()["Terminal"])
        print("PASS", trial)
    finally:
        mode[0] = "end"
        if thread.is_alive():
            thread.join(4)
        if sender:
            sender.close()
        for p in recorders:
            p.send_signal(2)
        for p in recorders:
            p.wait(timeout=5)
        for p in procs + viewer_proc:
            if p.poll() is None:
                p.kill()
            p.wait()
        host.close()
        tablet.close()
        token.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sender", default=None)
    parser.add_argument("--viewer", default="build/sidecar-view")
    parser.add_argument("--dest", type=Path, default=Path("build/proof"))
    parser.add_argument("trials", nargs="*", default=["demo"])
    args = parser.parse_args()
    args.dest.mkdir(exist_ok=True, parents=True)
    for trial in args.trials:
        run(Desk, shlex.split(args.viewer), args.dest, trial)
