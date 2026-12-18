// Stage 4 guest bank: read a file. Mounts the internal disk the way the stock
// file selector does, opens KIDOS.ART in the root by name, and draws the first
// page of four covers from it. Then waits for Back or about thirty seconds.
// Solid colors report a failure: magenta mount, red open, yellow bad header.
// r0 = 480-byte row buffer, r1 = window rectangle holding 0, 0, 240, 320.
#include "grid.h"

enum { BACK = 128 };
typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);

static unsigned system(unsigned, unsigned, const char *, unsigned);          // svc 15, operation in r3
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);  // svc 17, operation on the stack
static const char *driver_name(void);
static const char *pack_name(void);
static void fill(uint16_t *row, uint16_t *rect, unsigned color);

void stage4(uint16_t *row, uint16_t *rect) {
    uint16_t *pair = row + 248;                       // 452 bytes after the row and rectangle
    uint32_t header[8];
    fill(row, rect, 0x4208);
    system(0, 0, driver_name(), 8);                   // install nand.drv, as stock does every time
#ifdef PROGRESS
    fill(row, rect, 0x0010);                          // navy: driver installed
#endif
    unsigned vfs = system(0, 7, 0, 0x29);             // mount the internal disk, stock id 7
    if (vfs == 0xffffffff) {
        fill(row, rect, 0xf81f);
    } else {
#ifdef PROGRESS
        fill(row, rect, 0x0200);                      // dark green: mounted
#endif
        file(vfs, ':', 0, 0, 0);                      // change to the root, as stock does after mounting
        unsigned handle = file(vfs, (unsigned)pack_name(), 0, 0, 5);
        if (!handle) {
            fill(row, rect, 0xf800);
        } else {
#ifdef PROGRESS
            fill(row, rect, 0x8000);                  // maroon: file open
#endif
            header[0] = 0;
            file(vfs, 0, 0, handle, 0xb);
            file(vfs, (unsigned)header, 32, handle, 0xd);
            if (header[0] != 0x32415452 || !header[2]) {          // "RTA2" and at least one pair
                fill(row, rect, 0xffe0);
            } else {
                ((window_fn)0x119bd9)(rect, 0, 0);
                for (unsigned y = 0; y < 320; ++y) {
                    unsigned half = y >= 160, line = y - 44 - half * 119;
                    if (line < 113) {
                        unsigned ok = half < header[2];
                        if (ok) {
                            file(vfs, (header[1] + half * 113 + line) * 512, 0, handle, 0xb);
                            ok = file(vfs, (unsigned)pair, 452, handle, 0xd);
                        }
                        if (!ok)
                            for (unsigned x = 0; x < 226; ++x) pair[x] = 0x1084;
                    }
                    kidos_home_line(row, pair, y, 4);
                    ((pixels_fn)0x1197d5)(row, 240, 0);
                }
            }
            file(vfs, handle, 0, 0, 7);
        }
    }
    for (unsigned idle = 0; idle < 1500; ++idle) {
        *(volatile uint32_t *)0xc003001c |= 1;        // the manager is waiting on us
        uint32_t packet = 0;
        if (system(4, (unsigned)&packet, 0, 25)) {
            system(2, 0, 0, 49);
            continue;
        }
        if (!(packet & 0x00ff00ff) && (packet >> 8 & 255) == BACK && packet >> 24 == 0x04) break;
    }
    if (vfs != 0xffffffff) system(vfs, 0, 0, 0x2a);   // unmount
    system(0, 0, 0, 9);                               // release the driver
    for (unsigned x = 0; x < 226; ++x) pair[x] = 0;   // the stock program expects zeroed data
}

static void fill(uint16_t *row, uint16_t *rect, unsigned color) {
    for (unsigned x = 0; x < 240; ++x) row[x] = __builtin_bswap16(color);
    ((window_fn)0x119bd9)(rect, 0, 0);
    for (unsigned y = 0; y < 320; ++y)
        ((pixels_fn)0x1197d5)(row, 240, 0);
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
__attribute__((naked, noinline)) static const char *pack_name(void) {
    // A plain name is compared with the raw 11-byte directory entry, so it must be the
    // padded 8.3 form. A UTF-16 name behind an FF FE mark only matches long-name entries,
    // and a file the Mac writes with an upper-case 8.3 name has none.
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDOS   ART\"\n .balign 2");
}
