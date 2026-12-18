# Recovery after a late startup failure

Run `uv run firmware/recovery_review.py` using the private December 17 ROM and MBREC captures. The test verifies their recorded hashes and the MBREC checksum. It uses Unicorn and has no physical device interface.

**A valid internal boot record wins over an available card on the modeled normal path.** The immutable ROM chooses a medium before the kernel or any foreground app runs. A late hang can leave the early checks successful on every reboot. There is no demonstrated physical recovery path from that state.

## Media order in the captured ROM

The [ATJ2157 memory map](https://offer-product.oss-cn-beijing.aliyuncs.com/product/offer/attachment/2216383329196/file/subPdf_856098_375578_20240625-170110885.pdf) in Table 3-2 identifies 0xc0150000 as NAND and 0xc0160000 as SD/MMC. The ROM literal at 0x187c feeds the first path (0x17ec). The literal at 0x13a8 feeds the second path (0x1294). The earlier [reset test](loader.py) substitutes failure at 0x17ec. Its twelve failed checksums belong to the second medium.

The new test models hardware setup, configuration register values and delays, the optional serial call and controller data transfers. It leaves the selection, retry and checksum code intact. Each simulated bad read supplies a damaged checksum with the original 1,024-byte record layout. The counts below describe requests in this experiment. Multiple configurations can address the same data. The counts do not identify the number of actual stored copies.

| Simulated configuration | Valid record supplied | NAND attempts | SD/MMC attempts | Stop |
| --- | --- | ---: | ---: | --- |
| 0 | First read on either medium | 1 | 0 | MBREC |
| 0 | Last NAND attempt or first SD attempt | 192 | 0 | MBREC |
| 0 | First SD attempt only | 192 | 1 | MBREC |
| 0 | None | 192 | 12 | ROM USB setup |
| 0x10 | First read on either medium | 0 | 1 | MBREC |
| 0x08 | First read on either medium | 1 | 0 | Optional serial call returns, then MBREC |

## Source of the boot configuration

The final two configurations are hypothetical. The physical board's configuration word is unknown. The ROM calls its reader at 0x82c with index 3. The table branch at 0x8ea selects 0x90e. The instruction at 0x910 loads a 32-bit word from 0xc0020018. The emulator checks this access directly, with synthetic ready and status bits. Two additional runs with either status check timing out reach NAND first even if the simulated data register contains 0x18. On timeout the ROM uses a zero configuration value.

The reader uses a keyed peripheral interface with eight data words. No front-panel key or GPIO sample was found in this selection logic. Table 3-2 gives no name for the 0xc0020000 block. Its backing store and immutability are unknown. Treating the contents as fuses or as a user-selectable setting would require additional evidence.

The boot branch at 0x24a0 tests bit 3 before the first medium and bit 4 before NAND. The optional call at 0x48c4 reaches 0x1dac, where clock and reset bit 20 correspond to UART0 in the datasheet. The test substitutes a simple return there. It cannot establish pin routing, protocol availability or a usable recovery service. The SD/MMC controller might serve internal storage rather than the removable slot. None of this warrants changing board configuration, altering the boot records or inducing failed reads.

## Pin configuration in the verified boot core

All 32 MFP fields in the captured CONFIG.TXT match BREC offsets 0x40 through 0x5f on both copies and repeat reads. The configuration comment assigns SWD map 0 to GPIO62/63. UART0 has RX 48 and TX 255 (unused). SD0 has a four-bit bus and detect pin 18. SD1 is unused.

This identifies what to compare with a board photo or schematic. It does not establish that pads are exposed, the debug port works, or removable media can override NAND. The ROM makes its initial media decision before loading this table.

## What changes the decision

The strongest software mitigation is to keep the original boot chain and launcher available, with a separately verified supervisor deciding whether the guest may run. Test fallback with a valid boot record and a failed foreground app. A reset must actually occur, the supervisor must run before the app, and its disarmed state must survive that reset. An independent recovery method is still needed for a failure before the supervisor is reachable.

The [connected reset observation](README.md#connected-ram-reader-reset-december-17) started with a stock-requested service session. Neither a normal power cycle nor a disconnect from that session demonstrates entry from a failed installed app. Do not reserve 0x130000 as a persistent restart flag during playback. It falls inside the observed decoder workspace 0x128400–0x1303df in [the media trial](media.py). This is an allocation conflict even without evidence of a specific overwrite.

## What the mirror can repair

Run `uv run firmware/recovery_review.py` and `python3 firmware/verify_backup.py`. Both saved 112 MiB captures contain an exact 8,192-byte copy of the stock header and directory immediately after the mirror image. Both firmware copies remain inside a single physical storage system.

The [offline trace](recovery_review.py) runs the captured decision code at 0x10ee2a. It substitutes check and repair return values, stops before any ROM callback, and omits the NAND writer. Seven cases cover the four primary/mirror outcomes, failure in either repair direction and failed primary recheck. The copy directions come from the boot messages and static analysis of the repair routine.

| Primary result | Mirror result | Boot decision |
|---|---|---|
| Pass | Fast pass | Continue to boot the primary |
| Fail | Full pass | Request repair of primary from mirror and check primary again |
| Pass | Fast fail | Request repair of mirror from primary |
| Fail | Full fail | Reach the ROM callback branch |

Repair errors and a failed primary recheck also reach a callback branch. A branch alone cannot confirm physical USB recovery.

A second trace executes the captured checker at 0x1189f0 using simulated geometry and read-only sector data. The full pass checks the header, counts sectors and checksums 81 files (8,976,384 payload bytes). The extension predicate skips 52 files (43,673,600 bytes) in this build. A flipped app byte fails the full check. A flipped style byte does not. The fast mirror check reads only the first 16 sectors and the 16-sector tail marker. Its checksums cover their headers. It misses the same damaged application and rejects a damaged marker. Keep the stricter complete archive checks.

A third test in `uv run firmware/boot_demo.py` combines the real checker and decision code. The primary is the in-memory e-book trial and the mirror is the original logical image with its captured marker. Both passed together without requesting repair. A flipped byte in the e-book header caused a full mirror check and a request to repair from stock. A flipped marker byte with a healthy primary caused the reverse request. Each trace stops before copying or booting. Physical erase boundaries, flash translation, bad blocks and write interruption are outside this model.

The full check accepted the in-memory e-book trial containing emulator dependencies. The checker never executes the guest or tests a frame. A guest hang cannot select the mirror through this test. A successful primary check and failed mirror check could even propagate that broken guest. Do not count the mirror as a selectable factory backup.

## Where a launch attempt could survive

The settings callback table at BREC offset 0x980 and NAND.DRV at offset 0x800 share the same read entry. The settings writer calls the internal NAND write and flush helpers with the partial flush argument. The trace pins these table entries and call bytes. A settings record and a file on the internal volume share a failure domain. Neither two names nor two partitions establish independent persistence. RAM6 overlaps decoding and stock service state. A removable card would be physically separate, but its availability during startup and power-loss behavior remain untested. No card is required for the manual rehearsal.

The [manual trial](manual_trial.c) has no storage callbacks. A supervisor must reset it at startup and provide only new button events from this boot. One Note tap followed by one M tap permits one decision. Any other event, a hold, a repeat, Back, external power, an unexpected watchdog mode or a restart cancels it. The [tests](manual_trial.py) generate events through the stock key driver, then pass the result through the native routing decision. The saved guest resolves to Home on a fresh boot without the gesture. This is a proposed first-run mode only. The emulator provides the event window, reset boundary, bypass and route invocation. No implementation in the installed stock launcher exists. It cannot recover a failure before the supervisor runs.
