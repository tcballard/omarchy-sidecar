# v0.0.1 test record

## What ran

On 27 December 2026 the isolated demo moved an actual Foot terminal off the right of a Sway desktop while a separate clock kept running. A virtual pointer pressed the title bar, moved in 18 steps and released. Host-side keyboard events typed new commands in the moved Bash shell. Its window ID stayed 8, Foot PID stayed 461 and Bash PID stayed **498** before, during and after the move. Pause produced a completely black receiver image. Resume restored the terminal. On End the viewer disconnected, the window came home and the temporary output disappeared. A further command ran in the same shell. The unrelated output retained its exact rectangle, scale and pixels.

The five PNGs in evidence are direct grim captures of the running test. 01–03 show both host outputs in their logical coordinates, 04 is the independent ARM64 viewer surface captured on the receiver compositor, and 05 is the recovered host. The receiver's mean absolute RGB difference from its source was 0.712 on a 0–255 scale. The accompanying silent video places the two concurrently recorded wf-recorder feeds side by side in real time, with labels and scaling for playback. It uses the primary host output on the left and the decoded viewer on the right. The captures are not synchronised well enough to measure latency.

## Method and limits

- Debian 13 x86-64 cloud guest, Intel Xeon Platinum 8573C as reported by Linux, software Pixman rendering, Sway 1.10.1, wlroots 0.18.2, Foot 1.21.0. Two isolated compositor processes. The environment disallows binding named Unix sockets, so a lab build of Sway accepted inherited socket pairs for Wayland and IPC. Normal rendering, input, output and window operations ran in Sway. The test below uses standard Sway sockets on an unrestricted machine.
- Laptop 1600 × 1000 at scale 1.25, logical 1280 × 800. Independent 1024 × 768 output at (1280, 0), 20 fps target. Additional 640 × 480 output below the laptop. The production C sender requested only the temporary output. Acknowledged baseline JPEG quality 83, full chroma, at most one outstanding frame.
- Frame bytes traversed a real host-key-checked OpenSSH loopback echo process before entering the viewer. Viewer status bytes returned over a pipe. This exercised encryption and flow control locally. Physical use launches the viewer directly through the SSH command and carries both directions through SSH. The Wi-Fi route, remote login environment and actual SSH launch still require the machines.
- The ARM64 run used the packaged viewer with QEMU user emulation and AArch64 Debian libraries. The native comparison used an x86-64 build of the same C source. Both ran the drag demo. Only the emulated run also recorded both outputs. The figures describe different lab workloads, not a prediction of A8 speed.

| Drag test | Native x86-64 | ARM64 via QEMU, recorded |
|---|---:|---:|
| Duration including pause | 9.256 s | 12.481 s |
| Acknowledged frames | 165 | 148 |
| Active frames/s, pause excluded | 19.11 | 12.63 |
| Missed 50 ms capture slots | 8 | 82 |
| Stale frames discarded on host | 0 | 1 |
| Buffer drops on viewer | 0 | 0 |
| JPEG payload | 7,898,610 B | 6,177,369 B |
| Mean viewer decode | 3.338 ms | 55.735 ms |
| Host controller CPU / peak RSS | 1.597 s / 32,728 KiB | 2.431 s / 32,732 KiB |
| Capture helper CPU / peak RSS | 0.949 s / 19,192 KiB | 1.120 s / 19,156 KiB |
| Viewer CPU / peak RSS | 0.616 s / 19,192 KiB | 8.302 s / 22,560 KiB |

CPU means process user plus system seconds. Controller measurements include the test driver and completed helpers, excluding the still-running capture process, SSH and compositors. Peak RSS uses Linux getrusage, which can include inherited process high-water marks. Do not add the peaks. Acknowledgements count submitted buffers, not panel refreshes. Missed slots are skipped before capture. Neither a skipped slot nor an intentional pause represents a lost network packet.

## Other checks

- **18 Python tests passed.** Includes Hyprland command fixtures for Lua and legacy dispatch, failed capture, locked and unknown state, overlapping or replaced outputs, missing home monitor, recovery ordering, local probe, 20 create/remove cycles, controls, offline revocation and rejected reconnect. No live Hyprland ran. The adapter was checked against the 0.57.2 source interfaces.
- **Six native integration cases passed.** Drag demo, landscape and portrait centring, killed viewer, injected lock signal, stalled SSH relay and a steady run. In each fault case a real window was on the extension and returned before output removal. The relay stall triggered watchdog blanking and an acknowledgement timeout. This simulates a network interruption. A physical lock and actual Wi-Fi loss are unverified.
- **Both ARM64 integration cases passed.** Drag demo and centring. After rotation, the nonblack viewport measured (160, 0)–(1120, 720) on 1280 × 720 and (0, 224)–(768, 800) on 768 × 1024. This corrected an earlier left-alignment issue.
- Unauthorised edge taps, scroll, keyboard, clipboard and invalid status bytes were rejected by the host parser. There is no tablet input grant or gesture mapping. Deployment was separately exercised in a temporary home with local architecture detection and the execution step adapted for QEMU. The optional desktop entry passed desktop-file-validate and removal.
- The source of truth for these counts is in evidence/*.log. The included version does not require an internet connection during use.

## Reproduce on an isolated Linux desktop

Run as a regular user with Sway 1.10.1 or compatible, wlroots with headless support, swaybg, grim, wtype, wlrctl, Foot, Python, Pillow and the build dependencies in README.md. Do not run under Python optimisation, which disables assertions.

```bash
make clean && make && make test
python3 tests/isolated.py --sender build/sidecar-send demo letterbox crash lock loss run
# Optional ARM64 test with qemu-user and an AArch64 sysroot
python3 tests/isolated.py --sender bin/sidecar-send-amd64 \
  --viewer "qemu-aarch64 -L $SYSROOT bin/sidecar-view-arm64" demo letterbox
```

The harness normally uses local pipes. To test the relay stall with SSH, set LOOP_SSH to an already authorised, key-verified loopback command ending in cat, for example `ssh -T -oBatchMode=yes -oStrictHostKeyChecking=yes localhost cat`. Without this variable the loss case suspends the viewer instead. To capture simultaneous feeds, install wf-recorder and set RECORD=1 for the demo. Use --dest with a fresh directory. Omitting --sender exercises the slower grim fallback.

## On the XPS and iPad

Run the README setup, then verify the layout with `hyprctl -j monitors`. Compare it to the preflight layout. Confirm the Wi-Fi route and independent contents with the clock and shell PID. Repeat the sequence after Pause, End, receiver close, a deliberate Wi-Fi interruption on the tablet and an XPS session lock. Confirm that the old viewer has no live desktop after lock or unlock. Test revoke while live, then attempt connect before re-deploying. Inspect reported frame, decode and memory statistics on the actual A8. Film the physical screens and a key press together at high frame rate to measure input-to-display latency separately. Do not increase resolution before measuring. Keep any cable required for Orchard boot, storage or power connected throughout.
