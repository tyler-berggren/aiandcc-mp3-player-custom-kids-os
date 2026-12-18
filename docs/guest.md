# Guest bring-up in the e-book slot

**Status, December 17, 2026: our code selected a track and the owner heard it play.** The unattended test image with the play experiment is installed, with the stage 6 register recorder in the e-book slot, which only acts when `KIDREG.BIN` is on the volume. The post-USB scan program carries our hook, which does nothing unless the player is on external power and `KIDLOG.BIN` is in the root of the music volume. Stage 5, the last image tested by hand, showed four real covers read from `KIDOS.ART`. Everything else on the player is stock. Kid OS itself is not installed.

Every stage keeps the complete stock e-book program. [The builder](guest_stage.py) adds a stub in the 228 free bytes after the program's resident code and points the header entry at it. The stub ends in the stock entry, so stock still owns the program's start and exit. With no text files on the volume the stock program shows "Empty disk!" and returns to Home. Larger code goes in foreground bank 0, whose slot the stock program leaves empty, stored in unused header padding at file offset 0x2200.

Run `uv run firmware/guest_stage.py <stage> <new folder>` to build and check a stage offline. Install with `firmware/guest_install.sh` only with the owner's approval for that image. See [the writer notes](writer.md) for the installer.

## Results on the player

| Stage | What it adds | Image bytes changed | Owner saw |
| --- | --- | --- | --- |
| 0 | Stub that branches to stock | 17 | "Empty disk!", Home, music plays |
| 1 | Green screen for one second through the stock LCD driver, then a sleep service call | 121 | Green, then "Empty disk!" |
| 2 | A call into our own bank 0, which paints blue | 199 | Green, blue, "Empty disk!" |
| 3 | Button test in bank 0: reads the key queue and paints a color per press | 441 | Every listed button gave its color. Back ended it |

| 4 | Mount, open `KIDOS.ART`, draw four covers, all inside the program entry | 678 | Gray, then the watchdog restarted the player |
| 5 | The same code inside the program's own task, with progress colors | 716 | Four covers until Back |
| 7 | Cover grid with a frame the buttons move, and the center button plays the framed cover's first track through a player in a second bank | 1,983 | Heard the picked cover's song from its beginning on the speaker. A second pick changed the song. Back stopped the music and returned to "Empty disk!" and the menu |
| 8 | The first Kid OS screens: paged cover grid with a page rail, playlists that play through, a large now-playing cover, previous and next, pause, volume, sliding screens | 4,228 | Everything worked. Corrections from the owner over five builds are listed under Stage 8 below, each confirmed after its fix |

Each install wrote blocks 6 and 0, verified every page and returned to transfer mode about 28 seconds after the reset. After stage 0 a readback showed the stage 0 primary beside the stock mirror.

## What this establishes on hardware

- The stock loader accepts a changed e-book module and enters our resident code.
- Direct calls to the LCD driver work from an application entry: window at 0x119bd8 with x, y, width, height, and rows at 0x1197d4 with RGB565 high byte first.
- `svc 15` with the operation in r3 works from our code and returns through LR. Operation 49 sleeps in 10 ms ticks. Operation 25 receives from queue 4.
- The stock bank handler pages in a bank of ours on first call.
- **Key codes.** Left 4, center 5, Right 6, music note 10, Back 128, Up 130, Down 131 and M 3 match the offline tables. A press has phase 0x20 in the top byte and a release 0x04.
- The side volume buttons and the lock switch send other codes. The test showed them as stripes and the owner could not read the values. They are still unknown.

## Reading files

Stage 5 follows what the stock file selector and e-book program do, with one service call each. The operation number for `svc 17` goes on the stack and equals the index in the FAT driver's own table.

| Step | Call |
| --- | --- |
| Install the storage driver | `svc 15` operation 8 with 0, 0, `"nand.drv"` |
| Mount | `svc 15` operation 0x29 with 0, disk 7, 0. Returns a handle or -1 |
| Change to the root | `svc 17` operation 0 with handle, `':'` |
| Open | `svc 17` operation 5 with handle, name, mode 0. Returns a file or 0 |
| Seek, read | `svc 17` operations 0xb and 0xd with handle, value, value, file |
| Close | `svc 17` operation 7 with handle, file |
| Unmount, release | `svc 15` operation 0x2a with handle, then operation 9 with 0 |

Four things had to be found on the player, each from what the owner saw:

- **Run in the task, not the entry.** In the entry the mount never returned and the watchdog restarted the player about eleven seconds later. From stage 5 the stub replaces the task function's call to the stock main at 0x11007c and ends in that main.
- **The internal disk is id 7.** The stock e-book program's data table lists 7 and 0x10. Disk 0 hung or was refused.
- **Change to the root after mounting.** Stock does. Without it the open failed.
- **A plain name is the padded directory form, `"KIDOS   ART"`.** The lookup compares it with the raw 11-byte entry. A UTF-16 name behind an FF FE mark only matches long-name entries, and a file the Mac writes with an upper-case 8.3 name has none.

A hung guest in the entry recovered by itself through the watchdog, twice, with playback normal afterward. A hang inside the task would not, because the manager keeps feeding the watchdog.

`KIDOS.ART` (9,381,920 bytes, pack `eed4e5eb…`) is in the root of the music volume. Rebuild and recopy it when the catalog, playlists or covers change.

## Unattended testing

[The unattended image](guest_auto.py) hooks PLAYLIST.AP, the program stock starts by itself after the Mac ejects the volume. It has the same layout as the e-book program, with 384 free resident bytes and an empty bank 0. [The bank](guest_auto.c) runs in that program's task before its stock main.

1. `firmware/guest_auto.sh` installs the image, writes a zeroed `KIDLOG.BIN` to the volume and ejects it.
2. Stock leaves transfer mode and starts the scan program. On external power the hook mounts the disk and opens `KIDLOG.BIN` to modify (mode 2). Without that file, or on battery, it goes straight on to the stock main.
3. It runs its checks, writes a 512-byte record with `svc 17` operation 0xe, closes, unmounts, masks interrupts and loops. The watchdog restarts the player, which comes up in transfer mode because USB is attached.
4. The script waits for the volume, copies the record and deletes the file.

**The first cycle worked on December 17 in 30 seconds from eject to record**, with nobody at the player. The record showed the mount handle, both files opened, the 32-byte `RTA2` header of the pack read correctly and the write accepted. Add a check by passing a C file with an `experiment(out, vfs)` function to the builder.

### Engine start, unattended

[The engine experiment](experiments/engine_start.c) sent the manager a create-application request (event 0x202, application 23 with flag 0x40) from our task, using the token, queue send, wait and release sequence seen in MUSIC.AP.

- Before: the task table at 0x202f8c held only the manager (signature 0x1201, queue 0) and the foreground program. The engine status byte at 0x202fbc was 0.
- The exchange returned and the manager's reply byte was 1.
- After: a third table entry held the engine (signature 0x1701, queue 2) and the status byte was 1. The engine was registered by the time the reply arrived.

No track was selected or played. The player restarted as planned and the record came back in the file.

### Select and play, unattended

[The play experiment](experiments/play_track.c) reads catalog row 78 from `MUSIC.LIB`, gives the disk up, starts the engine, selects the row (event 0x318), asks for play (0x316) and then tries to find out whether anything is playing. It took a dozen cycles. What they established on the player:

- **The engine accepts the selection only with the disk id in the file location.** The words after the type are a stock file location and its first byte is the disk. With 0 the engine answered 2. With 7 it answered 1.
- **The engine needs to mount the disk itself.** While our task held the mount, the engine's own handle at 0x200808 stayed -1 and it refused the selection. After we unmounted, its handle was 0.
- **Do not release the storage driver while the engine is in use.** Four runs that called `svc 15` operation 9 before starting the engine restarted without a record. Unmount and keep the driver.
- **Play is accepted, then the engine stops answering.** The play reply was 1 and the engine state byte at 0x20090c became 2. After that every query the stock Music program uses (0x32d to 0x330, 0x313, 0x32b) timed out and the engine's queue filled. A pause request timed out too.
- **Nothing shows the position advancing.** No word in the engine's data changed over two seconds. The playback module's context, which 0x200804 points to, could be read from our task. Its word at +0x134 stayed at 35,677.
- **Our own message queue stayed empty**, so the engine was not waiting on messages to the foreground program.
- **A stop request for a stuck engine never completes.** The manager's stop is event 0x204 with the application number. With an idle engine it returned at once and the engine left the task table. After play it timed out, the manager stayed blocked and the watchdog restarted the player about eleven seconds later.
- A mount requested while the stuck engine held the disk returned a second handle, 1, and the record written through it survived. Whether two mounts are safe in general is unknown.

**No sound came out.** The owner listened at the built-in speaker through one more run of the same image and heard nothing while the engine sat in its playing state for about twenty seconds. The record was the same as before. So the engine is stuck silent, not playing unheard.

The engine's play routine at 0x1a0b1840 only acts from state 1. It sets the file, registers a callback, issues playback module commands 0x15 and 0x19 and sets state 2, and it returned success. The stall comes after that. A decoder thread that never runs, or one blocked on audio output while holding the lock the engine's status poll takes, would both fit. Neither is shown.

### The sequence that plays

Starting the engine the way the stock Music program does when it resumes fixed the stall. Three unattended runs:

| Sequence | Result |
| --- | --- |
| Start with flag 0x40, select (0x318), play (0x316) | Play accepted, then no answers and no sound |
| Start with flag 0x80, then 0x338 | Plays. The position query 0x32f read 36,565 ms and 38,811 ms about two seconds apart. Pause (0x315) answered 1 and the state went to 1 |
| Start with flag 0x80, 0x338, wait a second, select row 78, play | Plays the selected file. The file query 0x302 returned disk 7, `MP3`, cluster 0x18d, entry 0x180, which is row 78. The position advanced from 37,949 ms to 40,143 ms |

- **Our code selected a track and the engine played it and kept answering.** Queries go out with the answer buffer's address in the word after the reply byte. 0x32e returns the play status, 0x32f the position in milliseconds first, 0x302 the loaded file's location after a type word.
- After resume alone the loaded file was the owner's last song, at type 3 with disk 7 and directory depth 1. Our selection is type 0 with depth 0 and was accepted.
- **The new track started near the old position**, about 38 seconds in, not at the beginning. Event 0x316 is resume: it plays from the stored position. See From the start and a clean stop below.
- **Stopping the engine timed out**, also after a pause. The cause was our own task, not the engine. See below.
- These three runs were silent. See Sound below.

### Sound

**The owner heard the selected track through the speaker, "sounded perfect".** Getting from a decoding engine to sound took the owner's ears on seven runs and one comparison.

- The engine decoded with its position advancing and the speaker silent. Stock Music is audible on the speaker both on USB power and unplugged, so the test setup was not the cause.
- **Load the system settings first.** In our task 0x202f88 pointed at the scan program's own settings block, still empty. Offset 0x11 is the volume and 0x19 the speaker switch. The hook now reads 0x40 bytes from address 0 of the settings store and copies 0x2c of them there. They read volume 19 and speaker on.
- **Send the engine a volume.** Event 0x332 with a pointer to the level. The reply was 1. Still silent.
- Making the stock foreground program's own amplifier and volume calls to the audio driver (`svc 11` operations 0 or 2, 0x17 to 0x19 and 4, and `svc 9` operation 3) was still silent.
- **A register comparison found it.** [Stage 6](guest_stage6.c) in the e-book slot wrote a snapshot of the codec, clock, power and pad registers to a file while stock played aloud. The same snapshot during our silent playback differed in three places: pad output bit 23 at 0xc01c0200 was low, clock register 0xc0001030 held 0 instead of 0x201, and bit 1 of codec register 0xc0180008 was clear.
- Writing those three by hand during our playback produced sound.

The settings load, the volume message and the register writes are all in [the play experiment](experiments/play_track.c), built with `RESUME_THEN_SELECT NO_PROGRESS POKE`.

**The speaker pin has no stock call behind it. The stock foreground library writes the pad register itself.** Its periodic routine (MUSIC.AP file 0x20af6, in the bank at 0x18dc1a00) does this while the engine plays and the speaker setting at offset 0x20 of the settings block is 1: set bit 6 at 0xc01c0060, then ask the key driver for the earphone (`svc 9` operation 4). With an earphone, or with the mute byte at 0x202fbc+0xc set, it clears bit 23 at 0xc01c0200. Otherwise it sets it. When nothing plays it clears the bit. So our code has to drive the pin the same way, and [the player](guest_play.c) does.

- None of the stock driver calls moves the pin. A run made each one in turn (`svc 11` operations 2, 0x17, 0x18, 0x19, 4 and 0x24, `svc 9` operation 3) and read the registers after each: the pad word stayed 0x00280000 and 0xc0001030 stayed 0.
- **The pin alone is enough.** The player raises only the pin, and the owner heard stage 7 play. The writes to 0xc0001030 and the codec bit in the earlier audible run were not needed.

### From the start and a clean stop

Both are solved, unattended, on December 17.

- **Event 0x313 plays the selected track from its beginning.** The engine's transport events: 0x313 play, 0x314 stop, 0x315 pause, 0x316 resume, 0x317 seek to a given position, 0x318 select. Play and resume call the same routine at 0x1a0b1840 with mode 0 and 1. Mode 1 seeks to the stored position, which is why 0x316 started the new track 38 seconds in. After 0x313 the position query read 3,657 ms and then 5,642 ms.
- **The stop request failed because the manager had stopped listening.** Our code runs before the host program's stock main, which is where a program registers itself in the task table at 0x202f8c. The manager's main loop counts three seconds without a foreground entry (byte 0 of the entry at 0x202f98) and then waits for a program to exit, taking no more requests. Every request to it after that timed out. That, not the engine, was the timeout after play.
- **Register first, then the manager's stop works at once**, also while a track plays. Write the entry as the stock routine does: in use, application number, type 1, queue 1, the word 0x01010001 with the number in the second byte (20 for the scan program, 4 for the e-book program). Put the old word back before entering the stock main. With that, event 0x204 answered 1, the engine took the quit message 0x102, went to state 0 and left the task table within one tick. Our mount afterwards succeeded.
- The engine's own stop event 0x314 also answers 1 and is not needed before the manager's stop.
- This also explains stage 5: while the covers showed, the manager sat in that wait and came back when the e-book program exited. From stage 7 on it stays in service, and it refreshes the watchdog itself.

### The player, unattended

[The player](guest_play.c) is the code stage 7 puts in a second bank. [A check](experiments/player_check.c) ran the same source from the scan program's task: catalog row 187 played from its start (positions 1,584 ms and 3,096 ms), the key driver reported no earphone, the pad word went from 0x00280000 to 0x00a80000 and back, the engine left the task table and the disk mounted again. 36 seconds, nobody at the player.

### What a playing engine allows

One unattended run with a 28-second track, December 17:

- **Our own mount works beside the engine's.** With the engine playing, a mount returned handle 1, a catalog read returned its 256 bytes, the unmount succeeded and the position kept advancing. The order matters: the engine has to mount first. So the browser mounts for each read and never holds the disk across an engine start.
- **Pause is 0x315 and resume 0x316.** While paused the position stood still at 1,619 ms and then went on.
- **Volume 0x332 answers while playing.** The engine takes levels 0 to 31 through a table.
- **At the end of a track the engine goes on by itself** to another file of the same folder: after row 174 ended it had row 161 loaded and playing. The browser therefore asks for the loaded file (0x302) five times a second and, when it is no longer the picked one, lowers the speaker pin and selects the playlist's next track.

### Starting the engine quickly

The first sequence waited a second after the engine start and another after the resume. Four unattended runs on December 18: with the resume 0x338 and no waits it plays, with the waits and no resume it plays, and with neither the play request is accepted and the engine then stops answering. The resume's reply marks the engine ready. The player keeps the resume and waits 0.2 seconds twice.

Stage 8 starts the engine as soon as the first grid is drawn and pauses it. A pick two seconds later played from the start in an unattended run.

### Where the time goes on a screen change

Timed unattended with the engine's position as the clock, for the 232 lines of a large cover:

| Step | Time |
| --- | --- |
| 232 seeks, each with a read of 464 bytes | 1.3 s |
| The same 232 sectors read whole, in order | 0.2 s |
| 58 seeks, each with a read of four sectors | 0.3 s |
| 232 one-line windows, pixel rows and scroll commands | 0.2 s |
| Mount, open, close, unmount | under 0.1 s |

Partial reads were the cost. The screen bank now reads four sectors at a time.

**The top half of a bank's window is free memory.** A bank is loaded at offset 0x1000 of its window and is at most 0x800 bytes. A probe wrote and read back 0x18001800 to 0x18001fff, and file reads into it returned pack pixels. The screen bank uses 0x181c1800 as its 2,048-byte read buffer. It is lost when another bank is called.

### The panel

The panel takes the standard display commands. The stock driver's window routine sends 0x2a, 0x2b and 0x2c through its command routine at 0x119701 and data routine at 0x119727 (buffer, count, 1), between bus calls at 0x119b71 and 0x119b9f. Through the same routines 0x33 declares a scrolling area and 0x37 sets the memory line shown at the top. The owner confirmed that screens slide.

- **Vertical slides are real.** Each new line is written where the old screen has just scrolled out.
- **The panel cannot scroll sideways**, and there is no memory for a frame. A cover that comes from the side is drawn one pixel column at a time, a window one pixel wide and 232 high. That needs the cover by column: `KIDOS.COL`, which [art_columns.py](art_columns.py) derives from the pack. Without the file the cover slides vertically.

### Stage 8

[The screen](guest_kidos.c) is bank 0, [the drawing](guest_kidos_draw.c) bank 14, [the playlist and catalog reads](guest_kidos_data.c) bank 15 and [the player](guest_play.c) bank 13. All state is 180 bytes of the e-book program's zeroed data.

The owner's corrections, each confirmed after the fix:

| Owner saw | Change |
| --- | --- |
| Page marks were horizontal bars. Pages wiped in from the top | A vertical rail on the right with an arrow at each end, as in the simulator. Screens slide through the panel's scroll commands |
| The rail slid with the page. Picking a collection was very slow | The rail is cleared before a slide and drawn when the page lands. The cover is drawn before the engine start, and the start lost its long waits |
| Slides fine, picking a collection still lagged | Four sectors a read: 1.5 seconds a screen became 0.5 |
| A little delay before sound. Previous and next should move the art sideways | The engine starts behind the grid and sound comes before the cover. Covers sweep in from the side |
| The upper side button made it quieter | Key 9 is louder and key 7 quieter |

Keys: M 3, Left 4, center 5, Right 6, the lower side button 7, the upper side button 9, note 10, Back 128, Up 130, Down 131. Keys a stage has no use for go to `KIDKEY.BIN` on exit when that file exists.

### Progress that survives a crash

A run that restarts early leaves no record in the file. The hook now saves the record so far in the stock settings store at each step (`svc 15` operation 0x13 with buffer and address, 512 bytes) and the next run copies it into the second sector of the log (operation 0x12 with buffer, address, length). It uses the stock e-book program's slot at address 0x200000, so that program's saved settings are gone. The first run after this was added returned the e-book settings themselves, which shows the read works.

What this cannot observe: the screen, sound and buttons. Those still need the owner. A hang inside the hook would also need the owner, because the manager keeps feeding the watchdog while a task is stuck.

## Limits of these stages

- Stages 0 to 4 ran inside the program entry, where the manager waits. Stage 5 runs in the e-book program's task before its stock main, so the rest of the system keeps running.
- Stage 5 was tested with music paused or stopped. Mounting while the music engine has the disk open is untested.
- Stage 7 has one page of four covers and plays only the first track of each.
- Stage 8 knows playlists only: no Artists, Albums, Movies & Shows or Search, no single large cover grid, no tinted background, no elapsed time, no hold to seek, no shuffle, no battery or sleep screens.
- The volume a stage 8 session sets is not saved. Stock's stored level comes back with the next engine start.
- When a track ends there can be up to 0.2 seconds of the engine's own choice before the playlist's next track starts. The speaker is lowered as soon as it is noticed. The owner has not listened for it.
- `KIDOS.COL` is paired with the pack by its header only on the Mac. The player checks its magic and cover count.
- Stage 7 puts code in a second foreground bank, slot 13 at 0x181a1000, which stock leaves empty. The stock bank handler loads it offline and the owner's stage 7 test ran it on the player, with calls between the two banks in both directions.
- **Rollback of a changed image ran on the player on December 18.** With stage 8 installed, [the install script](guest_install.sh) wrote the stock blocks 6 and 0 kept beside the write artifacts. Every page verified, stock booted to transfer mode in 28 seconds and the catalog matched. Stage 8 was then installed again the same way.
- Rollback needs the installed image to reach USB transfer mode, because that is the only known way into service mode. An image that hangs before that has no proven way back. Every stage so far changes only the e-book and scan programs, which that path does not run.

## Next

1. Grow stage 8 toward the simulator's browser: the other tabs, the single large cover grid, elapsed time, hold to seek, shuffle.
2. The stock exit to Home from our own task.
3. Replace the e-book program with the cover browser, and after that consider direct startup.
