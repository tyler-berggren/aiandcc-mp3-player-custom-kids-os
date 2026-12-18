#pragma once
// Shared by the stage 7 screen (bank 0) and the player (bank 13) of the e-book slot.
#include <stdint.h>

// What the engine's selection event 0x318 takes: a type word, then a file
// location whose first byte is the disk id, followed by the extension, the
// directory cluster, the directory entry and the path words of a MUSIC.LIB row.
struct selection { uint32_t type, flags, extension, parent, offset, path[19], reserved; };

// One synchronous message, as the stock programs build it.
struct request {
    uint32_t event, payload, token;
    volatile uint8_t *reply;
    uint32_t recipient;
    volatile uint8_t result;
    uint8_t reserved[3];
    void *answer;                 // a query writes its answer where the word after the reply byte points
};

struct player { struct request message; uint32_t started; };

enum { STOP, PLAY, POLL, PAUSE, RESUME, LOUDER, QUIETER, START, POSITION, SEEK, SET_VOL, LOAD_STATE, SAVE_STATE };
// Returns 1 playing on the speaker, 2 playing with the speaker off for an
// earphone, 0 stopped, or step << 16 | reply for a refused request.
// POLL keeps the speaker pin right and returns 1 once the engine has left the
// picked track, which it does by itself when the track ends. PAUSE and RESUME
// return 1 when the engine accepted. LOUDER and QUIETER step the volume and
// return the new level, 0 to 31. START brings the engine up ahead of the first
// PLAY and leaves it paused, so that the first track starts without the wait.
// The work buffer needs 64 bytes.
#define PLAYER ((unsigned (*)(unsigned, struct selection *, struct player *, void *))0x181a1001)
