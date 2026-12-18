// Stage 6 guest bank: record the audio hardware state while stock plays.
// Runs in the e-book program's task before its stock main. If KIDREG.BIN is in
// the root of the music volume it writes a register snapshot there and goes on.
// Start a song in stock Music, go Home, open E-book, then connect the Mac.
// r0 = row buffer inside the program's zeroed data, with room for the snapshot.
#include "experiments/regs.h"

static unsigned system(unsigned, unsigned, const char *, unsigned);          // svc 15, operation in r3
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);  // svc 17, operation on the stack
static const char *driver_name(void);
static const char *record_name(void);

void stage6(uint32_t *buffer) {
    system(0, 0, driver_name(), 8);
    unsigned vfs = system(0, 7, 0, 0x29);             // a second handle while the engine holds the disk
    if (vfs != 0xffffffff) {
        file(vfs, ':', 0, 0, 0);
        unsigned record = file(vfs, (unsigned)record_name(), 2, 0, 5);
        if (record) {
            buffer[0] = 0x47455252;                   // "RREG"
            buffer[1] = vfs;
            capture(buffer + 2);
            file(vfs, 0, 0, record, 0xb);
            file(vfs, (unsigned)buffer, 1024, record, 0xe);
            file(vfs, record, 0, 0, 7);
        }
        system(vfs, 0, 0, 0x2a);
    }
    system(0, 0, 0, 9);
    for (unsigned i = 0; i < 256; ++i) buffer[i] = 0; // the stock program expects zeroed data
}

__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, const char *c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static unsigned file(unsigned vfs, unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #17\n bx lr");
}
__attribute__((naked, noinline)) static const char *driver_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"nand.drv\"\n .balign 2");
}
__attribute__((naked, noinline)) static const char *record_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDREG  BIN\"\n .balign 2");
}
