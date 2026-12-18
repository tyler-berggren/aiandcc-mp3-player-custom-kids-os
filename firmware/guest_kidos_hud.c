// Stage 8 guest bank 16: HUD / overlay rendering (no disk access).
//   HUD_PROGRESS: Now Playing progress bar + elapsed / counter / duration (y 282..304)
//   HUD_SHUFFLE:  Top-left mint shuffle badge in Now Playing
#include "guest_kidos.h"

typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);
static const uint8_t *font5x7(void);
static unsigned fmt_num(uint8_t *buf, unsigned n);
static unsigned fmt_time(uint8_t *buf, unsigned sec);
static void blit_text(uint16_t *row, unsigned gy, unsigned x0, const uint8_t *glyphs, unsigned len, unsigned color);
static unsigned system(unsigned, unsigned, unsigned, unsigned);
enum { DARK_BG = 0x0842 };

// Glyph indices: 0..9='0'-'9', 10=':', 11='/', 12=' ', 13='S', 14='A', 15='C'
unsigned hud(unsigned op, struct kidos *s, uint16_t *row, uint16_t *rect) {
    if (op == HUD_POWEROFF) {
        // Record saved_id = 4 (EBOOK / Kid OS) in CONFIG.AP's 0x380000 VM slot so power-on boots straight into Kid OS.
        uint32_t *vm = (uint32_t *)row;
        for (unsigned i = 0; i < 128; ++i) vm[i] = 0;
        system((unsigned)vm, 0x380000, 20, 0x12);
        vm[0] = 0x000455aau;                          // magic 0x55aa, saved_id = 4 (EBOOK), mode = 0
        system((unsigned)vm, 0x380000, 0, 0x13);
        system(0, 0, 0, 9);                           // release nand.drv AFTER 0x380000 is flushed
        *(volatile uint32_t *)0xc0190418 &= ~0xffffu;
        volatile uint32_t *pad = (volatile uint32_t *)0xc01c005c;
        *pad = (*pad & ~0x1fu) | 0x40u;
        *(volatile uint32_t *)0xc01c0220 |= 0x400000u;  // backlight OFF
        *(volatile uint32_t *)0xc01c0200 &= ~0x800000u; // speaker OFF
        volatile uint32_t *pmu = (volatile uint32_t *)0xc0010000;
        pmu[0x2c / 4] = (pmu[0x2c / 4] & ~0x1c0u) | 0x80u;
        system(500, 0, 0, 0x1e);
        pmu[0x24 / 4] = 0x15u;                        // enable ONOFF/DC5V wake
        system(500, 0, 0, 0x1e);
        pmu[0x28 / 4] = 0x01f00e1fu;                  // clear pending wake flags
        system(500, 0, 0, 0x1e);
        pmu[0x20 / 4] &= ~2u;                         // S1 rail off
        system(500, 0, 0, 0x1e);
        pmu[0x20 / 4] &= ~1u;                         // main LDO off (matches CONFIG.AP 0x4380..0x43f2)
        system(500, 0, 0, 0x1e);
        return 1;
    }
    if (op == HUD_POWERBAR) {
        unsigned pwr = s->pwr_ticks >= 15;
        unsigned w = pwr ? (s->pwr_ticks - 15u) * 240u / 100u : s->bar ? s->volume * 240u / 31u : 0;
        if (w > 240) w = 240;
        unsigned fg = pwr ? __builtin_bswap16(0xf800) : 0xffff;
        unsigned bg = __builtin_bswap16(s->view == NOW ? s->bg : 0x18e6);
        rect[0] = 0; rect[1] = 0; rect[2] = 240; rect[3] = 4;
        ((window_fn)0x119bd9)(rect, 0, 0);
        for (unsigned x = 0; x < 240; ++x) row[x] = x < w ? fg : bg;
        for (unsigned y = 0; y < 4; ++y) ((pixels_fn)0x1197d5)(row, 240, 0);
        return 1;
    }
    if (op == HUD_BATTERY) {
        if (!s->bat_low || s->view == SEARCH) return 1;
        unsigned bx = s->view == NOW ? 210 : 214, by = s->view == NOW ? 10 : 291;
        unsigned col = __builtin_bswap16(s->bat_low >= 2 ? 0xf800 : 0xfd20);
        unsigned bg = __builtin_bswap16(s->view == NOW ? DARK_BG : BACKGROUND);
        rect[0] = bx; rect[1] = by; rect[2] = 20; rect[3] = 10;
        ((window_fn)0x119bd9)(rect, 0, 0);
        for (unsigned dy = 0; dy < 10; ++dy) {
            for (unsigned dx = 0; dx < 20; ++dx) {
                unsigned on = (dx < 18 && (dy == 0 || dy == 9 || dx == 0 || dx == 17)) ||
                              (dx >= 18 && dy >= 3 && dy < 7) ||
                              (s->bat_low == 1 && dx >= 2 && dx < 6 && dy >= 2 && dy < 8);
                row[dx] = on ? col : bg;
            }
            ((pixels_fn)0x1197d5)(row, 20, 0);
        }
        return 1;
    }
    if (op == HUD_SHUFFLE) {
        if (!s->shuffle) return 1;
        uint8_t txt[3];
        txt[0] = 13;                                  // 'S'
        txt[1] = 12;
        txt[2] = s->shuffle == SHUF_ALL ? 14 : 15;    // 'A' or 'C'
        rect[0] = 8; rect[1] = 8; rect[2] = 32; rect[3] = 18;
        ((window_fn)0x119bd9)(rect, 0, 0);
        unsigned bg = __builtin_bswap16(DARK_BG), fg = __builtin_bswap16(HIGHLIGHT);
        for (unsigned dy = 0; dy < 18; ++dy) {
            for (unsigned dx = 0; dx < 32; ++dx) row[dx] = bg;
            if (dy >= 5 && dy < 12) blit_text(row, dy - 5, 7, txt, 3, fg);
            ((pixels_fn)0x1197d5)(row, 32, 0);
        }
        return 1;
    }
    // HUD_PROGRESS
    uint8_t left[8], mid[14], right[8];
    unsigned el = s->duration && s->elapsed > s->duration ? s->duration : s->elapsed;
    unsigned ln = fmt_time(left, el);
    unsigned rn = fmt_time(right, s->duration);
    unsigned mn = fmt_num(mid, s->track + 1);
    mid[mn++] = 12; mid[mn++] = 11; mid[mn++] = 12;
    mn += fmt_num(mid + mn, s->tracks);
    unsigned fill = s->duration ? (el * 220u) / s->duration : 0;
    if (fill > 220) fill = 220;
    rect[0] = 0; rect[1] = 282; rect[2] = 240; rect[3] = 38;
    ((window_fn)0x119bd9)(rect, 0, 0);
    unsigned bg = __builtin_bswap16(s->bg), trk = __builtin_bswap16(s->rail), fg = 0xffff;
    unsigned sub = __builtin_bswap16(0xd6da);
    for (unsigned dy = 0; dy < 38; ++dy) {
        for (unsigned x = 0; x < 240; ++x) row[x] = bg;
        if (dy < 5) {
            for (unsigned x = 0; x < 220; ++x) row[10 + x] = x < fill ? fg : trk;
        } else if (dy >= 12 && dy < 19) {
            unsigned gy = dy - 12;
            blit_text(row, gy, 10, left, ln, sub);
            blit_text(row, gy, 120 - mn * 3, mid, mn, sub);
            blit_text(row, gy, 230 - rn * 6, right, rn, sub);
        }
        ((pixels_fn)0x1197d5)(row, 240, 0);
    }
    return 1;
}

static unsigned fmt_num(uint8_t *buf, unsigned n) {
    uint8_t tmp[6];
    unsigned k = 0;
    do { tmp[k++] = n % 10; n /= 10; } while (n && k < 6);
    for (unsigned i = 0; i < k; ++i) buf[i] = tmp[k - 1 - i];
    return k;
}

static unsigned fmt_time(uint8_t *buf, unsigned sec) {
    unsigned k = fmt_num(buf, sec / 60);
    buf[k++] = 10;
    unsigned rem = sec % 60;
    buf[k++] = rem / 10;
    buf[k++] = rem % 10;
    return k;
}

static void blit_text(uint16_t *row, unsigned gy, unsigned x0, const uint8_t *glyphs, unsigned len, unsigned color) {
    const uint8_t *font = font5x7();
    for (unsigned i = 0; i < len; ++i) {
        unsigned g = glyphs[i];
        if (g < 16 && g != 12) {
            const uint8_t *cols = font + g * 5;
            for (unsigned c = 0; c < 5; ++c) {
                if ((cols[c] >> gy) & 1) row[x0 + i * 6 + c] = color;
            }
        }
    }
}

// 5x7 column-major bitmap font: 0-9, ':', '/', ' ', S, A, C (16 * 5 = 80 bytes).
__attribute__((naked, noinline)) static const uint8_t *font5x7(void) {
    __asm__(
        "adr r0, 1f\n bx lr\n .balign 4\n1:\n"
        ".byte 0x3e,0x51,0x49,0x45,0x3e, 0x00,0x42,0x7f,0x40,0x00, 0x42,0x61,0x51,0x49,0x46\n"
        ".byte 0x21,0x41,0x45,0x4b,0x31, 0x18,0x14,0x12,0x7f,0x10, 0x27,0x45,0x45,0x45,0x39\n"
        ".byte 0x3c,0x4a,0x49,0x49,0x30, 0x01,0x71,0x09,0x05,0x03, 0x36,0x49,0x49,0x49,0x36\n"
        ".byte 0x06,0x49,0x49,0x29,0x1e, 0x00,0x00,0x36,0x00,0x00, 0x20,0x10,0x08,0x04,0x02\n"
        ".byte 0x00,0x00,0x00,0x00,0x00, 0x46,0x49,0x49,0x49,0x31, 0x7e,0x11,0x11,0x11,0x7e\n"
        ".byte 0x3e,0x41,0x41,0x41,0x22\n"
        ".balign 2\n"
    );
}
__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
