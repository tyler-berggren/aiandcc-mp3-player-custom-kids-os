// Stage 8 guest bank 15: collection, catalog and search reads from KIDOS.ART
// and MUSIC.LIB. Mounts the disk for the call only.
#include "guest_kidos.h"

static unsigned system(unsigned, unsigned, unsigned, unsigned);              // svc 15, operation in r3
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);  // svc 17, operation on the stack
static const char *pack_name(void);
static const char *catalog_name(void);

unsigned data(unsigned op, struct kidos *s, uint16_t *row) {
    uint32_t *line = (uint32_t *)row;                 // the row buffer is free between drawings
    unsigned vfs = system(0, 7, 0, 0x29), ok = 0, handle;
    if (vfs == 0xffffffff) return 0;
    file(vfs, ':', 0, 0, 0);
    if (op == CHECK_PACK) {
        if ((handle = file(vfs, (unsigned)pack_name(), 0, 0, 5))) {
            file(vfs, 0, 0, handle, 0xb);
            unsigned got = file(vfs, (unsigned)line, 128, handle, 0xd);
            if (got == 128 && line[0] == 0x34415452 && line[4] && line[6] && line[8] &&
                line[11] == 64 && line[12] == 128) {                                // "RTA4"
                uint32_t tabs_sec = line[1], large = line[3], covers = line[4], caps_sec = line[5];
                uint32_t cat_count = line[8], cat_hash = line[9], pack_hash = line[10];
                uint32_t track_caps_sec = line[13], track_lens_off = line[14], search_off = line[15];
                unsigned tabs_ok = 1;
                for (unsigned t = 0; t < 4; ++t) {
                    s->tab_first[t] = line[16 + 4 * t];
                    s->tab_count[t] = line[17 + 4 * t];
                    s->tab_grid[t] = line[18 + 4 * t];
                    if (!s->tab_count[t]) tabs_ok = 0;
                }
                uint16_t bg = BACKGROUND, rl = RAIL, ccov = 0;
                file(vfs, 128 + 16 * s->tab_first[2], 0, handle, 0xb);
                if (file(vfs, (unsigned)line, 16, handle, 0xd) == 16) {
                    bg = row[4]; rl = row[5]; ccov = row[6];
                }
                file(vfs, handle, 0, 0, 7);
                if (tabs_ok && (handle = file(vfs, (unsigned)catalog_name(), 0, 0, 5))) {
                    file(vfs, 0, 0, handle, 0xb);
                    if (file(vfs, (unsigned)line, 48, handle, 0xd) == 48 &&
                        line[0] == 0x4953554d && line[1] == 0x43) {                 // "MUSIC\0\0\0"
                        unsigned count = row[4], order_sector = row[18];
                        if (count == cat_count) {
                            file(vfs, order_sector * 512, 0, handle, 0xb);
                            uint32_t hash = 2166136261u;
                            unsigned left = count * 2;
                            while (left) {
                                unsigned n = left > 256 ? 256 : left;
                                if (file(vfs, (unsigned)row, n, handle, 0xd) != n) break;
                                const uint8_t *p = (const uint8_t *)row;
                                for (unsigned i = 0; i < n; ++i) hash = (hash ^ p[i]) * 16777619u;
                                left -= n;
                            }
                            if (!left && hash == cat_hash) {
                                s->tabs_sec = tabs_sec;
                                s->captions_sec = caps_sec;
                                s->track_caps_sec = track_caps_sec;
                                s->track_lens_off = track_lens_off;
                                s->search_off = search_off;
                                s->large = large;
                                s->covers = covers;
                                s->tab = 2;
                                s->playlists = s->tab_count[2];
                                s->catalog_count = cat_count;
                                s->catalog_hash = cat_hash;
                                s->pack_hash = pack_hash;
                                s->bg = bg; s->rail = rl; s->coll_cover = ccov;
                                ok = 1;
                            }
                        }
                    }
                    file(vfs, handle, 0, 0, 7);
                }
            } else {
                file(vfs, handle, 0, 0, 7);
            }
        }
    } else if (op == READ_TINT) {
        if ((handle = file(vfs, (unsigned)pack_name(), 0, 0, 5))) {
            unsigned coll = s->view == NOW ? s->list : s->tab_first[s->tab] + s->page * 4 + s->chosen;
            if (coll < LIST_SEARCH) {
                file(vfs, 128 + 16 * coll, 0, handle, 0xb);
                if (file(vfs, (unsigned)line, 16, handle, 0xd) == 16) {
                    s->bg = row[4]; s->rail = row[5]; s->coll_cover = row[6];
                    ok = 1;
                }
            } else {
                s->bg = BACKGROUND; s->rail = RAIL;
                ok = 1;
            }
            file(vfs, handle, 0, 0, 7);
        }
    } else if ((handle = file(vfs, (unsigned)pack_name(), 0, 0, 5))) {
        unsigned catalog = 0xffffffff;
        unsigned idx = s->track;
        if (s->list == LIST_ALL) {
            s->tracks = s->catalog_count;
            s->bg = BACKGROUND; s->rail = RAIL;
            if (s->shuffle && s->tracks > 1) idx = (s->shuf_seed + idx * s->shuf_stride) % s->tracks;
            if (s->search_off && idx < s->tracks) {
                file(vfs, s->search_off + 64 * idx, 0, handle, 0xb);
                if (file(vfs, (unsigned)row, 4, handle, 0xd) == 4) { s->cover = row[0]; catalog = row[1]; }
            }
        } else if (s->list == LIST_SEARCH) {
            s->tracks = s->search_hits;
            s->bg = BACKGROUND; s->rail = RAIL;
            catalog = s->catalog_row;                 // already resolved by SEARCH_OP(SEARCH_PICK)
        } else {
            if (!s->tracks) {
                file(vfs, 128 + 16 * s->list, 0, handle, 0xb);
                if (file(vfs, (unsigned)line, 16, handle, 0xd) == 16 && line[1] && line[1] < 0x10000) {
                    s->pairs = line[0]; s->tracks = line[1];
                    s->bg = row[4]; s->rail = row[5]; s->coll_cover = row[6];
                }
            }
            if (s->tracks && idx < s->tracks) {
                if (s->shuffle && s->tracks > 1) idx = (s->shuf_seed + idx * s->shuf_stride) % s->tracks;
                file(vfs, s->pairs + 4 * idx, 0, handle, 0xb);
                if (file(vfs, (unsigned)row, 4, handle, 0xd) == 4) { s->cover = row[0]; catalog = row[1]; }
            }
        }
        if (catalog != 0xffffffff) {
            s->catalog_row = catalog;
            s->elapsed = 0;
            s->duration = 0;
            if (s->track_lens_off && catalog < s->catalog_count) {
                file(vfs, s->track_lens_off + 2 * catalog, 0, handle, 0xb);
                if (file(vfs, (unsigned)row, 2, handle, 0xd) == 2) s->duration = row[0];
            }
        }
        file(vfs, handle, 0, 0, 7);
        if (catalog != 0xffffffff && (handle = file(vfs, (unsigned)catalog_name(), 0, 0, 5))) {
            file(vfs, 512 + 256 * catalog, 0, handle, 0xb);
            if (file(vfs, (unsigned)line, 256, handle, 0xd) == 256 && line[37] == 0x33504d) {
                s->pick.type = 0;
                s->pick.flags = 7;
                s->pick.extension = line[37];
                s->pick.parent = line[39];
                s->pick.offset = line[40];
                for (unsigned i = 0; i < 19; ++i) s->pick.path[i] = line[42 + i];
                ok = 1;
            }
            file(vfs, handle, 0, 0, 7);
        }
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
__attribute__((naked, noinline)) static const char *catalog_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"MUSIC   LIB\"\n .balign 2");
}
