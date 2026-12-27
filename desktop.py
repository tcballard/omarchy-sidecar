"""Runtime-only Hyprland adapter. No config file edits."""

import json
import re
import secrets
import subprocess
import time


def run(*args):
    return subprocess.check_output(args, text=True, timeout=2).strip()


def rect(m):
    w, h = m["width"], m["height"]
    if m.get("transform", 0) % 2:
        w, h = h, w
    return m["x"], m["y"], round(w / m["scale"]), round(h / m["scale"])


def overlaps(a, b):
    x, y, w, h = a
    u, v, r, s = b
    return x < u + r and u < x + w and y < v + s and v < y + h


def choose(outputs, selected=None):
    usable = [m for m in outputs if not m.get("disabled")]
    matches = (
        [m for m in usable if m["name"] == selected]
        if selected
        else [m for m in usable if m["name"].startswith("eDP-")]
    )
    if len(matches) != 1:
        raise RuntimeError("Select one laptop output with --output NAME")
    home = matches[0]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", home["name"]):
        raise RuntimeError("Unsupported laptop output name")
    x, y, w, _ = rect(home)
    dest = (x + w, y, 1024, 768)
    if any(overlaps(dest, rect(m)) for m in usable):
        raise RuntimeError("Right edge occupied. Move the other monitor first.")
    return home, dest


class Hypr:
    def __init__(self, selected=None, ctl=run):
        self.ctl = ctl
        self.name = "SIDECAR-" + secrets.token_hex(5)
        self.owned = False
        self.ident = None
        self.selected = selected

    def query(self, *args):
        return json.loads(self.ctl("hyprctl", "-j", *args))

    def unlocked(self):
        if self.query("locked").get("locked") is not False:
            raise RuntimeError("Host locked or lock state unavailable")

    def command(self, *args):
        msg = self.ctl("hyprctl", *args)
        if msg != "ok":
            raise RuntimeError("Hyprland refused " + args[0] + ": " + msg[:180])

    def preflight(self):
        version = self.query("version")
        self.unlocked()
        try:
            self.lua = self.ctl("hyprctl", "eval", "do end") == "ok"
        except subprocess.CalledProcessError:
            self.lua = False
        self.before = self.query("monitors", "all")
        self.home, self.dest = choose(self.before, self.selected)
        if any(m["name"] == self.name for m in self.before):
            raise RuntimeError("Output name collision")
        print(
            "Hyprland",
            version.get("version", version.get("tag", "?")),
            "Lua" if self.lua else "legacy",
            self.home["name"],
            "→",
            self.dest,
            flush=True,
        )

    def create(self):
        self.unlocked()
        self.command("output", "create", "headless", self.name)
        self.owned = True
        x, y = self.dest[:2]
        if self.lua:
            self.command(
                "eval",
                'hl.monitor({output="%s", mode="1024x768@60", '
                'position="%dx%d", scale="1"})' % (self.name, x, y),
            )
        else:
            self.command("keyword", "monitor", f"{self.name},1024x768@60,{x}x{y},1")
        for _ in range(30):
            if self.valid():
                return
            time.sleep(0.08)
        raise RuntimeError(
            "Could not verify independent 1024×768 output or original layout"
        )

    def valid(self):
        active = {m["name"]: m for m in self.query("monitors")}
        m = active.get(self.name)
        if not m or m.get("disabled") or m.get("mirrorOf", "none") != "none":
            return False
        if self.ident is None:
            self.ident = m["id"]
        if (
            m["id"] != self.ident
            or rect(m) != self.dest
            or m["scale"] != 1
            or m.get("transform", 0)
            or not m.get("dpmsStatus", True)
        ):
            return False
        for old in self.before:
            if old.get("disabled"):
                continue
            now = active.get(old["name"])
            if not now or now["id"] != old["id"] or rect(now) != rect(old):
                return False
        return not any(o != m and overlaps(rect(o), self.dest) for o in active.values())

    def guard(self):
        if not self.valid():
            raise RuntimeError("Output changed")
        self.unlocked()

    def cleanup(self):
        if not self.owned:
            return
        monitors = {m["name"]: m for m in self.query("monitors", "all")}
        current = monitors.get(self.name)
        if not current:
            self.owned = False
            return
        if self.ident is not None and current["id"] != self.ident:
            raise RuntimeError("Ownership changed. Leaving output alone.")
        home = self.home["name"]
        if (
            home not in monitors
            or monitors[home].get("disabled")
            or monitors[home]["id"] != self.home["id"]
        ):
            raise RuntimeError("Laptop missing. Leaving output for recovery.")
        for _ in range(5):
            windows = [
                c
                for c in self.query("clients")
                if c["monitor"] == current["id"] and c.get("mapped", True)
            ]
            if not windows:
                break
            for win in windows:
                address = win["address"]
                if not re.fullmatch("0x[0-9a-fA-F]+", address):
                    raise RuntimeError("Unknown window address")
                if self.lua:
                    self.command(
                        "eval",
                        'hl.dispatch(hl.dsp.window.move({window="address:%s", '
                        'monitor="%s", follow=false}))' % (address, home),
                    )
                else:
                    self.command(
                        "dispatch", "movewindow", "mon:" + home + ",address:" + address
                    )
            time.sleep(0.08)
        else:
            raise RuntimeError("Recovery incomplete. Keeping " + self.name)
        check = next(
            (m for m in self.query("monitors", "all") if m["name"] == self.name), None
        )
        if not check or check["id"] != current["id"]:
            raise RuntimeError("Output changed during recovery")
        self.command("output", "remove", self.name)
        for _ in range(12):
            if all(m["name"] != self.name for m in self.query("monitors", "all")):
                break
            time.sleep(0.06)
        else:
            raise RuntimeError("Compositor has not confirmed output removal")
        self.owned = False
        print("Recovered windows and removed", self.name, flush=True)
