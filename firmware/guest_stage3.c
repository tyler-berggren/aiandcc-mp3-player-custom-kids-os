// Stage 3 guest bank: buttons. Loaded as foreground bank 0 and called from
// the resident stub before the stock e-book entry. Each key press paints the
// screen a color. Back, forty events or about a minute of silence ends it.
// r0 = 480-byte row buffer, r1 = window rectangle holding 0, 0, 240, 320.
#include <stdint.h>

enum { LEFT = 4, PLAY = 5, RIGHT = 6, NOTE = 10, BACK = 128, UP = 130, DOWN = 131, MENU = 3 };
typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);

static unsigned service(unsigned, void *, unsigned, unsigned);
static void fill(uint16_t *row, uint16_t *rect, unsigned color, unsigned bits);

void stage3(uint16_t *row, uint16_t *rect) {
    unsigned events = 0, idle = 0;
    fill(row, rect, 0x4208, 0x100);                       // gray: ready
    while (events < 40 && idle < 3000) {
        *(volatile uint32_t *)0xc003001c |= 1;            // the manager is waiting on us
        uint32_t packet = 0;
        if (service(4, &packet, 0, 25)) {                 // key queue empty
            service(2, 0, 0, 49);                         // sleep two ticks
            ++idle;
            continue;
        }
        idle = 0;
        unsigned key = packet >> 8 & 255, phase = packet >> 24;
        if (packet & 0x00ff00ff) continue;                // not a plain key packet
        if (key == BACK && phase == 0x04) break;
        if (phase != 0x20) continue;                      // paint on press only
        ++events;
        unsigned color = key == LEFT ? 0xf800 : key == RIGHT ? 0x001f : key == UP ? 0xffff :
                         key == DOWN ? 0xffe0 : key == PLAY ? 0x07e0 : key == NOTE ? 0x07ff :
                         key == MENU ? 0xf81f : key == BACK ? 0x0000 : 0x10000;
        fill(row, rect, color & 0xffff, color >> 16 ? key : 0x100);
    }
}

// Solid color, or for an unexpected key its code as eight stripes, bit 7 on the left.
static void fill(uint16_t *row, uint16_t *rect, unsigned color, unsigned bits) {
    for (unsigned x = 0; x < 240; ++x) {
        unsigned pixel = color;
        if (bits < 0x100) pixel = bits >> (7 - x / 30) & 1 ? 0xffff : 0x8000;
        row[x] = __builtin_bswap16(pixel);
    }
    ((window_fn)0x119bd9)(rect, 0, 0);
    for (unsigned y = 0; y < 320; ++y)
        ((pixels_fn)0x1197d5)(row, 240, 0);
}

// SVC 15 with the operation in r3. The kernel returns through LR.
__attribute__((naked, noinline)) static unsigned service(unsigned a, void *b, unsigned c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
