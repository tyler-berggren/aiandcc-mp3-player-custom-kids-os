// Stage 7 guest bank 0: pick a cover, hear the song. Draws the first four
// playlist covers from KIDOS.ART, reads the catalog row of each playlist's first
// track from MUSIC.LIB, then gives the disk up, because the music engine has to
// mount it itself. Left, Right, Up and Down move a frame between the covers.
// The center button plays the framed cover's first track from its beginning
// through the player in bank 13. Back stops the engine and enters stock.
//
// The strip at the top reports: green playing on the speaker, yellow playing
// with the speaker left off for an earphone, red a refused request. Solid
// screens report a failure before the grid: magenta mount, red no pack,
// yellow bad pack, cyan no catalog.
// r0 = 480-byte row buffer, r1 = window rectangle holding 0, 0, 240, 320.
#include "grid.h"
#include "guest_play.h"

enum { LEFT = 4, CENTER = 5, RIGHT = 6, BACK = 128, UP = 130, DOWN = 131 };
typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);

static unsigned system(unsigned, unsigned, const char *, unsigned);          // svc 15, operation in r3
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);  // svc 17, operation on the stack
static const char *driver_name(void);
static const char *pack_name(void);
static const char *catalog_name(void);
static void box(uint16_t *row, uint16_t *rect, unsigned x, unsigned y, unsigned w, unsigned h, unsigned color);
static void frame(uint16_t *row, uint16_t *rect, unsigned tile, unsigned color);

void stage7(uint16_t *row, uint16_t *rect) {
    uint16_t *pair = row + 248;                       // 452 bytes after the row and rectangle
    struct selection *picks = (struct selection *)pair;              // once the covers are drawn
    struct player *player = (struct player *)(picks + 4);
    volatile uint32_t *entry = (volatile uint32_t *)0x202f98;
    uint32_t saved = *entry, header[8], first[4];
    unsigned count = 0;
    // Our code runs before the stock program registers itself. Without a
    // foreground entry in the task table the manager stops taking requests
    // after three seconds. Fill it as stock does: in use, e-book, foreground, queue 1.
    *entry = 0x01010401;
    box(row, rect, 0, 0, 240, 320, 0x4208);
    system(0, 0, driver_name(), 8);                   // install nand.drv, as stock does every time
    unsigned vfs = system(0, 7, 0, 0x29);             // mount the internal disk, stock id 7
    if (vfs == 0xffffffff) {
        box(row, rect, 0, 0, 240, 320, 0xf81f);
    } else {
        file(vfs, ':', 0, 0, 0);                      // change to the root, as stock does after mounting
        unsigned handle = file(vfs, (unsigned)pack_name(), 0, 0, 5);
        if (!handle) {
            box(row, rect, 0, 0, 240, 320, 0xf800);
        } else {
            header[0] = 0;
            file(vfs, 0, 0, handle, 0xb);
            file(vfs, (unsigned)header, 32, handle, 0xd);
            if (header[0] != 0x32415452 || header[2] < 2 || header[5] < 4) {   // "RTA2", two pairs, four playlists
                box(row, rect, 0, 0, 240, 320, 0xffe0);
            } else {
                // Each playlist record gives the byte offset of its packed
                // (cover, catalog row) pairs. Keep the row of its first track.
                for (unsigned i = 0; i < 4; ++i) {
                    uint32_t record[2];
                    uint16_t track[2];
                    file(vfs, 32 + 8 * i, 0, handle, 0xb);
                    file(vfs, (unsigned)record, 8, handle, 0xd);
                    file(vfs, record[0], 0, handle, 0xb);
                    file(vfs, (unsigned)track, 4, handle, 0xd);
                    first[i] = track[1];
                }
                ((window_fn)0x119bd9)(rect, 0, 0);
                for (unsigned y = 0; y < 320; ++y) {
                    unsigned half = y >= 160, line = y - 44 - half * 119;
                    if (line < 113) {
                        file(vfs, (header[1] + half * 113 + line) * 512, 0, handle, 0xb);
                        if (!file(vfs, (unsigned)pair, 452, handle, 0xd))
                            for (unsigned x = 0; x < 226; ++x) pair[x] = 0x1084;
                    }
                    kidos_home_line(row, pair, y, 4);
                    ((pixels_fn)0x1197d5)(row, 240, 0);
                }
                count = 4;
            }
            file(vfs, handle, 0, 0, 7);
        }
        if (count) {
            uint32_t *line = (uint32_t *)row;          // the row buffer is free between drawings
            for (unsigned x = 0; x < 226; ++x) pair[x] = 0;
            handle = file(vfs, (unsigned)catalog_name(), 0, 0, 5);
            for (unsigned i = 0; handle && i < 4; ++i) {
                file(vfs, 512 + 256 * first[i], 0, handle, 0xb);
                if (file(vfs, (unsigned)line, 256, handle, 0xd) != 256 || line[37] != 0x33504d) {   // "MP3"
                    file(vfs, handle, 0, 0, 7);
                    handle = 0;
                    break;
                }
                picks[i].flags = 7;                   // the disk id the engine expects in a location
                picks[i].extension = line[37];
                picks[i].parent = line[39];
                picks[i].offset = line[40];
                for (unsigned k = 0; k < 19; ++k) picks[i].path[k] = line[42 + k];
            }
            if (handle) {
                file(vfs, handle, 0, 0, 7);
            } else {
                count = 0;
                box(row, rect, 0, 0, 240, 320, 0x07ff);
            }
        }
        system(vfs, 0, 0, 0x2a);                      // the engine mounts the disk itself; keep the driver
    }

    unsigned chosen = 0;
    if (count) frame(row, rect, chosen, 0x7fdb);
    for (;;) {
        *(volatile uint32_t *)0xc003001c |= 1;        // watchdog, in case the manager is busy
        uint32_t packet = 0;
        if (system(4, (unsigned)&packet, 0, 25)) {
            system(2, 0, 0, 49);
            continue;
        }
        if ((packet & 0x00ff00ff) || packet >> 24 != 0x04) continue;         // act on a release
        unsigned key = packet >> 8 & 255, next = chosen;
        if (key == BACK) break;
        if (!count) continue;
        if (key == LEFT || key == RIGHT) next = chosen ^ 1;
        if (key == UP || key == DOWN) next = chosen ^ 2;
        if (next != chosen) {
            frame(row, rect, chosen, 0x1084);
            frame(row, rect, chosen = next, 0x7fdb);
        }
        if (key == CENTER) {
            box(row, rect, 0, 0, 240, 8, 0x001f);     // blue: asked
            unsigned result = PLAYER(PLAY, picks + chosen, player, row);
            box(row, rect, 0, 0, 240, 8, result == 1 ? 0x07e0 : result == 2 ? 0xffe0 : 0xf800);
        }
    }
    PLAYER(STOP, 0, player, row);
    system(0, 0, 0, 9);                               // release the driver
    *entry = saved;                                   // the stock program registers itself next
    for (unsigned x = 0; x < 226; ++x) pair[x] = 0;   // the stock program expects zeroed data
    rect[0] = rect[1] = 0;
    rect[2] = 240;
    rect[3] = 320;
}

static void box(uint16_t *row, uint16_t *rect, unsigned x, unsigned y, unsigned w, unsigned h, unsigned color) {
    rect[0] = x;
    rect[1] = y;
    rect[2] = w;
    rect[3] = h;
    for (unsigned i = 0; i < w; ++i) row[i] = __builtin_bswap16(color);
    ((window_fn)0x119bd9)(rect, 0, 0);
    for (unsigned i = 0; i < h; ++i)
        ((pixels_fn)0x1197d5)(row, w, 0);
}

// The three-pixel border kidos_home_line leaves around a tile.
static void frame(uint16_t *row, uint16_t *rect, unsigned tile, unsigned color) {
    unsigned x = 1 + (tile & 1) * 119, y = 41 + (tile >> 1) * 119;
    box(row, rect, x, y, 119, 3, color);
    box(row, rect, x, y + 116, 119, 3, color);
    box(row, rect, x, y + 3, 3, 113, color);
    box(row, rect, x + 116, y + 3, 3, 113, color);
}

// The kernel returns from a service call through LR.
__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, const char *c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static unsigned file(unsigned vfs, unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #17\n bx lr");
}
__attribute__((naked, noinline)) static const char *driver_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"nand.drv\"\n .balign 2");
}
// A plain name is compared with the raw 11-byte directory entry: padded 8.3 form.
__attribute__((naked, noinline)) static const char *pack_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDOS   ART\"\n .balign 2");
}
__attribute__((naked, noinline)) static const char *catalog_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"MUSIC   LIB\"\n .balign 2");
}
