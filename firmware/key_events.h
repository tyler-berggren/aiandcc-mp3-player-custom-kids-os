#pragma once
// Offline adapter for mirrored KEY.DRV task 4 packets. Never dequeue or
// acknowledge the system's input here. One caller owns this state.
// Return a short action at release or a single hold action on the threshold.
// A hold is not authorization to shut down. Power still needs a timed guard.
#include <stdint.h>
#include "keys.h"

enum { MENU = 3, POWER = 129, HOLD = 256 };

#if defined(KEY_POLL) || defined(GRID_POLL)
static inline __attribute__((always_inline))
#endif
unsigned key_action(uint32_t *state, uint32_t packet) {
    if (!state) return 0;
    unsigned key = packet >> 8 & 255;
    unsigned phase = packet >> 24;
    if ((packet & 0x00ff00ff) ||
        !(key == LEFT || key == RIGHT || key == PLAY || key == UP ||
          key == DOWN || key == MENU || key == BACK || key == NOTE || key == POWER)) {
        *state = 0;
        return 0;
    }
    if (phase == 0x20) {
        // Duplicate presses must not turn a completed hold into a tap.
        if ((*state & 255) != key) *state = key;
        return 0;
    }
    if (*state == (key | HOLD) && (phase == 0x08 || phase == 0x10)) return 0;
    unsigned previous = *state;
    *state = 0;
    if (previous != key) return 0;
    if (phase == 0x04) return key;
    if (phase == 0x10) return *state = key | HOLD;
    return 0;
}

#if defined(KEY_POLL) || defined(GRID_POLL)
// Single receive for an exclusive foreground task, matching MUSIC.AP 0x2c64.
// The caller must preserve system events and schedule another poll when idle.
#ifdef GRID_POLL
static inline __attribute__((always_inline))
#endif
unsigned key_poll(uint32_t *state, uint32_t *raw) {
    if (!state || !raw) return UINT32_MAX;
    // MANAGER.AP resident SVC 15 veneer. Service completion returns via LR.
    typedef unsigned (*receive_fn)(unsigned, uint32_t *, unsigned, unsigned);
    if (((receive_fn)0x113721)(4, raw, 0, 25)) return UINT32_MAX;
    return key_action(state, *raw);
}
#endif
