// Guest bank 13 of the e-book slot: play one track through the stock music
// engine and stop it again. The sequence is the one the unattended runs
// proved on the player (firmware/guest.md):
//
//   start the engine with flag 0x80 through the manager, event 0x202
//   load the settings block and send the engine its volume, event 0x332
//   resume as stock does, event 0x338, and give it a second
//   select the track, event 0x318, then play from the start, event 0x313
//   raise the speaker pin the way the stock foreground library does
//
// Stopping is the manager's event 0x204. It needs the caller to be registered
// as the foreground program, which stage 7 does.
#include "guest_play.h"

static unsigned system(unsigned, unsigned, unsigned, unsigned);    // svc 15, operation in r3
static int kernel(unsigned, unsigned, unsigned, unsigned);         // svc 16
static unsigned keys(unsigned, unsigned, unsigned, unsigned);      // svc 9, the key driver
static unsigned exchange(struct request *m, unsigned event, unsigned payload, unsigned recipient);
static unsigned engine_present(void);
static unsigned speaker(void);

// How the engine is started. An unattended check builds other values.
// Unattended runs on the player: with the resume and no waits at all it plays,
// and with one-second waits and no resume it plays. With neither, play is
// accepted and the engine then stops answering. So keep the resume, whose
// reply marks the engine ready, and a short wait for margin.
#ifndef SETTLE
#define SETTLE 20                 // ticks to wait after the start and after the resume
#endif
#ifndef RESUME_FIRST
#define RESUME_FIRST 1            // send 0x338 before the first selection, as stock does
#endif
#ifndef LINKAGE
#define LINKAGE                   // an unattended check includes this file and makes the entry static
#endif
LINKAGE unsigned player(unsigned op, struct selection *pick, struct player *state, void *work) {
    struct request *m = &state->message;
    volatile uint32_t *pads = (volatile uint32_t *)0xc01c0000;
    if (op == STOP) {
        pads[0x200 / 4] &= ~(1u << 23);               // speaker off
        if (engine_present()) {
            exchange(m, 0x204, 23, 0x1201);
            for (unsigned tick = 0; tick < 300 && engine_present(); ++tick) system(1, 0, 0, 49);
        }
        state->started = 0;
        return 0;
    }
    unsigned reply;
#ifndef PLAY_AND_STOP_ONLY          // an unattended check that needs the room
    if (op == PAUSE || op == RESUME) {
        if (!engine_present()) return 0;
        if (op == PAUSE) pads[0x200 / 4] &= ~(1u << 23);
        reply = exchange(m, op == PAUSE ? 0x315 : 0x316, 0, 0x1701);       // resume continues at the stored position
        if (op == RESUME && reply == 0x101) speaker();
        return reply == 0x101;
    }
    if (op == LOUDER || op == QUIETER) {
        // The level lives at offset 0x11 of the settings block, which the first
        // play loaded. The engine takes 0 to 31. The change is not saved.
        volatile uint8_t *level = *(volatile uint8_t *volatile *)0x202f88 + 0x11;
        if (!engine_present()) return *level;
        if (op == LOUDER && *level < 31) ++*level;
        if (op == QUIETER && *level) --*level;
        *(volatile uint8_t *)work = *level;
        exchange(m, 0x332, (unsigned)work, 0x1701);
        return *level;
    }
    if (op == LOAD_STATE || op == SAVE_STATE) {
        // Persist Kid OS state in the stock e-book settings slot (0x200000, 512 bytes).
        if (op == LOAD_STATE) system((unsigned)work, 0x200000, 512, 0x12);
        else system((unsigned)work, 0x200000, 0, 0x13);
        return 1;
    }
    if (op == SET_VOL) {
        volatile uint8_t *level = *(volatile uint8_t *volatile *)0x202f88 + 0x11;
        unsigned v = *(volatile uint8_t *)work;
        if (v > 31) v = 31;
        *level = v;
        if (engine_present()) exchange(m, 0x332, (unsigned)work, 0x1701);
        return v;
    }
    if (op == SEEK) {
        if (!engine_present()) return 0;
        reply = exchange(m, 0x317, *(volatile uint32_t *)work, 0x1701);
        if (reply != 0x101) return 0;
        volatile uint8_t *level = *(volatile uint8_t *volatile *)0x202f88 + 0x11;
        *(volatile uint8_t *)work = *level;
        exchange(m, 0x332, (unsigned)work, 0x1701);
        return speaker();
    }
    if (op == POSITION) {
        uint32_t *answer = work;
        if (!engine_present()) return 0;
        answer[0] = 0;
        m->answer = answer;
        return exchange(m, 0x32f, 0, 0x1701) == 0x101 ? answer[0] / 1000 : 0;
    }
    if (op == POLL) {
        // At the end of a track the engine goes on by itself to another file
        // of the same folder. Query 0x302 answers with the loaded file: a type
        // word, then the location. The answer pointer follows the reply byte.
        uint32_t *answer = work;
        if (!engine_present()) return 1;
        answer[3] = answer[4] = 0;
        m->answer = answer;
        if (exchange(m, 0x302, 0, 0x1701) != 0x101) return 0;
        if (answer[3] != pick->parent || answer[4] != pick->offset) {
            pads[0x200 / 4] &= ~(1u << 23);           // quiet until the next track is selected
            return 1;
        }
        speaker();                                    // follow the earphone
        return 0;
    }
#endif
    if (op == START && state->started && engine_present()) return 1;
    if (!state->started || !engine_present()) {
        unsigned fresh = !engine_present();
        if (fresh) {
            reply = exchange(m, 0x202, 23 | 0x80 << 8, 0x1201);
            if (reply != 0x101) return 1 << 16 | reply;
            for (unsigned tick = 0; tick < 300 && *(const volatile uint8_t *)0x202fbc != 1; ++tick)
                system(1, 0, 0, 49);
            if (SETTLE) system(SETTLE, 0, 0, 49);
        }
        // The settings block 0x202f88 points to is this program's own copy,
        // which its stock main has not loaded yet: 0x40 bytes from address 0 of
        // the settings store, of which 0x2c are copied. The volume is at 0x11.
        volatile uint8_t *settings = *(volatile uint8_t *volatile *)0x202f88;
        uint8_t *block = (uint8_t *)work + 4;
        system((unsigned)block, 0, 0x40, 0x12);
        for (unsigned i = 0; i < 0x2c; ++i) settings[i] = block[i];
        *(volatile uint8_t *)work = settings[0x11];
        exchange(m, 0x332, (unsigned)work, 0x1701);
#if RESUME_FIRST
        if (fresh) {
            exchange(m, 0x338, 0, 0x1701);
            if (SETTLE) system(SETTLE, 0, 0, 49);
        }
#endif
        state->started = 1;
    }
    if (op == START) {
        exchange(m, 0x315, 0, 0x1701);                // the resume started the last stock track, unheard
        return 1;
    }
    reply = 0;
    for (unsigned attempt = 0; attempt < 3 && reply != 0x101; ++attempt) {
        if (attempt) system(100, 0, 0, 49);
        reply = exchange(m, 0x318, (unsigned)pick, 0x1701);
    }
    if (reply != 0x101) return 2 << 16 | reply;
    reply = exchange(m, 0x313, 0, 0x1701);
    if (reply != 0x101) return 3 << 16 | reply;
    // Re-apply the session volume so the engine does not reset it on track change.
    volatile uint8_t *level = *(volatile uint8_t *volatile *)0x202f88 + 0x11;
    *(volatile uint8_t *)work = *level;
    exchange(m, 0x332, (unsigned)work, 0x1701);
    // The stock foreground library drives the speaker from its periodic routine
    // (MUSIC.AP file 0x20b30): set bit 6 at pad offset 0x60, then lower bit 23
    // at 0x200 when the key driver reports an earphone and raise it otherwise.
    return speaker();
}

static unsigned speaker(void) {
    volatile uint32_t *pads = (volatile uint32_t *)0xc01c0000;
    pads[0x60 / 4] |= 0x40;
    if (keys(0, 0, 0, 4) == 1) {
        pads[0x200 / 4] &= ~(1u << 23);
        return 2;
    }
    pads[0x200 / 4] |= 1u << 23;
    return 1;
}

static unsigned engine_present(void) {
    return *(const volatile uint8_t *)(0x202f8c + 24) == 1;          // the engine's task table entry
}

// Token, queue send, wait, release, following MUSIC.AP.
static unsigned exchange(struct request *m, unsigned event, unsigned payload, unsigned recipient) {
    const volatile uint8_t *table = (const volatile uint8_t *)0x202f8c;
    unsigned slot = 0;
    m->event = event;
    m->payload = payload;
    m->recipient = recipient;
    m->reply = &m->result;
    m->result = 0;
    while (slot < 4 && (table[slot * 12] | table[slot * 12 + 1] << 8) != recipient) ++slot;
    if (slot == 4) return 0xe100;
    if (kernel((unsigned)&m->token, 0, 0, 18) < 0) return 0xe200;
    int sent = (int)system(table[slot * 12 + 3], (unsigned)m, 0, 24);
    if (sent >= 0 && kernel(m->token, 300, 0, 20) < 0) return 0xe300;    // keep the token
    if (kernel((unsigned)&m->token, 0, 0, 19) < 0) return 0xe400;
    m->token = 0;
    return sent >= 0 ? 0x100 | m->result : 0xe500;
}

// The kernel returns from a service call through LR.
__attribute__((naked, noinline)) static unsigned system(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #15\n bx lr");
}
__attribute__((naked, noinline)) static int kernel(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #16\n bx lr");
}
__attribute__((naked, noinline)) static unsigned keys(unsigned a, unsigned b, unsigned c, unsigned op) {
    __asm__("svc #9\n bx lr");
}
