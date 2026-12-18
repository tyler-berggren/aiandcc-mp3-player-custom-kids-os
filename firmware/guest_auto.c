// Unattended test bank for the post-USB scan program (PLAYLIST.AP). Loaded as
// foreground bank 0 and called in that program's task before its stock main.
// It does nothing unless the player is on external power and the host left
// KIDLOG.BIN in the root of the music volume. Then it runs the checks below,
// writes 512 result bytes to that file and stops with interrupts off so the
// watchdog restarts the player into USB transfer mode, where the Mac reads it.
// r0 = 512 bytes of the program's zeroed data to use for the record.
// An experiment can call system((unsigned)out, STASH, 0, 0x13) to save the record so far.
#include <stdint.h>

static unsigned system(unsigned, unsigned, const char *, unsigned);          // svc 15, operation in r3
static unsigned file(unsigned vfs, unsigned, unsigned, unsigned, unsigned);  // svc 17, operation on the stack
static const char *driver_name(void);
static const char *log_name(void);
#ifndef EXPERIMENT
#ifndef AFTER_MAIN
static const char *pack_name(void);
#endif
#endif
// The stock e-book program's slot in the settings store. It rewrites its settings when they look wrong.
enum { STASH = 0x200000 };
#ifdef EXPERIMENT
#include EXPERIMENT          // defines experiment(out, &vfs, &log), which may release and retake the disk
#endif

void auto_test(uint32_t *out) {
    if (!system(0, 0, 0, 0x4f)) return;               // on battery: ordinary use
    for (unsigned i = 0; i < 128; ++i) out[i] = 0;
#ifdef AFTER_MAIN
    out[0] = 0x4e595352;                              // "RSYN"
#else
    out[0] = 0x474f4c52;                              // "RLOG"
#endif
    out[1] = VERSION;
    out[2] = system(0, 0, driver_name(), 8);
    unsigned vfs = out[3] = system(0, 7, 0, 0x29);
    unsigned log = 0;
    if (vfs != 0xffffffff) {
        out[4] = file(vfs, ':', 0, 0, 0);
        log = out[5] = file(vfs, (unsigned)log_name(), 2, 0, 5);     // open to modify
        if (log) {
#ifndef AFTER_MAIN
            // Progress survives a crash in the settings store. Copy what the last run
            // left there to the second sector of the log before doing anything else.
            system((unsigned)out, STASH, (const char *)512, 0x12);
            file(vfs, 512, 0, log, 0xb);
            file(vfs, (unsigned)out, 512, log, 0xe);
            for (unsigned i = 0; i < 128; ++i) out[i] = 0;
            out[0] = 0x474f4c52;
            out[1] = VERSION;
            out[3] = vfs;
            out[5] = log;
#ifndef EXPERIMENT                                    // an experiment needs the room in the bank
            unsigned art = out[6] = file(vfs, (unsigned)pack_name(), 0, 0, 5);
            if (art) {
                out[7] = file(vfs, 0, 0, art, 0xb);
                out[8] = file(vfs, (unsigned)(out + 16), 32, art, 0xd);      // pack header at byte 64
                out[9] = file(vfs, art, 0, 0, 7);
            }
#else
            experiment(out, &vfs, &log);
#endif
#endif
            out[10] = file(vfs, 0, 0, log, 0xb);
            out[11] = 0x454e4f44;                     // "DONE", written with the record
            out[12] = file(vfs, (unsigned)out, 512, log, 0xe);
            file(vfs, log, 0, 0, 7);
        }
        system(vfs, 0, 0, 0x2a);
    }
    system(0, 0, 0, 9);
    for (unsigned i = 0; i < 128; ++i) out[i] = 0;    // the stock program expects zeroed data
    if (!log) return;                                 // no request from the host: carry on as stock
    __asm__ volatile ("cpsid i");
    for (;;) {}                                       // nothing feeds the watchdog now
}

// The kernel returns from a service call through LR.
__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, const char *c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static unsigned file(unsigned vfs, unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #17\n bx lr");
}
__attribute__((naked, noinline)) static const char *driver_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"nand.drv\"\n .balign 2");
}
// Plain names are compared with the raw 11-byte directory entry.
__attribute__((naked, noinline)) static const char *log_name(void) {
#ifdef AFTER_MAIN
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDSYNC BIN\"\n .balign 2");
#else
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDLOG  BIN\"\n .balign 2");
#endif
}
#ifndef EXPERIMENT
#ifndef AFTER_MAIN
__attribute__((naked, noinline)) static const char *pack_name(void) {
    __asm__("adr r0, 1f\n bx lr\n .balign 4\n1: .asciz \"KIDOS   ART\"\n .balign 2");
}
#endif
#endif
