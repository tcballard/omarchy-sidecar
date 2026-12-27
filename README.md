<h1 align="center">Omarchy Sidecar</h1>

<p align="center">A wireless second screen for Omarchy · v0.0.1</p>

![A live terminal crossing the boundary between two isolated Wayland outputs](evidence/02-drag.png)

*Isolated Sway demo.* [On the ARM64 viewer](evidence/04-receiver.png) · [Back on the host](evidence/05-recovered.png) · [Test results](TESTS.md)

Extend a Hyprland session onto a landscape Orchard Linux tablet. The host owns the windows, focus, pointer and keyboard. The viewer displays only the new 1024 × 768 output. It requests full screen and fits 4:3 content inside the available space.

**Prototype.** Read TESTS.md for the isolated Sway proof. The XPS, Hyprland session, A8 and actual wireless link still need the checks below. No installer hooks, services, root access or monitor file edits.

## First connection

1. Boot Orchard normally and log into its Wayland session. Keep any required boot, power or storage cable connected. Use the tablet's Wi-Fi IP, not its USB address. Use a trusted private network with peer connectivity. Keep the XPS screen unlocked and the space immediately to the right of its built-in display clear.
2. Use existing SSH access to the **same non-root user** who owns the tablet desktop. Port 22, direct RFC1918 IPv4, known host key and a working default SSH key or agent are required. The app bypasses SSH config, disallows password prompts, forwarding and unknown or changed keys. If pairing for the first time, compare the fingerprint on the iPad console with the XPS prompt before trusting it. For example run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the tablet for an Ed25519 host key. Never accept a mismatched key. No SSH setup or Wi-Fi changes are automated.
3. Clone the repository and run the following as your Omarchy desktop user. Use the tablet's actual account and IPv4 address at the prompt.

```bash
git clone https://github.com/tcballard/omarchy-sidecar.git
cd omarchy-sidecar
sha256sum -c SHA256SUMS
./sidecar doctor
./sidecar probe
read -rp 'Orchard desktop user@Wi-Fi-IP > ' IPAD
ip route get "${IPAD#*@}"
ssh -F /dev/null -o StrictHostKeyChecking=yes -o BatchMode=yes "$IPAD" 'id -un; uname -m; echo "$XDG_RUNTIME_DIR"'
./sidecar deploy "$IPAD"
./sidecar doctor "$IPAD"
./sidecar connect "$IPAD"
```

The local probe briefly creates the temporary display, checks a single frame in memory and removes the display before opening any network connection. Confirm the route uses the wireless interface before deploying. The direct-link check also permits local Ethernet or USB for bench use. Deployment installs just the viewer in `~/.local/lib/omarchy-sidecar/0.0.1` on the tablet. It checks the transferred bytes and launches a codec probe before replacing that version. It writes an opt-in marker per user and IP under `$XDG_STATE_HOME/omarchy-sidecar` on the XPS, normally in `~/.local/state`. Host-key verification is still required on every connection. No receiver credentials are issued for access to the XPS.

**Requirements.** XPS x86-64, Python 3.10+, iproute2, OpenSSH, Hyprland with `hyprctl -j locked`, named headless output creation, wayland-utils and a Wayland capture protocol. Both included binaries require glibc 2.34+ and libwayland-client.so.0. The ARM64 viewer includes libjpeg-turbo, uses three 3 MiB shared-memory buffers and needs xdg-shell, wl_shm, wl_subcompositor and wp_viewporter. No browser, GL or video hardware decoding is required by the viewer.

## Demo and controls

Run `./clock` in a separate terminal and keep it visible on the Dell. Start another terminal, run `echo $$` and float it. Use your configured Hyprland window drag binding, usually Super + left drag, to move it off the right edge. If the binding differs, inspect `hyprctl binds`. Click the terminal using the Dell pointer and run `echo $$` again, then type a visible command. The clock should stay on the Dell. End Sidecar and check the same shell PID back on the laptop.

- In the controller terminal use **p**, **r** or **q**, then Enter. From any XPS terminal run `./sidecar pause`, `./sidecar resume` or `./sidecar end`. Pause blanks the tablet and leaves the monitor in place. End closes transport, moves mapped windows to the laptop's active workspace and removes the session output. Floating windows may overlap. Original tiling and placement are not restored.
- `./sidecar revoke "$IPAD"` removes the local grant even offline. An active session sees this on its next control check. A fresh deploy is required. The tablet has no route to initiate a Sidecar session. Existing system SSH trust and account keys remain unchanged.
- `./launcher install` optionally adds **Omarchy Sidecar** to desktop launchers that honour Terminal=true. Keep the checkout in place at a path without spaces. `./sidecar menu` works in any terminal.
- If necessary, use `--output eDP-1` with doctor and connect or `--display wayland-0` with connect. Substitute the real names. Multiple Wayland sockets require explicit selection. Lower the capture target with `--fps 15` or `--fps 10`. For a compositor without compatible wl_output v4 and wlr-screencopy SHM support, try `--grim` on both doctor and connect, with grim and python-pillow installed. This still captures the named output only. The compositor may prompt for permission. Do not disable capture protections.
- The controller fails closed if lock state is unavailable, layout changes, capture fails or the receiver stops acknowledging. It checks lock state before each transmission. A detected lock ends the session, with no automatic resume. One frame may already be in flight. The receiver blanks after 700 ms of silence, then exits on further data or by 3 seconds. Host response time includes any outstanding capture or SSH operation. Measure actual lock-to-blank time on hardware before using sensitive material.
- The viewer sends only ready, displayed, dropped and blank status bytes. There is no tablet input, audio, clipboard or file-sharing channel. Touch confinement to one output has not been established on Hyprland. Keep all interaction on the XPS.
- Monitor setup is runtime-only. A uniquely named rule may remain in compositor memory until the next normal reload. Removal requires a matching session output, a present laptop and a successful window evacuation. If cleanup fails or the host process is forcibly killed, inspect `hyprctl -j monitors all` and `hyprctl -j clients`. Move remaining windows to the laptop first. Only then use `hyprctl output remove EXACT_SESSION_NAME` with the logged SIDECAR name. Never remove an unrelated output. Avoid changing the layout during a session.

## Build and verify

This repository includes stripped Linux binaries. For a native rebuild use a C compiler, make, wayland, wayland-protocols and libjpeg-turbo development files. Run the builds on their matching architecture or cross-build against a matching glibc sysroot. Do not replace the tablet executable with an x86-64 build.

```bash
make clean
make
make test     # needs Python and Pillow
# On x86-64 only, to select the rebuilt sender
install -m755 build/sidecar-send bin/sidecar-send-amd64
# On an ARM64 build host, copy build/sidecar-view back as bin/sidecar-view-arm64
```

For the same static JPEG linkage use `make JPEG=/path/to/target/libjpeg.a`. For a cross build run `make clean` then `make build/sidecar-view CC="aarch64-linux-gnu-gcc --sysroot=$SYSROOT" JPEG="$SYSROOT/usr/lib/aarch64-linux-gnu/libjpeg.a"` with target headers and libraries in the compiler's search path. Use the host wayland-scanner and protocol XML. The supplied binaries were built with GCC on Debian 13 using libjpeg-turbo 2.1.5 and Wayland 1.23.1. This software is based in part on the work of the Independent JPEG Group. See JPEG-NOTICE, README.ijg and the copyright in the screencopy protocol XML.

## Remove

End an active session first. In the source directory run the following, using the same target as before.

```bash
./sidecar uninstall "$IPAD"
./launcher remove
```

Uninstall clears the grant first and needs the tablet online to remove the viewer. If offline, revoke locally and retry uninstall when reachable. Repeat for each paired address, then remove the checkout. No compositor, boot, SSH or firewall settings need restoring.

## Credits

Created by Tom Ballard. [Starter and third-party credits](CREDITS.md) · [MIT licence](LICENSE)
