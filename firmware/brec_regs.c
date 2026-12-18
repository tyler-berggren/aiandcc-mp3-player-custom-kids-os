// Aligned register reads for the BREC job trial. Runs at any address through
// the temporary reader. Writes only its result block at 0x11ac00. The mapping
// and NAND blocks are read only when their clocks are already enabled.
#include <stdint.h>

static inline uint32_t reg(uintptr_t address) {
    return *(volatile const uint32_t *)address;
}

void *entry_main(void) {
    volatile uint32_t *r = (volatile uint32_t *)0x11ac00;
    uint32_t enable = reg(0xc0001008);
    r[0] = (uint32_t)(r + 2);
    r[1] = 0x78;
    r[2] = 0x53474552;                 // "REGS"
    r[3] = reg(0xc0000000);            // module resets
    r[4] = reg(0xc0000110);
    r[5] = reg(0xc0000114);            // core PLL
    r[6] = reg(0xc0001000);            // system clock select
    r[7] = reg(0xc0001004);
    r[8] = enable;                     // module clocks
    r[9] = reg(0xc000100c);
    r[10] = reg(0xc0001010);           // NAND clock
    r[11] = reg(0xc0010000);           // core voltage
    r[12] = reg(0xc003001c);           // watchdog
    r[13] = reg(0xc01c0000);           // JTAG and pad control
    for (int i = 0; i < 8; i++) r[14 + i] = 0xffffffff;
    if ((enable & 0x600) == 0x600) {
        r[14] = reg(0xc0040010); r[15] = reg(0xc0040014);
        r[16] = reg(0xc0040300); r[17] = reg(0xc0040304);
    }
    if ((enable & 3) == 3) {
        r[18] = reg(0xc0150000); r[19] = reg(0xc0150004);
        r[20] = reg(0xc0150008); r[21] = reg(0xc0150038);
    }
    uint32_t stack;
    __asm__ volatile ("mov %0, sp" : "=r"(stack));
    r[22] = stack;
    r[23] = reg(0xe000ed08);           // vector table
    return (void *)r;
}
