// Stage 8 guest bank 18: saved state restore/save, hold actions (1x1 zoom,
// shuffle), tab cycling, and 15s dim / 30s sleep backlight power.
#include "guest_kidos.h"

enum { MENU = 3, NOTE = 10, LEFT = 4, CENTER = 5, RIGHT = 6 };
typedef void (*backlight_fn)(unsigned);
static unsigned system(unsigned, unsigned, unsigned, unsigned);

static unsigned gcd(unsigned a, unsigned b) {
    while (b) { unsigned t = a % b; a = b; b = t; }
    return a;
}

static void wake_screen(struct kidos *s) {
    volatile uint32_t *pwm = (volatile uint32_t *)0xc0190418;
    volatile uint32_t *pad = (volatile uint32_t *)0xc01c005c;
    unsigned duty = s->duty_saved ? s->duty_saved : 10;
    if (s->asleep) {
        *pwm = (*pwm & ~0xffffu) | duty;
        *pad = (*pad & ~0xdfu) | 0x10u;               // switch backlight pin back to PWM
        s->asleep = 0;
    }
}

static unsigned toggle_shuffle(struct kidos *s, uint16_t *row, uint16_t *rect, unsigned mode) {
    if (s->shuffle == mode) {
        s->shuffle = SHUF_OFF;
        return 1;
    }
    s->shuffle = mode;
    unsigned n = mode == SHUF_ALL ? s->catalog_count : s->tracks;
    if (mode == SHUF_ALL) {
        s->list = LIST_ALL; s->track = 0; s->tracks = 0;
    } else if (s->view != NOW && s->tab < 4) {
        s->list = s->tab_first[s->tab] + s->page * 4 + s->chosen;
        s->track = 0; s->tracks = 0;
        n = 0;
    }
    unsigned stride = 257;
    if (n > 2) { while (gcd(stride, n) != 1) ++stride; }
    else stride = 1;
    s->shuf_stride = stride;
    s->shuf_seed = (s->idle_ticks + s->track + s->elapsed + 7) & 0x3ff;
    if (s->view != NOW || mode == SHUF_ALL) {
        s->view = NOW;
        return 2;
    }
    HUD(HUD_SHUFFLE, s, row, rect);
    return 0;
}

// Return values: 0 = nothing, 1 = caller should show(), 2 = caller should start(0).
unsigned actions(unsigned op, struct kidos *s, uint16_t *row, uint16_t *rect) {
    if ((op & 0xff) == ACT_BIG_KEY) {
        unsigned key = op >> 8, cur = s->page * 4 + s->chosen;
        if (key == LEFT || key == 130) { if (cur) --cur; }
        else if (key == RIGHT || key == 131) { if (cur + 1 < s->playlists) ++cur; }
        else if (key == CENTER) {
            s->list = s->tab_first[s->tab] + cur;
            s->track = 0; s->tracks = 0; s->shuffle = SHUF_OFF;
            s->view = NOW;
            return 2;
        }
        if (cur != s->page * 4 + s->chosen) {
            s->page = cur / 4; s->chosen = cur % 4;
            DATA(READ_TINT, s, row);
            return 1;
        }
        return 0;
    }
    if (op == ACT_MENU) {
        if (s->tab < 4) {
            s->tab_pos[s->tab] = s->page * 4 + s->chosen;
            s->prev_tab = s->tab;
        }
        s->tab = (s->tab + 1) % 5;
        if (s->tab == 4) {
            s->view = SEARCH;
            s->search_top = 0;
            SEARCH_OP(SEARCH_SCAN, s, row, rect);
        } else {
            s->view = GRID;
            s->playlists = s->tab_count[s->tab];
            unsigned p = s->tab_pos[s->tab];
            s->page = p / 4; s->chosen = p % 4;
            DATA(READ_TINT, s, row);
        }
        return 1;
    }
    if (op == ACT_TICK) {
        unsigned pwr = (*(volatile uint32_t *)0xc001002c >> 1) & 1u;
        if (pwr) {
            if (s->asleep && !s->locked) {
                s->idle_ticks = 0;
                wake_screen(s);
                s->pwr_ticks = 0;
            } else if (!s->asleep && !s->locked) {
                if (s->pwr_ticks < 120) ++s->pwr_ticks;
                if (s->pwr_ticks >= 115) return 4;    // full bar (~2.3s hold, before 5s hardware PMU): clean power off!
                if (s->pwr_ticks >= 15) HUD(HUD_POWERBAR, s, row, rect);
            }
        } else if (s->pwr_ticks) {
            unsigned had = s->pwr_ticks >= 15;
            s->pwr_ticks = 0;
            if (had) HUD(HUD_POWERBAR, s, row, rect); // released early: clear top bar
        }
        if (s->hold_key) {
            ++s->hold_ticks;
            if (s->hold_key == 128) {
                if (s->hold_ticks >= 750) return 3;   // 15s hold on Back exits to stock menu
            } else if (!s->hold_fired && s->hold_ticks == 25) {
                s->hold_fired = 1;
                op = ACT_HOLD_FIRE;                   // fall through to hold dispatch below
            }
        }
        if (op == ACT_TICK) return 0;
    }
    if (op == ACT_WAKE) {
        wake_screen(s);
        return 0;
    }
    if (op == ACT_IDLE_POWER) {
        unsigned adc = *(volatile uint32_t *)0xc001003c & 0x3ffu;
        unsigned ext = system(0, 0, 0, 0x4f);
        unsigned low = (!ext && adc > 100 && adc < 749) ? (adc < 706 ? 2 : 1) : 0;
        if (low != s->bat_low) {
            s->bat_low = low;
            if (!s->asleep && low) HUD(HUD_BATTERY, s, row, rect);
        }
        if (!s->asleep && ++s->idle_ticks >= 150) {
            s->asleep = 1;
            *(volatile uint32_t *)0xc0190418 &= ~0xffffu;
            volatile uint32_t *pad = (volatile uint32_t *)0xc01c005c;
            *pad = (*pad & ~0x1fu) | 0x40u;           // switch pin to GPIO output
            *(volatile uint32_t *)0xc01c0220 |= 0x400000u;  // drive backlight OFF (matches BREC 0x10fbdc)
        }
        return 0;
    }
    if (op == ACT_SAVE) {
        uint32_t *st = (uint32_t *)row;
        for (unsigned i = 0; i < 128; ++i) st[i] = 0;
        if (s->tab < 4) s->tab_pos[s->tab] = s->page * 4 + s->chosen;
        st[0] = 0x3144494b;                           // "KID1"
        st[1] = s->catalog_hash;
        st[2] = (s->volume & 31) | ((s->tab < 4 ? s->tab : 2) << 8) | (s->big << 16) | (s->playing << 24);
        for (unsigned i = 0; i < 4; ++i) ((uint16_t *)row)[6 + i] = s->tab_pos[i];
        st[5] = s->list | ((uint32_t)s->track << 16);
        PLAYER(SAVE_STATE, 0, &s->player, row);
        return 0;
    }
    if (op == ACT_RESTORE) {
        s->duty_saved = *(volatile uint32_t *)0xc0190418 & 0xffffu;
        s->locked = (*(volatile uint32_t *)0xc01c0234 >> 24) & 1u;
        uint32_t *st = (uint32_t *)row;
        // Persist saved_id = 4 (EBOOK / Kid OS) in CONFIG.AP's 0x380000 VM slot on startup
        // (preserving bytes 4..19) so any power-off or reboot boots straight back into Kid OS.
        for (unsigned i = 0; i < 128; ++i) st[i] = 0;
        system((unsigned)st, 0x380000, 20, 0x12);
        st[0] = 0x000455aau;
        system((unsigned)st, 0x380000, 0, 0x13);
        PLAYER(LOAD_STATE, 0, &s->player, row);
        unsigned have = st[0] == 0x3144494b && st[1] == s->catalog_hash;
        unsigned rp = 0;
        s->prev_tab = 2;
        if (have) {
            s->volume = st[2] & 31;
            unsigned t = (st[2] >> 8) & 7;
            if (t < 4) s->tab = s->prev_tab = t;
            s->big = (st[2] >> 16) & 1;
            rp = (st[2] >> 24) & 3;
            for (unsigned i = 0; i < 4; ++i) s->tab_pos[i] = ((uint16_t *)row)[6 + i];
            s->playlists = s->tab_count[s->tab];
            unsigned p = s->tab_pos[s->tab];
            if (p >= s->playlists) p = 0;
            s->page = p / 4; s->chosen = p % 4;
            s->list = st[5] & 0xffff; s->track = st[5] >> 16;
            DATA(READ_TINT, s, row);
        }
        DRAW(DRAW_GRID, s, row, rect);
        PLAYER(START, 0, &s->player, row);
        if (have) {
            *(volatile uint8_t *)row = s->volume;
            PLAYER(SET_VOL, 0, &s->player, row);
        } else {
            s->volume = (*(volatile uint8_t *volatile *)0x202f88)[0x11];
        }
        return 0;
    }
    // ACT_HOLD_FIRE
    unsigned hk = s->hold_key;
    if (hk == MENU && s->playlists) {
        if (s->tab == 4) { s->tab = s->prev_tab < 4 ? s->prev_tab : 2; s->view = GRID; }
        else s->big ^= 1;
        s->playlists = s->tab_count[s->tab];
        unsigned p = s->tab_pos[s->tab];
        s->page = p / 4; s->chosen = p % 4;
        DATA(READ_TINT, s, row);
        return 1;
    }
    if (hk == CENTER && s->playlists) return toggle_shuffle(s, row, rect, SHUF_ALL);
    if (hk == NOTE && s->playlists) return toggle_shuffle(s, row, rect, SHUF_COLL);
    return 0;
}

__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
