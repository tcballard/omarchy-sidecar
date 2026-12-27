"""Bounded, acknowledged JPEG transport. The receiver can send status bytes only."""

import io
import os
import resource
import select
import struct
import subprocess as sp
import time


def capture(name, launch=sp.check_output):
    from PIL import Image

    pixels = launch(["grim", "-c", "-o", name, "-s", "1", "-t", "ppm", "-"], timeout=1)
    with Image.open(io.BytesIO(pixels)) as frame:
        if frame.size != (1024, 768) or frame.format != "PPM":
            raise RuntimeError("Capture dimensions changed")
        buf = io.BytesIO()
        frame.save(buf, "JPEG", quality=83, subsampling=0)
        return buf.getvalue()


def check_ack(pipe, allowed, timeout):
    if not select.select([pipe], [], [], timeout)[0]:
        raise TimeoutError("Receiver timed out")
    ack = os.read(pipe.fileno(), 1)
    if not ack or ack not in allowed:
        raise RuntimeError("Receiver closed or protocol mismatch")
    return ack


def packet(proc, jpeg):
    view = memoryview(struct.pack("!I", len(jpeg)) + jpeg)
    end = time.monotonic() + 1.5
    while view:
        if not select.select([], [proc.stdin], [], max(0, end - time.monotonic()))[1]:
            raise TimeoutError("Receiver stopped reading")
        view = view[os.write(proc.stdin.fileno(), view) :]
    return check_ack(
        proc.stdout, b"FD" if jpeg else b"B", max(0, end - time.monotonic())
    )


def close(proc):
    if not proc:
        return
    try:
        if proc.poll() is None:
            # Discard the current surface before any window recovery starts.
            try:
                os.write(proc.stdin.fileno(), bytes(4))
            except OSError:
                pass
        proc.stdin.close()
        proc.wait(timeout=0.45)
    except (sp.TimeoutExpired, OSError):
        proc.terminate()
        try:
            proc.wait(timeout=0.5)
        except sp.TimeoutExpired:
            proc.kill()
            proc.wait()
    finally:
        proc.stdout.close()


def usage():
    return [
        resource.getrusage(r) for r in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    ]


def stream(desk, viewer, state, grab=capture, fps=20):
    os.set_blocking(viewer.stdin.fileno(), False)
    check_ack(viewer.stdout, b"R", 8)
    desk.guard()
    print(f"Live   {desk.name}   1024 × 768   {fps} fps target   view only", flush=True)
    clock = time.monotonic
    start = due = clock()
    paused_seconds = 0.0
    frames = skipped = dropped = sent = 0
    paused = False
    initial = usage()
    try:
        while True:
            status = state()
            if status == "end":
                break
            if status == "pause":
                desk.unlocked()
                packet(viewer, b"")
                if not paused:
                    paused_at = clock()
                    print("Paused • display blank", flush=True)
                paused = True
                time.sleep(0.15)
                continue
            if paused:
                print("Resumed", flush=True)
                due, paused = clock(), False
                paused_seconds += due - paused_at
            delay = due - clock()
            if delay > 0:
                time.sleep(min(0.02, delay))
                continue
            t = clock()
            # Skip old presentation slots. At most one JPEG in flight; no backlog.
            late = int((t - due) * fps)
            skipped += late
            due += (late + 1) / fps
            jpeg = grab(desk.name)
            desk.guard()
            if state() != "live":
                continue
            if clock() - t > 0.25:
                dropped += 1
                continue
            ack = packet(viewer, jpeg)
            frames += int(ack == b"F")
            dropped += int(ack == b"D")
            sent += len(jpeg)
    finally:
        after = usage()
        cpu = sum(
            b.ru_utime + b.ru_stime - a.ru_utime - a.ru_stime
            for a, b in zip(initial, after)
        )
        elapsed = clock() - start
        live = elapsed - paused_seconds - (clock() - paused_at if paused else 0)
        print(
            f"host fps={frames / max(0.001, live):.2f} frames={frames} skipped_slots={skipped} dropped={dropped} bytes={sent} "
            f"elapsed_s={elapsed:.3f} cpu_s={cpu:.3f} rss_peak_KiB={after[0].ru_maxrss} "
            f"child_peak_KiB={after[1].ru_maxrss}",
            flush=True,
        )


def session(desk, launch, state, grab=capture, fps=20):
    desk.preflight()
    viewer = None
    try:
        desk.create()
        grab(desk.name)  # verify permission locally before opening a stream
        desk.guard()
        if state() == "end":
            return
        viewer = launch()
        stream(desk, viewer, state, grab, fps)
    finally:
        try:
            close(viewer)
        finally:
            desk.cleanup()


class Sender:
    """Request one frame only after the previous one was acknowledged."""

    def __init__(self, binary, launch=sp.Popen):
        self.binary = binary
        self.launch = launch
        self.proc = None
        self.name = None

    def read(self, n, deadline):
        buf = bytearray()
        while len(buf) < n:
            if not select.select(
                [self.proc.stdout], [], [], max(0, deadline - time.monotonic())
            )[0]:
                raise TimeoutError("Capture stalled")
            part = os.read(self.proc.stdout.fileno(), n - len(buf))
            if not part:
                raise RuntimeError(
                    "Capture stopped. Check compositor permissions or try --grim."
                )
            buf.extend(part)
        return buf

    def __call__(self, name):
        if self.proc is None:
            self.name = name
            self.proc = self.launch(
                [str(self.binary), name], stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0
            )
        if name != self.name:
            raise RuntimeError("Output changed")
        self.proc.stdin.write(b"F")
        deadline = time.monotonic() + 1.2
        (n,) = struct.unpack("!I", self.read(4, deadline))
        if not 0 < n <= 4 * 1024 * 1024:
            raise RuntimeError("Unexpected JPEG length")
        return self.read(n, deadline)

    def close(self):
        if self.proc is not None:
            self.proc.stdin.close()
            self.proc.stdout.close()
            try:
                self.proc.wait(timeout=0.25)
            except sp.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
