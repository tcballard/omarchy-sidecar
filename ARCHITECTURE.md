# Architecture

The XPS runs the standalone Python controller. It checks the Hyprland session and layout, creates a unique headless monitor to the right of the laptop and checks its identity before sharing. The C sender captures that output using Wayland screencopy. An optional grim and Pillow path can provide the same JPEG stream.

The XPS opens an SSH session to the tablet’s existing desktop account. Each frame carries a four-byte big-endian length followed by a JPEG. A zero length requests blanking. The host waits for a single-byte viewer acknowledgement before requesting another frame. The ARM64 C viewer decodes into Wayland shared memory and centres the 4:3 surface. The tablet cannot send host input through this protocol.

The controller stores a local pairing marker per user and address. Its session lock and controls live under XDG_RUNTIME_DIR. Shutdown closes the stream and checks window evacuation before removing the owned monitor. See [setup and recovery](README.md) and [test limitations](TESTS.md).
