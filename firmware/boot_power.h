#pragma once
#include <stdint.h>

// Offline samples in Unicorn. WAKE_PD is read only. Leave stock in charge
// on DC5V, plug transitions, alarms, protection flags or unexpected wake bits.
// WD_CTL bit 0 is a feed strobe. Check the rest of the low six bits.
static inline __attribute__((always_inline)) unsigned stock_only(void) {
    uint32_t wake = *(volatile const uint32_t *)0xc0010028;
    // Stock 0x11ab52 also recognizes power before the wake bit is visible.
    uint32_t power = *(volatile const uint32_t *)0xc0010040;
    uint32_t wd = *(volatile const uint32_t *)0xc003001c;
    return (wake & ~3u) || power > 0x200u || (wd & 0x3e) != 0x1c;
}
