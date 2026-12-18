#pragma once
// Stage 8 of the e-book slot: full Kid OS browser on the player.
// Shared by its five banks (0, 13, 14, 15, 16). All state lives in the e-book
// program's zeroed data after the stub's row buffer and rectangle, and is
// zeroed again on exit.
#include "guest_play.h"

enum { BACKGROUND = 0x1084, HIGHLIGHT = 0x7fdb, RAIL = 0x4208 };
enum { GRID, NOW, SEARCH };                           // views
enum { IDLE, PLAYING, PAUSED };
enum { SHUF_OFF, SHUF_COLL, SHUF_ALL };               // shuffle modes
enum { LIST_SEARCH = 0xfffe, LIST_ALL = 0xffff };     // virtual collection IDs

struct kidos {
    struct player player;
    struct selection pick;                            // the track the engine was last given
    uint32_t tabs_sec, captions_sec, track_caps_sec, large;  // pack sectors
    uint32_t track_lens_off, search_off;              // byte offsets of durations and 64B search records
    uint32_t tab_first[4], tab_grid[4];               // per-tab starting collection index and tile-pair sector
    uint32_t pairs;                                   // byte offset in the pack of the playing collection's (cover, row) pairs
    uint32_t catalog_count, catalog_hash, pack_hash;  // RTA4 header signature, matched against MUSIC.LIB
    uint16_t tab_count[4], tab_pos[4];                // per-tab collection count and remembered cursor
    uint16_t covers, playlists, list, track, tracks, cover, coll_cover;
    uint16_t catalog_row, duration, elapsed, search_hits, search_top;
    uint16_t search_rows[3], search_covs[3];          // 3 visible live Search matches at search_top
    uint16_t bg, rail, shuf_seed, shuf_stride;        // tinted colors + coprime-stride shuffle state
    uint16_t idle_ticks, duty_saved, hold_ticks;      // sleep counter, initial PWM duty, hold duration
    uint8_t tab, prev_tab, page, chosen, view, playing, big, shuffle, volume;
    uint8_t bar, asleep, locked, pwr_ticks, bat_low;  // overlay timer, power, lock, hold-off, low-battery
    uint8_t hold_key, hold_fired;
    uint8_t key_idx, qlen;
    char query[16];                                   // uppercase ASCII search query
};

// Bank 14 draws screens from KIDOS.ART. Bank 15 reads collections and catalog.
// Bank 16 draws HUD overlays. Bank 17 handles Search UI and scanning.
// Bank 18 handles saved state restore/save and hold actions (zoom/shuffle/sleep).
enum { DRAW_GRID, DRAW_COVER, DRAW_CAPTION, DRAW_TRACK_INFO, DRAW_PAUSE, DRAW_SEARCH_RES };
enum { HUD_PROGRESS, HUD_SHUFFLE, HUD_BATTERY, HUD_POWERBAR, HUD_POWEROFF };
enum { READ_TRACK, WRITE_KEYS, CHECK_PACK, READ_TINT };
enum { SEARCH_DRAW, SEARCH_SCAN, SEARCH_PICK, SEARCH_KEY };
enum { ACT_RESTORE, ACT_SAVE, ACT_HOLD_FIRE, ACT_IDLE_POWER, ACT_WAKE, ACT_MENU, ACT_BIG_KEY, ACT_TICK };
#define DRAW   ((unsigned (*)(unsigned, struct kidos *, uint16_t *, uint16_t *))0x181c1001)
#define DATA   ((unsigned (*)(unsigned, struct kidos *, uint16_t *))0x181e1001)
#define HUD    ((unsigned (*)(unsigned, struct kidos *, uint16_t *, uint16_t *))0x18201001)
#define SEARCH_OP ((unsigned (*)(unsigned, struct kidos *, uint16_t *, uint16_t *))0x18221001)
#define ACT    ((unsigned (*)(unsigned, struct kidos *, uint16_t *, uint16_t *))0x18241001)
