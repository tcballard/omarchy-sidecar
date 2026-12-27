// One request per frame. Bind once to the exact virtual wl_output.
#define _GNU_SOURCE
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <sys/resource.h>
#include <arpa/inet.h>
#include <jpeglib.h>
#include <wayland-client.h>
#include "copy.h"

enum { W = 1024, H = 768 };
static struct wl_shm *shm;
static struct zwlr_screencopy_manager_v1 *manager;
static struct wl_output *target;
static uint32_t target_id;
static const char *wanted;
static struct wl_buffer *buffer;
static unsigned char *pixels;
static uint32_t line, format;
static bool done, inverted;

static void fail(const char *s) {
    fprintf(stderr, "Sidecar capture: %s\n", s);
    exit(1);
}
static void geometry(void *d, struct wl_output *o, int32_t x, int32_t y, int32_t pw, int32_t ph,
                     int32_t sub, const char *make, const char *model, int32_t t) {}
static void mode(void *d, struct wl_output *o, uint32_t flags, int32_t w, int32_t h,
                 int32_t refresh) {}
static void complete(void *d, struct wl_output *o) {}
static void scale(void *d, struct wl_output *o, int32_t k) {}
static void description(void *d, struct wl_output *o, const char *s) {}
static void match(void *d, struct wl_output *o, const char *name) {
    if (strcmp(name, wanted))
        return;
    if (target && target != o)
        fail("duplicate output");
    target = o;
    target_id = (uint32_t)(uintptr_t)d;
}
static void add(void *d, struct wl_registry *r, uint32_t id, const char *type, uint32_t version) {
    if (!strcmp(type, "wl_shm"))
        shm = wl_registry_bind(r, id, &wl_shm_interface, 1);
    if (!strcmp(type, "zwlr_screencopy_manager_v1"))
        manager = wl_registry_bind(r, id, &zwlr_screencopy_manager_v1_interface, 1);
    if (!strcmp(type, "wl_output") && version >= 4) {
        static const struct wl_output_listener listener = {geometry, mode,  complete,
                                                           scale,    match, description};
        struct wl_output *o = wl_registry_bind(r, id, &wl_output_interface, 4);
        wl_output_add_listener(o, &listener, (void *)(uintptr_t)id);
    }
}
static void remove_output(void *d, struct wl_registry *r, uint32_t id) {
    if (target && id == target_id)
        fail("output disappeared");
}
static void copy(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t fmt, uint32_t w, uint32_t h,
                 uint32_t stride) {
    if (w != W || h != H || stride < W * 4 || stride > W * 8)
        fail("unexpected mode");
    if (fmt != WL_SHM_FORMAT_XRGB8888 && fmt != WL_SHM_FORMAT_ARGB8888 &&
        fmt != WL_SHM_FORMAT_XBGR8888 && fmt != WL_SHM_FORMAT_ABGR8888)
        fail("unsupported pixel format");
    if (!buffer) {
        line = stride;
        format = fmt;
        int fd = memfd_create("sidecar-source", MFD_CLOEXEC);
        if (fd < 0 || ftruncate(fd, line * H))
            fail("memfd failed");
        pixels = mmap(NULL, line * H, PROT_READ, MAP_SHARED, fd, 0);
        if (pixels == MAP_FAILED)
            fail("mmap failed");
        struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, line * H);
        buffer = wl_shm_pool_create_buffer(pool, 0, W, H, line, fmt);
        wl_shm_pool_destroy(pool);
        close(fd);
    }
    if (line != stride || format != fmt)
        fail("output format changed");
    zwlr_screencopy_frame_v1_copy(f, buffer);
}
static void flags(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t val) {
    inverted = (val & ZWLR_SCREENCOPY_FRAME_V1_FLAGS_Y_INVERT) != 0;
}
static void ready(void *d, struct zwlr_screencopy_frame_v1 *f, uint32_t hi, uint32_t lo,
                  uint32_t n) {
    done = true;
}
static void failed(void *d, struct zwlr_screencopy_frame_v1 *f) {
    fail("permission denied or frame unavailable");
}
static void encode(void) {
    struct jpeg_compress_struct c;
    struct jpeg_error_mgr e;
    c.err = jpeg_std_error(&e);
    jpeg_create_compress(&c);
    unsigned char *data = NULL;
    unsigned long size = 0;
    jpeg_mem_dest(&c, &data, &size);
    c.image_width = W;
    c.image_height = H;
    c.input_components = 4;
    c.in_color_space = (format == WL_SHM_FORMAT_XRGB8888 || format == WL_SHM_FORMAT_ARGB8888)
                           ? JCS_EXT_BGRX
                           : JCS_EXT_RGBX;
    jpeg_set_defaults(&c);
    jpeg_set_quality(&c, 83, TRUE);
    c.comp_info[0].h_samp_factor = c.comp_info[0].v_samp_factor = 1;
    jpeg_start_compress(&c, TRUE);
    while (c.next_scanline < H) {
        JSAMPROW p = pixels + line * (inverted ? H - 1 - c.next_scanline : c.next_scanline);
        jpeg_write_scanlines(&c, &p, 1);
    }
    jpeg_finish_compress(&c);
    jpeg_destroy_compress(&c);
    uint32_t len = htonl(size);
    if (fwrite(&len, 4, 1, stdout) != 1 || fwrite(data, size, 1, stdout) != 1 || fflush(stdout))
        exit(1);
    free(data);
}
int main(int argc, char **argv) {
    if (argc != 2)
        fail("expected one output name");
    wanted = argv[1];
    struct wl_display *display = wl_display_connect(NULL);
    if (!display)
        fail("no Wayland display");
    struct wl_registry *r = wl_display_get_registry(display);
    static const struct wl_registry_listener registry = {add, remove_output};
    wl_registry_add_listener(r, &registry, NULL);
    if (wl_display_roundtrip(display) < 0 || wl_display_roundtrip(display) < 0 || !target ||
        !manager || !shm)
        fail("no named output, screencopy or shm");
    while (getchar() == 'F') {
        done = inverted = false;
        static const struct zwlr_screencopy_frame_v1_listener frames = {copy, flags, ready, failed};
        struct zwlr_screencopy_frame_v1 *frame =
            zwlr_screencopy_manager_v1_capture_output(manager, 1, target);
        zwlr_screencopy_frame_v1_add_listener(frame, &frames, NULL);
        while (!done)
            if (wl_display_dispatch(display) < 0)
                fail("Wayland disconnected");
        zwlr_screencopy_frame_v1_destroy(frame);
        encode();
    }
    struct rusage u;
    getrusage(RUSAGE_SELF, &u);
    double cpu =
        u.ru_utime.tv_sec + u.ru_stime.tv_sec + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1e6;
    fprintf(stderr, "sender cpu_s=%.3f rss_peak_KiB=%ld\n", cpu, u.ru_maxrss);
    wl_display_disconnect(display);
    return 0;
}
