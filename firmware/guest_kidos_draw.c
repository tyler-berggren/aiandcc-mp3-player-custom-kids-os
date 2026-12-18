// Stage 8 guest bank 14: draw screens directly from KIDOS.ART (no animations,
// sequential reads only — never seek between contiguous sectors, because FAT32
// fseek walks the cluster chain from start on every call).
//   DRAW_GRID:       38px 4-icon tab bar + 2x2 cover grid + rail + 38px caption (3 seeks total)
//   DRAW_CAPTION:    38px bottom caption strip only (1 seek)
//   DRAW_COVER:      232px cover + 38px track title/artist + progress & times (2 seeks total)
//   DRAW_TRACK_INFO: 38px track title/artist + progress & times only (1 seek, ~30 ms)
//   DRAW_PAUSE:      32x32 pause badge region on cover only (1 seek, ~25 ms)
//   DRAW_PROGRESS:   progress bar & elapsed/counter/duration only (0 seeks, no mount)
//
// Reads four 512-byte sectors at a time into the top half of this bank's own
// window (0x181c1800, 2,048 bytes).
#include "guest_kidos.h"

typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);
static unsigned system(unsigned, unsigned, unsigned, unsigned);              // svc 15, operation in r3
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);  // svc 17, operation on the stack
static const char *pack_name(void);
static unsigned rail(const struct kidos *s, unsigned x, unsigned y);
__attribute__((noinline)) static unsigned pause_px(unsigned dx, unsigned dy) {
    return (dx - 8 < 5 || dx - 19 < 5) && dy - 8 < 16 ? 0xffff : 0x0841;
}
enum { BUFFER = 0x181c1800, SECTORS = 4 };

struct stream {
    unsigned vfs, handle, next_sec, buf_sec, buf_count;
};

// Return a pointer to 512 bytes for sector `sec`, seeking ONLY when non-contiguous.
__attribute__((noinline)) static const uint16_t *read_sec(struct stream *st, unsigned sec) {
    if (sec < st->buf_sec || sec >= st->buf_sec + st->buf_count) {
        if (sec != st->next_sec) file(st->vfs, sec * 512, 0, st->handle, 0xb);
        unsigned got = file(st->vfs, BUFFER, SECTORS * 512, st->handle, 0xd);
        st->buf_sec = sec;
        st->buf_count = got / 512;
        st->next_sec = sec + st->buf_count;
    }
    if (sec >= st->buf_sec + st->buf_count) return 0;
    return (const uint16_t *)(BUFFER + (sec - st->buf_sec) * 512);
}

__attribute__((noinline)) static void win(uint16_t *rect, unsigned x, unsigned y, unsigned w, unsigned h) {
    rect[0] = x; rect[1] = y; rect[2] = w; rect[3] = h;
    ((window_fn)0x119bd9)(rect, 0, 0);
}

unsigned draw(unsigned op, struct kidos *s, uint16_t *row, uint16_t *rect) {
    unsigned kind = op & 15;
    if (!s->playlists) return 0;
    unsigned vfs = system(0, 7, 0, 0x29);             // the internal disk, stock id 7
    if (vfs == 0xffffffff) return 0;
    file(vfs, ':', 0, 0, 0);                          // change to the root, as stock does after mounting
    unsigned handle = file(vfs, (unsigned)pack_name(), 0, 0, 5), ok = 0;
    if (handle) {
        struct stream st = { vfs, handle, 0xffffffff, 0xffffffff, 0 };
        unsigned coll = s->tab_first[s->tab] + s->page * 4 + s->chosen;
        if (kind == DRAW_CAPTION || kind == DRAW_TRACK_INFO) {
            unsigned base = kind == DRAW_CAPTION ? s->captions_sec + 38 * coll : s->track_caps_sec + 38 * s->catalog_row;
            unsigned y0 = kind == DRAW_CAPTION ? 277 : 240;
            win(rect, 0, y0, 240, 38);
            for (unsigned y = 0; y < 38; ++y) {
                const uint16_t *p = read_sec(&st, base + y);
                for (unsigned x = 0; x < 240; ++x) row[x] = __builtin_bswap16(p ? p[x] : BACKGROUND);
                ((pixels_fn)0x1197d5)(row, 240, 0);
            }
            ok = 1;
        } else if (kind == DRAW_SEARCH_RES) {
            unsigned rem = s->search_hits > s->search_top ? s->search_hits - s->search_top : 0;
            unsigned vis = rem > 3 ? 3 : rem;
            unsigned bg = __builtin_bswap16(BACKGROUND), hi = __builtin_bswap16(HIGHLIGHT);
            win(rect, 0, 204, 240, 114);
            for (unsigned i = 0; i < 3; ++i) {
                unsigned sel = s->key_idx == 30 + i;
                for (unsigned dy = 0; dy < 38; ++dy) {
                    const uint16_t *p = i < vis ? read_sec(&st, s->track_caps_sec + 38 * s->search_rows[i] + dy) : 0;
                    for (unsigned x = 0; x < 240; ++x) {
                        unsigned c = p && x >= 42 && x < 236 ? __builtin_bswap16(p[x - 18]) : bg;
                        row[x] = sel && (dy - 2 >= 34 || x - 4 >= 232) ? hi : c;
                    }
                    ((pixels_fn)0x1197d5)(row, 240, 0);
                }
            }
            unsigned thumbs_base = s->large - 4 * s->covers;
            for (unsigned i = 0; i < vis; ++i) {
                const uint16_t *tp = read_sec(&st, thumbs_base + 4 * s->search_covs[i]);
                if (tp) {
                    win(rect, 6, 207 + i * 38, 32, 32);
                    for (unsigned y = 0; y < 32; ++y) {
                        for (unsigned x = 0; x < 32; ++x) row[x] = __builtin_bswap16(tp[y * 32 + x]);
                        ((pixels_fn)0x1197d5)(row, 32, 0);
                    }
                }
            }
            ok = 1;
        } else if (kind == DRAW_PAUSE) {
            // Redraw only the 32x32 pause badge region on the cover (y 196..227, x 196..227).
            win(rect, 196, 196, 32, 32);
            for (unsigned dy = 0; dy < 32; ++dy) {
                const uint16_t *p = s->playing == PAUSED ? 0 : read_sec(&st, s->large + 232 * s->cover + 192 + dy);
                for (unsigned dx = 0; dx < 32; ++dx) {
                    unsigned c = s->playing == PAUSED ? pause_px(dx, dy)
                                                      : p ? p[192 + dx] : BACKGROUND;
                    row[dx] = __builtin_bswap16(c);
                }
                ((pixels_fn)0x1197d5)(row, 32, 0);
            }
            ok = 1;
        } else {
            unsigned cover = kind == DRAW_COVER;
            unsigned search_bar = !cover && s->tab == 4;
            unsigned big = !cover && !search_bar && s->big;
            unsigned frame_x = (s->chosen & 1) * 117, frame_y = 39 + (s->chosen >> 1) * 119;
            unsigned rows_total = search_bar ? 38 : cover ? 282 : 320;
            win(rect, 0, 0, 240, rows_total);
            unsigned grid_base = s->tab < 4 ? s->tab_grid[s->tab] + s->page * 226 : 0;
            unsigned tiles = s->playlists - s->page * 4;
            for (unsigned y = 0; y < rows_total; ++y) {
                unsigned sec = 0xffffffff, full = 0, half = 0;
                if (cover) {
                    if (y - 4 < 232) sec = s->large + 232 * s->cover + (y - 4);
                    else if (y - 240 < 38 && s->track_caps_sec) {
                        sec = s->track_caps_sec + 38 * s->catalog_row + (y - 240);
                        full = 1;
                    }
                } else if (y < 38) {
                    sec = s->tabs_sec + 38 * s->tab + y;
                    full = 1;
                } else if (y - 277 < 38) {
                    sec = s->captions_sec + 38 * coll + (y - 277);
                    full = 1;
                } else if (big) {
                    if (y - 40 < 232) sec = s->large + 232 * s->coll_cover + (y - 40);
                } else {
                    half = y >= 158;
                    unsigned line = y - 41 - half * 119;
                    if (line < 113) sec = grid_base + half * 113 + line;
                }
                const uint16_t *pixels = sec != 0xffffffff ? read_sec(&st, sec) : 0;
                for (unsigned x = 0; x < 240; ++x) {
                    unsigned color = BACKGROUND, column = x >= 119, u = x - 2 - column * 117;
                    if (full) {
                        if (pixels) color = pixels[x];
                    } else if (cover) {
                        if (pixels && x - 4 < 232) color = pixels[x - 4];
                        if (s->playing == PAUSED && x - 196 < 32 && y - 196 < 32)
                            color = pause_px(x - 196, y - 196);
                    } else if (big) {
                        if (pixels && x - 4 < 232) color = pixels[x - 4];
                        else if (x - 2 < 236 && y - 38 < 236) color = HIGHLIGHT;
                    } else if (pixels && u < 113 && half * 2 + column < tiles) {
                        color = pixels[column * 113 + u];                    // a tile that exists
                    } else if (x - frame_x < 117 && y - frame_y < 117) {
                        color = HIGHLIGHT;                                   // the frame: two pixels around the tile
                    } else if (x >= 235) {
                        color = rail(s, x, y);
                    }
                    row[x] = __builtin_bswap16(color);
                }
                ((pixels_fn)0x1197d5)(row, 240, 0);
            }
            ok = 1;
        }
        file(vfs, handle, 0, 0, 7);
    }
    system(vfs, 0, 0, 0x2a);
    return ok;
}

// The page rail at x 235 to 239: an arrow at each end, bright when there are
// pages that way, and a thumb on a track beside the tiles.
static unsigned rail(const struct kidos *s, unsigned x, unsigned y) {
    unsigned pages = (s->playlists + 3) / 4, thumb = 220 / pages;
    if (thumb < 6) thumb = 6;
    unsigned away = x > 237 ? x - 237 : 237 - x;
    if (pages < 2) return BACKGROUND;
    if (y - 47 < 220) return y - 47 - s->page * (220 - thumb) / (pages - 1) < thumb ? HIGHLIGHT : RAIL;
    if (y - 39 < 6 && away <= (y - 39) / 2) return s->page ? HIGHLIGHT : RAIL;
    if (y - 269 < 6 && away <= (274 - y) / 2) return s->page + 1 < pages ? HIGHLIGHT : RAIL;
    return BACKGROUND;
}

// The kernel returns from a service call through LR.
__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static unsigned file(unsigned vfs, unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #17\n bx lr");
}
// A plain name is compared with the raw 11-byte directory entry: padded 8.3 form.
__attribute__((naked, noinline)) static const char *pack_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDOS   ART\"\n .balign 2");
}
