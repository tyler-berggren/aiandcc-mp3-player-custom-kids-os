// Stage 8 guest bank 0: full Kid OS browser in the e-book slot.
// Delegates Search to bank 17 (SEARCH_OP) and state/holds/sleep to bank 18 (ACT).
#include "guest_kidos.h"

enum { MENU = 3, QUIET = 7, LOUD = 9, NOTE = 10, LEFT = 4, CENTER = 5, RIGHT = 6, BACK = 128, UP = 130, DOWN = 131 };
typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);

static unsigned system(unsigned, unsigned, const char *, unsigned);
static const char *driver_name(void);
static void box(uint16_t *row, uint16_t *rect, unsigned x, unsigned y, unsigned w, unsigned h, unsigned color);
static void frame(uint16_t *row, uint16_t *rect, unsigned tile, unsigned color);
static void show(struct kidos *s, uint16_t *row, uint16_t *rect);
static void start(struct kidos *s, uint16_t *row, uint16_t *rect, int step);

void stage8(uint16_t *row, uint16_t *rect) {
    struct kidos *s = (struct kidos *)(rect + 4);
    volatile uint32_t *entry = (volatile uint32_t *)0x202f98;
    uint32_t saved = *entry;
    *entry = 0x01010401;
    system(0, 0, driver_name(), 8);
    if (DATA(CHECK_PACK, s, row)) {
        if (ACT(ACT_RESTORE, s, row, rect)) show(s, row, rect);
    } else box(row, rect, 0, 0, 240, 320, 0xf800);
    unsigned power_off = 0;
    for (unsigned idle = 0;;) {
        *(volatile uint32_t *)0xc003001c |= 1;
        uint32_t packet = 0;
        if (system(4, (unsigned)&packet, 0, 25)) {
            system(2, 0, 0, 49);
            unsigned res = ACT(ACT_TICK, s, row, rect);
            if (res == 1) show(s, row, rect);
            else if (res == 2) start(s, row, rect, 0);
            else if (res >= 3) { power_off = res == 4; break; }
            if (++idle < 10) continue;                // five times a second
            idle = 0;
            ACT(ACT_IDLE_POWER, s, row, rect);
            if (s->bar && !--s->bar) HUD(HUD_POWERBAR, s, row, rect);
            if (s->playing == PLAYING && !s->hold_fired) {
                if (PLAYER(POLL, &s->pick, &s->player, row)) {
                    start(s, row, rect, 1);
                } else if (s->view == NOW && !s->asleep) {
                    unsigned sec = PLAYER(POSITION, &s->pick, &s->player, row);
                    if (sec != s->elapsed) {
                        s->elapsed = sec;
                        HUD(HUD_PROGRESS, s, row, rect);
                    }
                }
            }
            continue;
        }
        if (packet & 0x00ff00ff) continue;
        unsigned phase = packet >> 24, key = packet >> 8 & 255;
        if (key == 12 || key == 13) {
            s->locked = key == 12;
            s->hold_key = s->hold_fired = 0;
            continue;
        }
        if (s->locked) continue;
        s->idle_ticks = 0;
        if (s->asleep) {
            ACT(ACT_WAKE, s, row, rect);
            if (phase == 0x20) s->hold_fired = 1;     // also ignore matching release
            continue;
        }
        if (key == 129) continue;                     // power tap wakes above; ignore while awake
        if (phase == 0x20) { s->hold_key = key; s->hold_ticks = 0; s->hold_fired = 0; continue; }
        if (phase != 0x04) continue;
        if (s->hold_fired || (key == BACK && s->hold_ticks >= 25)) { s->hold_key = s->hold_fired = 0; continue; }
        s->hold_key = 0;
        if ((key == LOUD || key == QUIET) && s->playlists) {
            s->volume = PLAYER(key == LOUD ? LOUDER : QUIETER, &s->pick, &s->player, row);
            s->bar = 6;
            HUD(HUD_POWERBAR, s, row, rect);
            ACT(ACT_SAVE, s, row, rect);
            continue;
        }
        if (s->view == NOW) {
            if (key == BACK) {
                s->view = s->tab == 4 ? SEARCH : GRID;
                DATA(READ_TINT, s, row);
                show(s, row, rect);
            } else if (key == LEFT || key == RIGHT) {
                start(s, row, rect, key == RIGHT ? 1 : -1);
            } else if (key == CENTER && s->playing) {
                unsigned pause = s->playing == PLAYING;
                if (PLAYER(pause ? PAUSE : RESUME, &s->pick, &s->player, row)) {
                    s->playing = pause ? PAUSED : PLAYING;
                    DRAW(DRAW_PAUSE, s, row, rect);
                }
            }
            continue;
        }
        if (key == BACK) {
            if (s->view == SEARCH) {
                if (s->key_idx >= 30) {
                    s->key_idx = 0;
                    SEARCH_OP(SEARCH_DRAW, s, row, rect);
                    continue;
                }
                s->hold_key = MENU;
                ACT(ACT_HOLD_FIRE, s, row, rect);     // exits Search back to prev_tab GRID!
                s->hold_key = 0;
                show(s, row, rect);
                continue;
            }
            if (!s->playlists) break;                 // red-screen error fallback still exits on Back tap
            continue;                                 // normal mode: require 15s Back hold to reach stock
        }
        if (!s->playlists) continue;
        if (key == MENU) {
            ACT(ACT_MENU, s, row, rect);
            show(s, row, rect);
            continue;
        }
        if (key == NOTE && s->playing) {
            s->view = NOW;
            DATA(READ_TINT, s, row);
            show(s, row, rect);
            continue;
        }
        if (s->view == SEARCH) {
            if (SEARCH_OP(SEARCH_KEY | (key << 8), s, row, rect) == 2) start(s, row, rect, 0);
            continue;
        }
        if (s->big) {
            unsigned res = ACT(ACT_BIG_KEY | (key << 8), s, row, rect);
            if (res == 1) show(s, row, rect);
            else if (res == 2) start(s, row, rect, 0);
            continue;
        }
        unsigned next = s->chosen, page = s->page, tiles = s->playlists - page * 4;
        if (key == LEFT || key == RIGHT) {
            next ^= 1;
        } else if (key == UP) {
            if (next >= 2) next -= 2;
            else if (page) --page, next += 2;
        } else if (key == DOWN) {
            if (next < 2 && next + 2 < tiles) next += 2;
            else if (tiles > 4) ++page, next &= 1, tiles -= 4;
        } else if (key == CENTER) {
            s->list = s->tab_first[s->tab] + page * 4 + next;
            s->track = 0; s->tracks = 0; s->shuffle = SHUF_OFF;
            s->view = NOW; start(s, row, rect, 0); continue;
        }
        if (next >= tiles) next = tiles - 1;
        if (page != s->page) {
            s->page = page; s->chosen = next;
            DATA(READ_TINT, s, row);
            show(s, row, rect);
        } else if (next != s->chosen) {
            frame(row, rect, s->chosen, s->bg);
            frame(row, rect, s->chosen = next, HIGHLIGHT);
            DRAW(DRAW_CAPTION, s, row, rect);
        }
    }
    ACT(ACT_WAKE, s, row, rect);
    if (s->playlists) ACT(ACT_SAVE, s, row, rect);
    PLAYER(STOP, 0, &s->player, row);
    if (power_off) HUD(HUD_POWEROFF, s, row, rect);
    system(0, 0, 0, 9);
    *entry = saved;
    for (unsigned i = 0; i < sizeof *s; ++i) ((volatile uint8_t *)s)[i] = 0;
    rect[0] = rect[1] = 0; rect[2] = 240; rect[3] = 320;
}

static void show(struct kidos *s, uint16_t *row, uint16_t *rect) {
    s->bar = 0;
    if (!DRAW(s->view == NOW ? DRAW_COVER : DRAW_GRID, s, row, rect)) {
        box(row, rect, 0, 0, 240, 320, 0xf800);
        return;
    }
    if (s->view == NOW) {
        HUD(HUD_PROGRESS, s, row, rect);
        if (s->shuffle) HUD(HUD_SHUFFLE, s, row, rect);
    } else if (s->view == SEARCH) {
        SEARCH_OP(SEARCH_DRAW, s, row, rect);
    }
    if (s->bat_low) HUD(HUD_BATTERY, s, row, rect);
}

static void start(struct kidos *s, uint16_t *row, uint16_t *rect, int step) {
    unsigned prev_cover = s->cover, first = !s->tracks, was_paused = s->playing == PAUSED;
    if (s->tracks) s->track = (s->track + s->tracks + step) % s->tracks;
    if (s->list == LIST_SEARCH) SEARCH_OP(SEARCH_PICK, s, row, rect);
    unsigned ok = DATA(READ_TRACK, s, row);
    unsigned result = ok ? PLAYER(PLAY, &s->pick, &s->player, row) : 0;
    s->playing = result == 1 || result == 2 ? PLAYING : IDLE;
    if (s->view == NOW) {
        if (first || prev_cover != s->cover) {
            show(s, row, rect);
        } else {
            if (was_paused) DRAW(DRAW_PAUSE, s, row, rect);
            DRAW(DRAW_TRACK_INFO, s, row, rect);
            HUD(HUD_PROGRESS, s, row, rect);
        }
    }
    if (!s->playing) box(row, rect, 0, 0, 240, 4, 0xf800);
}

static void box(uint16_t *row, uint16_t *rect, unsigned x, unsigned y, unsigned w, unsigned h, unsigned color) {
    rect[0] = x; rect[1] = y; rect[2] = w; rect[3] = h;
    for (unsigned i = 0; i < w; ++i) row[i] = __builtin_bswap16(color);
    ((window_fn)0x119bd9)(rect, 0, 0);
    for (unsigned i = 0; i < h; ++i) ((pixels_fn)0x1197d5)(row, w, 0);
}

static void frame(uint16_t *row, uint16_t *rect, unsigned tile, unsigned color) {
    unsigned x = (tile & 1) * 117, y = 39 + (tile >> 1) * 119;
    box(row, rect, x, y, 117, 2, color);
    box(row, rect, x, y + 115, 117, 2, color);
    box(row, rect, x, y + 2, 2, 113, color);
    box(row, rect, x + 115, y + 2, 2, 113, color);
}

__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, const char *c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static const char *driver_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"nand.drv\"\n .balign 2");
}
