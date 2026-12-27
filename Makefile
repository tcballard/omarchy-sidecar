CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Wno-unused-parameter
PROTOCOLS ?= /usr/share/wayland-protocols/stable
JPEG ?= -ljpeg
WAYLAND ?= -lwayland-client
BUILD = build
all: $(BUILD)/sidecar-view $(BUILD)/sidecar-send
$(BUILD)/xdg.c: $(PROTOCOLS)/xdg-shell/xdg-shell.xml
	mkdir -p $(BUILD)
	wayland-scanner client-header $< $(BUILD)/xdg.h
	wayland-scanner private-code $< $@
$(BUILD)/vp.c: $(PROTOCOLS)/viewporter/viewporter.xml
	mkdir -p $(BUILD)
	wayland-scanner client-header $< $(BUILD)/vp.h
	wayland-scanner private-code $< $@
$(BUILD)/sidecar-view: viewer.c $(BUILD)/xdg.c $(BUILD)/vp.c
	$(CC) $(CFLAGS) $(CPPFLAGS) -I$(BUILD) $^ $(LDFLAGS) $(WAYLAND) $(JPEG) -o $@
test:
	python3 -m unittest discover -s tests -v
clean:
	rm -rf build
.PHONY: all clean test

$(BUILD)/copy.c: wlr-screencopy-unstable-v1.xml
	mkdir -p $(BUILD)
	wayland-scanner client-header $< $(BUILD)/copy.h
	wayland-scanner private-code $< $@
$(BUILD)/sidecar-send: sender.c $(BUILD)/copy.c
	$(CC) $(CFLAGS) $(CPPFLAGS) -I$(BUILD) $^ $(LDFLAGS) $(WAYLAND) $(JPEG) -o $@
