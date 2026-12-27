#define _GNU_SOURCE
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <poll.h>
#include <errno.h>
#include <time.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>
#include <arpa/inet.h>
#include <jpeglib.h>
#include <wayland-client.h>
#include "xdg.h"
#include "vp.h"

enum { W = 1024, H = 768, SIZE = W * H * 4, LIMIT = 4 * 1024 * 1024 };
struct slot {
    struct wl_buffer *buffer;
    unsigned char *data;
    bool busy;
};
static struct slot slots[3], black;
static struct wl_display *display;
static struct wl_compositor *compositor;
static struct wl_shm *shm;
static struct wp_viewporter *porter;
static struct wp_viewport *viewport;
static struct xdg_wm_base *base;
static struct wl_surface *surface, *video;
static struct wl_subcompositor *sub;
static struct wl_subsurface *plane;
static struct wp_viewport *background;
static int full_w = W, full_h = H;
static bool configured, stopped, blank = true;
static int width = W, height = H;
static long frames, skips;
static double decode_ms;

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000.0 + t.tv_nsec / 1e6;
}
static void fail(const char *msg) {
    fprintf(stderr, "Sidecar: %s\n", msg);
    exit(1);
}
static void registry_add(void *data, struct wl_registry *r, uint32_t name, const char *iface,
                         uint32_t v) {
#define BIND(var, type)                                                                            \
    if (!strcmp(iface, #type))                                                                     \
    var = wl_registry_bind(r, name, &type##_interface, 1)
    BIND(compositor, wl_compositor);
    BIND(sub, wl_subcompositor);
    BIND(shm, wl_shm);
    BIND(porter, wp_viewporter);
    BIND(base, xdg_wm_base);
#undef BIND
}
static void registry_remove(void *d, struct wl_registry *r, uint32_t name) {}
static void ping(void *d, struct xdg_wm_base *b, uint32_t s) { xdg_wm_base_pong(b, s); }
static void release(void *d, struct wl_buffer *b) { ((struct slot *)d)->busy = false; }
static void alloc_slot(struct slot *s, int w, int h) {
    const int size = w * h * 4;
    int fd = memfd_create("sidecar", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, size))
        fail("cannot allocate shm");
    s->data = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (s->data == MAP_FAILED)
        fail("mmap failed");
    struct wl_shm_pool *p = wl_shm_create_pool(shm, fd, size);
    s->buffer = wl_shm_pool_create_buffer(p, 0, w, h, w * 4, WL_SHM_FORMAT_XRGB8888);
    static const struct wl_buffer_listener l = {release};
    wl_buffer_add_listener(s->buffer, &l, s);
    wl_shm_pool_destroy(p);
    close(fd);
}
static void present(struct slot *s) {
    blank = (s == &black);
    s->busy = true;
    wp_viewport_set_destination(viewport, width, height);
    wl_surface_attach(video, blank ? NULL : s->buffer, 0, 0);
    wl_surface_damage(video, 0, 0, width, height);
    wl_surface_commit(video);
    wl_surface_commit(surface);
    if (wl_display_flush(display) < 0 && errno != EAGAIN)
        stopped = true;
}
static void resize(void *d, struct xdg_toplevel *t, int32_t w, int32_t h, struct wl_array *states) {
    // Centre the 4:3 video explicitly, including when the receiver rotates.
    if (w >= 4 && h >= 3) {
        int k = w / 4 < h / 3 ? w / 4 : h / 3;
        full_w = w;
        full_h = h;
        width = k * 4;
        height = k * 3;
    }
}
static void close_view(void *d, struct xdg_toplevel *t) { stopped = true; }
static void configure(void *d, struct xdg_surface *s, uint32_t serial) {
    xdg_surface_ack_configure(s, serial);
    if (!configured)
        wl_surface_attach(surface, black.buffer, 0, 0);
    wp_viewport_set_destination(background, full_w, full_h);
    wl_surface_damage(surface, 0, 0, full_w, full_h);
    wl_subsurface_set_position(plane, (full_w - width) / 2, (full_h - height) / 2);
    wp_viewport_set_destination(viewport, width, height);
    wl_surface_commit(video);
    wl_surface_commit(surface);
    configured = true;
}
static void open_view(void) {
    display = wl_display_connect(NULL);
    if (!display)
        fail("cannot connect to the Orchard Wayland session");
    struct wl_registry *r = wl_display_get_registry(display);
    static const struct wl_registry_listener rl = {registry_add, registry_remove};
    wl_registry_add_listener(r, &rl, NULL);
    if (wl_display_roundtrip(display) < 0 || !compositor || !sub || !base || !porter || !shm)
        fail("requires wl_subcompositor, xdg-shell, wp_viewporter and wl_shm");
    static const struct xdg_wm_base_listener wm = {ping};
    xdg_wm_base_add_listener(base, &wm, NULL);
    surface = wl_compositor_create_surface(compositor);
    background = wp_viewporter_get_viewport(porter, surface);
    video = wl_compositor_create_surface(compositor);
    plane = wl_subcompositor_get_subsurface(sub, video, surface);
    viewport = wp_viewporter_get_viewport(porter, video);
    struct xdg_surface *x = xdg_wm_base_get_xdg_surface(base, surface);
    static const struct xdg_surface_listener sl = {configure};
    xdg_surface_add_listener(x, &sl, NULL);
    struct xdg_toplevel *t = xdg_surface_get_toplevel(x);
    static const struct xdg_toplevel_listener tl = {.configure = resize, .close = close_view};
    xdg_toplevel_add_listener(t, &tl, NULL);
    xdg_toplevel_set_title(t, "Omarchy Sidecar");
    xdg_toplevel_set_app_id(t, "dev.tcballard.Sidecar");
    xdg_toplevel_set_fullscreen(t, NULL);
    alloc_slot(&black, 1, 1);
    for (int i = 0; i < 3; i++)
        alloc_slot(&slots[i], W, H);
    wl_surface_commit(surface);
    while (!configured && !stopped)
        if (wl_display_dispatch(display) < 0)
            fail("Wayland configure failed");
}
static void decode(unsigned char *data, size_t n, unsigned char *out) {
    struct jpeg_decompress_struct c;
    struct jpeg_error_mgr err;
    c.err = jpeg_std_error(&err);
    jpeg_create_decompress(&c);
    jpeg_mem_src(&c, data, n);
    if (jpeg_read_header(&c, TRUE) != JPEG_HEADER_OK || c.image_width != W || c.image_height != H ||
        c.progressive_mode || c.num_components != 3)
        fail("invalid frame");
    c.out_color_space = JCS_EXT_BGRX;
    c.do_fancy_upsampling = FALSE;
    jpeg_start_decompress(&c);
    while (c.output_scanline < H) {
        JSAMPROW line = out + c.output_scanline * W * 4;
        if (!jpeg_read_scanlines(&c, &line, 1))
            fail("bad JPEG");
    }
    jpeg_finish_decompress(&c);
    jpeg_destroy_decompress(&c);
}
static unsigned char packet[LIMIT + 4];
static void ack(char state) {
    if (write(STDOUT_FILENO, &state, 1) != 1)
        stopped = true;
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--check")) {
        fprintf(stderr, "Sidecar 0.0.1  %zu-bit  libjpeg-turbo %d  XRGB8888  1024x768\n",
                sizeof(void *) * 8, LIBJPEG_TURBO_VERSION_NUMBER);
        return 0;
    }
    open_view();
    int fd = wl_display_get_fd(display);
    struct pollfd p[2] = {{fd, POLLIN, 0}, {STDIN_FILENO, POLLIN, 0}};
    size_t have = 0, need = 4;
    double start = now(), last = start;
    bool stalled = false;
    ack('R');
    while (!stopped) {
        if (wl_display_dispatch_pending(display) < 0)
            break;
        wl_display_flush(display);
        if (poll(p, 2, 25) < 0) {
            if (errno == EINTR)
                continue;
            break;
        }
        if (p[0].revents && wl_display_dispatch(display) < 0)
            break;
        if (now() - last > 700 && !blank) {
            present(&black);
            stalled = true;
        }
        if (now() - last > 3000)
            break;
        if (stalled && p[1].revents)
            break;
        if (!p[1].revents)
            continue;
        ssize_t got = read(0, packet + have, need - have);
        if (got <= 0)
            break;
        have += (size_t)got;
        if (have < need)
            continue;
        if (need == 4) {
            uint32_t size;
            memcpy(&size, packet, 4);
            size = ntohl(size);
            if (size > LIMIT)
                fail("oversized packet");
            if (size) {
                need += size;
                continue;
            }
            if (!blank)
                present(&black);
            ack('B');
        } else {
            struct slot *s = NULL;
            for (int i = 0; i < 3; i++)
                if (!slots[i].busy) {
                    s = &slots[i];
                    break;
                }
            if (s) {
                double a = now();
                decode(packet + 4, need - 4, s->data);
                decode_ms += now() - a;
                present(s);
                frames++;
                ack('F');
            } else {
                skips++;
                ack('D');
            }
        }
        last = now();
        have = 0;
        need = 4;
    }
    if (!blank)
        present(&black);
    wl_display_disconnect(display);
    struct rusage u;
    getrusage(RUSAGE_SELF, &u);
    double cpu =
        u.ru_utime.tv_sec + u.ru_stime.tv_sec + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1e6;
    fprintf(stderr,
            "viewer frames=%ld dropped=%ld mean_decode_ms=%.3f rss_peak_KiB=%ld cpu_s=%.3f "
            "elapsed_s=%.3f\n",
            frames, skips, frames ? decode_ms / frames : 0, u.ru_maxrss, cpu,
            (now() - start) / 1000);
    return 0;
}
