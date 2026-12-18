// Stage 8 guest bank 17: Netflix-style live Search UI (compact 6x5 keyboard
// with Space, Backspace, red CLR, mint GO + 3 live anti-aliased result rows
// streamed from KIDOS.ART track captions below the keyboard).
// key_idx 0..29 = keyboard keys, 30..32 = top 3 live result rows.
#include "guest_kidos.h"

typedef void (*window_fn)(uint16_t *, unsigned, unsigned);
typedef void (*pixels_fn)(uint16_t *, unsigned, unsigned);
static unsigned system(unsigned, unsigned, unsigned, unsigned);
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);
static const char *pack_name(void);
static const uint8_t *font5x7(void);
enum { BUFFER = 0x18221800, SECTORS = 4 };

// Substring match ignoring spaces in the user's query (index is folded A-Z0-9).
static unsigned match_rec(const char *hay, const char *needle, unsigned nlen) {
    for (unsigned i = 0; i < 60 && hay[i]; ++i) {
        unsigned hi = i, ni = 0;
        while (ni < nlen) {
            if (needle[ni] == ' ') { ++ni; continue; }
            if (hi >= 60 || hay[hi] != needle[ni]) break;
            ++hi; ++ni;
        }
        if (ni == nlen) return 1;
    }
    return !nlen;
}

static unsigned fmt_num(uint8_t *buf, unsigned n) {
    uint8_t tmp[6];
    unsigned k = 0;
    do { tmp[k++] = n % 10; n /= 10; } while (n && k < 6);
    for (unsigned i = 0; i < k; ++i) buf[i] = tmp[k - 1 - i];
    return k;
}

__attribute__((noinline)) static void blit_text(uint16_t *row, unsigned gy, unsigned x0, const uint8_t *glyphs, unsigned len, unsigned color) {
    const uint8_t *font = font5x7();
    for (unsigned i = 0; i < len; ++i) {
        unsigned g = glyphs[i];
        if (g < 39) {
            const uint8_t *cols = font + g * 5;
            for (unsigned c = 0; c < 5; ++c)
                if ((cols[c] >> gy) & 1) row[x0 + i * 6 + c] = color;
        }
    }
}

__attribute__((noinline)) static unsigned do_search(unsigned op, struct kidos *s, uint16_t *row, uint16_t *rect);

unsigned search_op(unsigned op, struct kidos *s, uint16_t *row, uint16_t *rect) {
    if ((op & 0xff) == SEARCH_KEY) {
        unsigned key = op >> 8;
        unsigned vis = s->search_hits > s->search_top ? s->search_hits - s->search_top : 0;
        if (vis > 3) vis = 3;
        unsigned was_res = s->key_idx >= 30, rescan = 0;
        int play = -1;
        if (was_res) {
            unsigned ri = s->key_idx - 30;
            if (key == 130) {
                if (ri) --s->key_idx;
                else if (s->search_top) { --s->search_top; rescan = 1; }
                else s->key_idx = 24;
            } else if (key == 131) {
                if (ri + 1 < vis) ++s->key_idx;
                else if (s->search_top + 3 < s->search_hits) { ++s->search_top; rescan = 1; }
            } else if (key == 5 && ri < vis) {
                play = s->search_top + ri;
            }
        } else {
            unsigned r = s->key_idx / 6, c = s->key_idx % 6;
            if (key == 4) c = c ? c - 1 : 5;
            else if (key == 6) c = c < 5 ? c + 1 : 0;
            else if (key == 130) { if (r) --r; else if (vis) { s->key_idx = 30 + vis - 1; r = 99; } }
            else if (key == 131) { if (r < 4) ++r; else if (vis) { s->key_idx = 30; r = 99; } }
            else if (key == 5) {
                if (s->key_idx <= 26 && s->qlen < 15) { s->query[s->qlen++] = s->key_idx < 26 ? 'A' + s->key_idx : ' '; rescan = 2; }
                else if (s->key_idx == 27 && s->qlen) { --s->qlen; rescan = 2; }
                else if (s->key_idx == 28) { s->qlen = 0; rescan = 2; }
                else if (s->key_idx == 29 && s->search_hits) play = 0;
            }
            if (r < 5) s->key_idx = r * 6 + c;
        }
        if (rescan) {
            if (rescan == 2) s->search_top = 0;
            do_search(SEARCH_SCAN, s, row, rect);
        }
        if (play >= 0) {
            s->list = LIST_SEARCH; s->track = play; s->tracks = 0; s->shuffle = SHUF_OFF;
            s->view = NOW;
            return 2;
        }
        return do_search(was_res || s->key_idx >= 30 || rescan ? SEARCH_DRAW : SEARCH_DRAW | 0x100, s, row, rect);
    }
    return do_search(op, s, row, rect);
}

static unsigned do_search(unsigned op, struct kidos *s, uint16_t *row, uint16_t *rect) {
    if ((op & 0xff) == SEARCH_DRAW) {
        rect[0] = 0; rect[1] = 38; rect[2] = 240; rect[3] = 166;
        ((window_fn)0x119bd9)(rect, 0, 0);
        unsigned bg = __builtin_bswap16(BACKGROUND), key_bg = __builtin_bswap16(0x2969);
        unsigned hi = __builtin_bswap16(HIGHLIGHT);
        unsigned red = __builtin_bswap16(0x9104), go = __builtin_bswap16(0x1c68);
        uint8_t qg[16], mg[8];
        for (unsigned i = 0; i < s->qlen; ++i) {
            char ch = s->query[i];
            qg[i] = ch >= 'A' && ch <= 'Z' ? 13 + (ch - 'A') : 99;
        }
        unsigned mn = fmt_num(mg, s->search_hits);
        for (unsigned y = 38; y < 204; ++y) {
            unsigned box = y - 41 < 18;
            for (unsigned x = 0; x < 240; ++x) row[x] = box && x - 8 < 224 ? key_bg : bg;
            if (y - 47 < 7) {
                blit_text(row, y - 47, 14, qg, s->qlen, 0xffff);
                unsigned cx = 14 + s->qlen * 6;
                if (cx < 190) { row[cx] = hi; row[cx + 1] = hi; }
                blit_text(row, y - 47, 226 - mn * 6, mg, mn, hi);
            } else if (y - 63 < 138) {
                unsigned ky = y - 63, r = ky / 28, ry = ky % 28;
                if (r < 5 && ry < 24) {
                    for (unsigned c = 0; c < 6; ++c) {
                        unsigned idx = r * 6 + c, x0 = 6 + c * 38;
                        unsigned sel = idx == s->key_idx;
                        unsigned fill = sel ? hi : idx == 28 ? red : idx == 29 ? go : key_bg;
                        unsigned ink = sel ? bg : 0xffff;
                        for (unsigned x = 0; x < 34; ++x) row[x0 + x] = fill;
                        if (ry - 9 < 7) {
                            // 0..25='A'-'Z', 26='_' (space), 27='<', 28='C' (red CLR), 29='>' (mint GO)
                            uint8_t g = idx < 26 ? 13 + idx : ((0x0b0f0a0cu >> ((idx - 26) * 8)) & 255);
                            blit_text(row, ry - 9, x0 + 14, &g, 1, ink);
                        }
                    }
                }
            }
            ((pixels_fn)0x1197d5)(row, 240, 0);
        }
        if (!(op >> 8)) DRAW(DRAW_SEARCH_RES, s, row, rect);
        return 1;
    }
    // SEARCH_SCAN or SEARCH_PICK
    if (!s->search_off) return 0;
    unsigned vfs = system(0, 7, 0, 0x29), ok = 0, handle;
    if (vfs == 0xffffffff) return 0;
    file(vfs, ':', 0, 0, 0);
    if ((handle = file(vfs, (unsigned)pack_name(), 0, 0, 5))) {
        file(vfs, s->search_off, 0, handle, 0xb);
        unsigned seen = 0, left = s->catalog_count;
        if (op == SEARCH_SCAN) s->search_hits = 0;
        while (left) {
            unsigned batch = left > 4 ? 4 : left;
            if (file(vfs, (unsigned)row, batch * 64, handle, 0xd) != batch * 64) break;
            for (unsigned i = 0; i < batch; ++i) {
                const char *rec = (const char *)row + i * 64;
                if (match_rec(rec + 4, s->query, s->qlen)) {
                    uint16_t cov = ((const uint16_t *)rec)[0], crow = ((const uint16_t *)rec)[1];
                    if (op == SEARCH_SCAN) {
                        unsigned slot = s->search_hits - s->search_top;
                        if (slot < 3) {
                            s->search_covs[slot] = cov;
                            s->search_rows[slot] = crow;
                        }
                        ++s->search_hits;
                    } else if (seen++ == s->track) {
                        s->cover = cov; s->catalog_row = crow;
                        ok = 1; left = batch; break;
                    }
                }
            }
            left -= batch;
        }
        if (op == SEARCH_SCAN) ok = 1;
        file(vfs, handle, 0, 0, 7);
    }
    system(vfs, 0, 0, 0x2a);
    return ok;
}

__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static unsigned file(unsigned vfs, unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #17\n bx lr");
}
__attribute__((naked, noinline)) static const char *pack_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDOS   ART\"\n .balign 2");
}
// 5x7 font: 0-9, '<', '>', '_', A-Z (39 * 5 = 195 bytes)
__attribute__((naked, noinline)) static const uint8_t *font5x7(void) {
    __asm__(
        "adr r0, 1f\n bx lr\n .balign 4\n1:\n"
        ".byte 0x3e,0x51,0x49,0x45,0x3e, 0x00,0x42,0x7f,0x40,0x00, 0x42,0x61,0x51,0x49,0x46\n"
        ".byte 0x21,0x41,0x45,0x4b,0x31, 0x18,0x14,0x12,0x7f,0x10, 0x27,0x45,0x45,0x45,0x39\n"
        ".byte 0x3c,0x4a,0x49,0x49,0x30, 0x01,0x71,0x09,0x05,0x03, 0x36,0x49,0x49,0x49,0x36\n"
        ".byte 0x06,0x49,0x49,0x29,0x1e, 0x08,0x14,0x22,0x41,0x00, 0x00,0x41,0x22,0x14,0x08\n"
        ".byte 0x40,0x40,0x40,0x40,0x40\n"
        ".byte 0x7e,0x11,0x11,0x11,0x7e, 0x7f,0x49,0x49,0x49,0x36, 0x3e,0x41,0x41,0x41,0x22\n"
        ".byte 0x7f,0x41,0x41,0x22,0x1c, 0x7f,0x49,0x49,0x49,0x41, 0x7f,0x09,0x09,0x09,0x01\n"
        ".byte 0x3e,0x41,0x49,0x49,0x7a, 0x7f,0x08,0x08,0x08,0x7f, 0x00,0x41,0x7f,0x41,0x00\n"
        ".byte 0x20,0x40,0x41,0x3f,0x01, 0x7f,0x08,0x14,0x22,0x41, 0x7f,0x40,0x40,0x40,0x40\n"
        ".byte 0x7f,0x02,0x0c,0x02,0x7f, 0x7f,0x04,0x08,0x10,0x7f, 0x3e,0x41,0x41,0x41,0x3e\n"
        ".byte 0x7f,0x09,0x09,0x09,0x06, 0x3e,0x41,0x51,0x21,0x5e, 0x7f,0x09,0x19,0x29,0x46\n"
        ".byte 0x46,0x49,0x49,0x49,0x31, 0x01,0x01,0x7f,0x01,0x01, 0x3f,0x40,0x40,0x40,0x3f\n"
        ".byte 0x1f,0x20,0x40,0x20,0x1f, 0x3f,0x40,0x38,0x40,0x3f, 0x63,0x14,0x08,0x14,0x63\n"
        ".byte 0x07,0x08,0x70,0x08,0x07, 0x61,0x51,0x49,0x45,0x43\n"
        ".balign 2\n"
    );
}
