# Using the bootloader's own image writer

**Status, December 17, 2026: changed images install and run. See [the guest notes](guest.md) for what is on the player now. Kid OS itself is not on the player.** The stock BREC contains complete routines for reading, writing and flushing the logical firmware image. It uses them to repair one firmware copy from the other. Calling them from ROM service mode could install a changed primary image without raw NAND programming, without the stock updater and without touching MBREC, BREC or the mirror. The bootloader's existing mirror repair would then be the rollback.

All addresses apply to the pinned 47,104-byte BREC core, loaded at 0x10e900 (file offset plus 0x10e900).

## What the static trace shows

| Routine | Address | Notes |
| --- | --- | --- |
| Main | 0x10ecfa | Memory windows, logging, NAND init, welcome, table creation, image check, repair, kernel |
| Read sectors | 0x11485e | `(sector, buffer, count)`. Masks interrupts. Falls back to the same page in the other copy after an ECC failure |
| Write sectors | 0x119944 | `(sector, buffer, count)`. Returns -1 unless the sector is page aligned |
| Flush | 0x119a84 | Writes the block table when its dirty bit is set |
| Repair | 0x118b9a | `(sectors, mode)`. A read, write loop through buffer 0x104000, then flush. Mode 1 copies mirror to primary. Mode 2 copies primary to mirror and rewrites the marker |
| Page read, program, erase | 0x114af6, 0x114c44, 0x114698 | Controller level. Program status is checked lazily on the next operation |

- A logical block maps to a physical block through a 16-bit table at `[0x2037b4 + 8]`. Geometry comes from the structure at 0x203770 (sectors per page at +0xc, total blocks at +0xe, pages per block at +0x18).
- Writing page zero of a logical block takes a fresh block from the free list, erases the old one and returns it to the list. The remaining pages must follow in order. **A write is therefore a whole-block rewrite.** Each page carries the tag `ff 40`, the logical block number, the page index and an erase count.
- The upstream scan found 14 tagged blocks and a 16 KiB page. With 512 pages per block that gives 8 MiB blocks, seven for the primary and seven for the mirror, matching the 56 MiB mirror offset. The geometry in [the recovery tests](recovery_review.py) (16 sectors, 256 pages, 56 blocks) is synthetic. The real values have not been read from the player.
- With 8 MiB blocks, EBOOK.AP sits in block 6 together with MANAGER, CONFIG, MAINMENU, MUSIC, MENGINE, UDISK and PLAYLIST. The header and directory sit in block 0 with the kernel and drivers. An e-book slot install rewrites blocks 6 and 0 of the primary.
- The page routines translate buffer addresses for DMA only for the data windows and for bank aliases at 0x308000 and above. Ordinary RAM addresses pass through unchanged. Stock itself reads into 0x120000 and 0x148000.
- BREC also uses 0x104000, 0x108200–0x10a8ff, a stack below 0x101800 and its data windows at 0x200000 and 0x300000. The upstream reader at 0x118000 overlaps BREC code and would have to move.

## Read-only RAM snapshot in service mode

The M6 matched the saved identity, capacity and volume UUID. After unmount, stock restarted into service mode (10d6:10d6, no disks). [The probe](ram_probe.c) validated ROM signature 0x3051 and issued only ROM memory reads. No upload, switch, exec or flash command. Two passes are stored under `backups/m6/private/2026-12-17/firmware/ram-state/`. The owner then unplugged, restarted and confirmed normal playback.

| File | Range | SHA-256 |
| --- | --- | --- |
| `ram.bin` | 0x100000–0x12ffff | `964c1ed0478cc57a9957d32e0b1c0b5a096932e7de7fb1f0a9b5ae629c7184aa` |
| `data.bin` | 0x200000–0x207fff | `06cd1f0bc9550a97a07710be4c3ff839b90b3d3b14d8a6ca27902765c273447c` |

- **The complete BREC core is still in RAM at 0x10e900.** Only six bytes differ from the capture, at offsets 0x995–0x99e. They are the base pointer and table cursor that main stores, so BREC ran in this boot before handing over to the ROM.
- **BREC's data windows are gone.** In service mode 0x200000 reads as an alias of 0x100000. The first call in main (0x119700) maps the two windows through 0xc0040000 and fills them with 0x5a and 0xaa. The NAND state at 0x203770 must be rebuilt by running the stock init again.
- The ROM read command cannot read peripheral registers. A request for 0xc0001000 returned RAM from 0x101000. Clock and controller registers need a small RAM program.
- Five bytes near 0x101780 changed between passes, consistent with the ROM's stack.

Build the probe with `firmware/ram_probe.sh <upstream actions_dump.c> <output>`. The script checks the hash of the pinned upstream file at commit aad4d7c.

## Read-only job on the player, December 17

[The job](brec_job.S) runs stock main from a patched RAM copy of BREC and returns to the reader after table creation. [The builder and offline checks](brec_job.py) and [the host program](brec_trial.c) are in this folder. Run `uv run firmware/brec_job.py` for the offline checks. Twenty BREC bytes are patched in RAM only.

| Patch | Purpose |
| --- | --- |
| 0x10ee00 | Skip the welcome routine and its ROM handoff |
| 0x10ee2a | Return to the job after table creation instead of checking the image |
| 0x114c44, 0x114698 | Program and erase become counters. This build cannot write NAND |
| 0x117d94, 0x119496 | Leave the core PLL, system clock and NAND clock as the ROM set them |

- **First attempt lost USB.** Stock init raises the core PLL from 0x88 to 0x90 and rewrites the system clock register. The host saw an I/O error. The reader stops feeding the watchdog after a bus reset, so the player restarted by itself and came back in normal transfer mode about 15 seconds later with the volume and 907-track catalog intact. An unattended watchdog exit from a failed job is therefore observed once, with nothing written.
- **Second attempt completed.** With the clock patches, stock init and table creation ran inside the reader's USB handler and returned. Stock asked for no program and no erase. Clock, PLL, voltage and watchdog registers were identical before and after. The owner then unplugged, restarted and confirmed playback.
- **Both copies read through the stock routine match the capture.** 3,214 pages of the primary and of the mirror, 52,658,176 bytes each, equal `stock.lfi` byte for byte. Results are in `backups/m6/private/2026-12-17/firmware/brec-read/`.
- **Real geometry.** 16 KiB pages, 512 pages per block, 14 image blocks, 2,048 NAND blocks, one chip, 40-bit ECC. The block table maps the primary to physical blocks 2000 and 2002–2007 and the mirror to 2013–2019, matching the upstream scan.
- The free-block pool the write routine draws from holds 26 blocks numbered below 1,024. A rewritten image block would move there. That path is not yet understood or emulated.

Measured in service mode before the job: module resets 0x18603, DEVPLL 0x9e, core PLL 0x88, system clock 0x23000002, module clocks 0x08008603, NAND clock 0x211, voltage register 0x32e75118, watchdog 0x1c.

## How stock writes an image block

Traced in the code and confirmed by [the write rehearsals](brec_write.py), which run stock code against a NAND model built from the captures. Run `uv run firmware/brec_write.py`. It takes several minutes and touches no device.

- **Four dies.** The package answers on four chip selects, 2,048 blocks each. The image, the user disk and their tables are on die 0. Dies 1–3 hold only their own tables in blocks 0–9.
- **Metadata on die 0.** Blocks 0–4 are boot records. Block 5 lists the table blocks. Block 6 holds the zone map with the free-block pool. Block 7 holds the image block table. Each table update appends pages to its block.
- **Starting a block.** A write to page 0 of a logical block marks the image table and the zone map dirty with one odd-numbered page each, erases the old physical block, takes a block from the pool and puts the old one in its place. Data pages follow in order. The old content is gone before the first new page lands.
- **Committing.** Flush writes the image table to the next even page. The zone map stays dirty. Stock commits it only when it evicts a cached map, through 0x1159d4. The job calls that same routine after the flush so both tables end clean.
- **A dirty table at boot** sends stock into a rebuild that scans blocks. This is what follows any unclean power-off in normal use. The captures do not cover what that scan reads, so it has not been rehearsed.
- **Stock ignores a failed program status.** The rehearsal injected one and the write carried on without retry, report or error. Only a readback finds it.
- **The stock repair writes pages up to the end of the image.** Block 6 gets 142 pages. The rest of its new block stays blank.

### What the rehearsals show

| Case | Result in emulation |
| --- | --- |
| Stock table creation on the captured NAND | Rebuilds the windows captured from the player, except two scratch buffers |
| Rewrite block 6 with its own content, flush, commit | Block moves from 2007 to pool block 400. Next boot passes both checks with no repair. Both copies read back as stock |
| Write a changed block 6 and block 0, flush, commit | Next boot accepts the changed primary beside the stock mirror. Readback matches |
| Write stock blocks 0 and 6 back | Primary is stock again |

The model refuses any program or erase of blocks 0–4 or the mirror, any program of a written page and any out-of-order page. None occurred. The model's page content for most user-disk blocks is unknown. No rehearsal read them.

**Limits.** The controller is modeled at the command, address and DMA registers. Timing, ECC and real program or erase behavior at the ROM's clocks are not. The page read is modeled as a function. A power cut is not rehearsed.

## First write on the player, December 17

the owner approved the write immediately beforehand. The Mac was on external power and the player stayed on USB.

- The write-enabled job (`core.bin` SHA-256 `3077435d97ac5690052ba8565608a8e333c97b73889fe7e51c514d203fdd6e5e`) ran stock init with program and erase live. Stock requested neither during init.
- Both copies of block 6 matched the expected 2,326,528 bytes before the write. The job then wrote 142 pages through the stock routine, flushed and committed the zone map.
- **Block 6 moved from physical block 2007 to 416.** No other image block moved. All 142 pages read back raw as good pages with the expected data and tags. The page after the data is blank. The logical readback matched with no stock log line.
- After the reader's reset the player returned to transfer mode in about 28 seconds with the volume UUID and 907-track catalog intact. Stock's startup, manager and USB programs live in block 6, so that boot ran from the rewritten block.
- A later read-only session, after two stock boots, found the table still pointing block 6 at 416, block 2007 back in the free pool, and both copies equal to `stock.lfi` byte for byte. Stock init again requested no program or erase, so stock accepts the tables the job left.

The owner then ejected and unplugged the player and confirmed playback, pause and resume, and the Home menu.

### Two-block rehearsal with stock content

With the owner's approval the same session wrote the install sequence with unchanged content: block 6 (142 pages), then block 0 (512 pages, the directory, kernel and drivers). The host first confirmed that the mirror held the stock block each time.

- Block 6 moved from 416 to 578 and block 0 from 2000 to 596. Every page of both read back raw as good with the expected data and tags.
- The player returned to transfer mode about 28 seconds after the reset, so stock loaded its kernel from the rewritten block 0.
- A following read-only session found the table at 596, 2002–2006, 578 for the primary and 2013–2019 for the mirror, with both copies equal to `stock.lfi`.
- The owner then confirmed normal playback on the unplugged player.

Results are in `brec-write-1`, `brec-after-write-1`, `brec-write-2` and `brec-after-write-2` under the private firmware folder. The image block table on the player now differs from the earlier captures. Offline replays of the older captures still describe the earlier state.

## Stage 0 guest on the player, December 17

[The staged builder](guest_stage.py) keeps the whole stock e-book program and adds a stub in the 228 free bytes after its resident code. Stage 0 is a single branch to the stock entry. It changes 17 bytes of the image, in blocks 0 and 6. SHA-256 `4e43a6babd7052afd9299e2c74bf154cbd562267321957cdeb5aa75e9e75d22e`.

- the owner approved the install. Blocks 6 and 0 were written and every page verified. The player returned to transfer mode about 28 seconds after the reset.
- **BREC accepts a changed primary beside the stock mirror.** After two boots the primary read back as the stage 0 image and the mirror as stock.
- The owner opened E-book from Home on the unplugged player. It showed the stock "Empty disk!" message, which is expected with no text files on the volume, returned to Home, and music played. **The stock loader entered our stub and the stub handed over to stock.**

Later stages are in [the guest notes](guest.md). Rollback of a changed image has not been exercised on the player.

## Install and rollback plan

1. **Keep the boot path stock.** Replace only the e-book application. CONFIG, MANAGER, Home and UDISK stay byte-identical, so a cold USB start still reaches transfer and service mode. Direct startup into Kid OS changes that path and comes after this works.
2. **Install** by writing primary block 6 and then block 0, flushing and committing. Verify every written page raw, with no fallback possible, before leaving service mode.
3. **Roll back** by writing stock blocks 0 and 6 the same way. If the primary fails its check at boot, BREC restores it from the mirror by itself. The mirror is never a write target.
4. **Recover from a hung guest** with the eight-second power restart, then a cold USB start into transfer, service mode and step 3. This still depends on stock not resuming the guest before the USB event. See [USB startup](usb_start.md).

## What is still unproven

- Rollback of a changed image on the player. The same command with the stock block files has only run with stock already in place.
- Recovery from a power cut during a write. It relies on stock's table rebuild and then on BREC's mirror repair, neither rehearsed. Write on external power with a charged battery and do not touch the player.
- The rebuild also rewrites user-disk tables. The [media backup](../backups/m6/README.md) covers the music if that goes wrong.
- The kernel's NAND driver booted and ran USB transfer twice on tables left by the job. Long-term behavior after many such writes is unknown.
- Everything in [the handoff](HANDOFF.md) about the guest itself. An installer only makes hardware iteration possible.

## Running a session

`firmware/brec_session.sh <tools dir> <password file> <output name> [arguments]` checks the identity, unmounts, enters service mode, runs [the host program](brec_trial.c), sends the reader's reset and waits for stock transfer mode with the volume UUID and 907-track catalog intact. The reset path returned to transfer mode unattended in every session on December 17. Build the tools with `firmware/ram_probe.sh` and the artifacts with `uv run firmware/brec_job.py --build <dir>`. A build made with `--writes` leaves stock program and erase live, and the host accepts it only for `rewrite <block> <file> ...`. That mode checks the mirror against the stock block first, writes the pages, flushes, commits and reads every page back raw. It stops without resetting if a page does not verify.

The Mac cannot unmount the volume while its screen is locked. Do not force it.

## Next steps, in order

1. Done. Read-only job built, emulated and run on the player.
2. Done. Registers measured before and after.
3. Done. Both copies read and compared.
4. Done offline. State and metadata captured, stock table creation replayed, block rewrites, install and rollback rehearsed.
5. Done. Block 6 rewritten with stock content, verified raw, booted and read back in a later session.
6. Done with stock content. `rewrite 6 <file> 0 <file>` writes both blocks in one session after checking the mirror against `stock6.bin` and `stock0.bin` in the artifact folder. Rollback is the same command with those two files.
7. Stage 0 done: stub that enters stock. Next stages keep stock in charge of start and exit and add one thing each: a solid color through the stock LCD driver, one cover frame, input, then audio. Install each and start it from the menu with the owner watching.
8. Optional: capture what the table rebuild reads and rehearse power cuts.
