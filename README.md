# Kid OS — Custom Visual Firmware for the $36 Aiandcc M6 MP3 Player

> **Or: How Three AI Agents (Astra, Fable, and Neon) Burned Hundreds of Dollars in Tokens Over Two Full Days to Reverse-Engineer a $36 MP3 Player So a 4-Year-Old Could Pick *Bluey* and *Frozen* Songs Without Learning to Read First.**

![Kid OS Pixel-Exact Screenshots: Movies & Shows, Albums, Now Playing, and Live Search](assets/kidos-showcase.png)
*Actual 240×320 RGB565 screens rendered directly from Kid OS's on-device `RTA4` artwork pack: Movies & Shows grid, Albums grid, Now Playing, and Netflix-style live Search with inline 32×32 covers.*

## Try the Interactive Browser Mockup (Astra's Design Session)

Before writing a single byte to NAND, **Astra** designed and iterated on the full UX in a standalone interactive HTML simulator of the physical M6 player (clickable face buttons, side volume/power/lock controls, 5 tabs, 1×1 zoom, search, sleep/power-off):

- Open [`simulator/inline.html`](simulator/inline.html) directly in any browser (zero server, zero dependencies — self-contained with embedded artwork).
- Edit [`simulator/player.html`](simulator/player.html) and rebuild against your own MP3 library with [`simulator/build.py`](simulator/build.py) (see [`simulator/README.md`](simulator/README.md)).

### Custom System Menu Icon ("Kid OS")

![Kid OS System Menu Icon Preview](assets/kidos-icon-preview.png)
*Unselected (left) and highlighted (right) 53×48 headphones + heart icon patched directly into the stock M6 system menu alongside the `"Kid OS"` label.*

## The Story

The dev's daughter is four years old. She loves music. She does not yet read scrolling 8-pixel-tall text menus like `03_Super_Simple_Songs_Vol_4_Final_v2.mp3`.

Most budget MP3 players assume their user has a reading level somewhere above preschool and the patience of a Linux kernel maintainer. The **$36 Aiandcc M6** (64 GB internal NAND, 240×320 color LCD, physical buttons, speaker + headphone jack, zero Wi-Fi/YouTube/algorithms) has *great* hardware for a four-year-old — and a stock firmware UI that feels like it was designed in 2006 by someone who hated album art.

So naturally, instead of buying a Yoto Player or printing out a binder of NFC cards like a normal person, we did the only reasonable thing:

**We assembled a 3-agent reverse-engineering squad — Astra, Fable, and Neon — and spent 2 full days (and what would easily be hundreds of dollars in API tokens) tearing apart an undocumented Actions Semiconductor ATJ2157 ARM Cortex-M4F firmware image from scratch, without opening the plastic case or soldering a single wire.**

- **Day 1 (Astra & Fable):** Identified the ATJ2157 SoC over USB, entered ADFU service mode (`10d6:10d6`), extracted the full 52.6 MB LFI firmware image and BREC bootloader via RAM-resident probes, mapped the NAND block tables, built a cycle-accurate Unicorn emulator harness for the stock kernel/LCD/key/audio drivers, proved safe page-by-page NAND block rewrites with mirror verification, and achieved first audible MP3 playback from custom guest C code.
- **Day 2 (Neon):** Built the full 7-bank **Kid OS** visual browser, live FAT32 catalog reader, one-command library + artwork sync (`sync_m6.py`), Netflix-style live Search with inline 32×32 album covers, direct-boot resume via `CONFIG.AP`'s `0x380000` VM slot, BREC hardware backlight sleep/wake, 2.3-second red progress-bar clean power-off, calibrated low-battery HUD, Lock switch lockout, 15-second Back-hold escape to stock, and a custom **"Kid OS"** headphones-and-heart icon patched directly into the stock system menu.

Was it economically rational to spend ~$300+ in compute to customize a $36 device? Absolutely not.
Does a 4-year-old now independently browse 1,000 songs by album art, *Bluey* episodes, Disney movies, and playlists without asking for a parent's phone? **100% worth it.**

---

## What Kid OS Does

Everything runs natively on the ATJ2157 Cortex-M4F inside the stock `EBOOK.AP` slot (leaving the bootloader, kernel, USB mass storage, and recovery mirror untouched):

- **5-Tab Visual Cover Browser (`RTA4` artwork pack):**
  - **Artists**, **Albums**, **Playlists**, **Movies & Shows**, and **Search**
  - 2×2 album-art grid with crisp anti-aliased captions and track counts
  - **1×1 Big Cover Mode** (hold `M` for 0.5s to toggle) for extra-big art
- **Netflix-Style Live Search:**
  - Compact 6×5 on-screen keyboard (`A–Z`, real Space, Backspace, red `CLR`, mint `GO`)
  - Live-updating, infinitely scrollable results list right below the keyboard with **inline 32×32 album/show cover thumbnails** (so a pre-reader can still recognize results as a parent types!)
  - Zero flicker while navigating keys; `Back` from results jumps back to the keyboard; second `Back` returns to the last library grid
- **Snappy Playback & Now Playing:**
  - Full-bleed 232×232 cover art, crisp 14pt title + 12pt artist, live progress bar, elapsed time (`0x32f`), track counter, duration, and pause badge
  - **Shuffle Collection** (hold `Note`) and **Shuffle All** (hold `Center`) using coprime-stride permutation
  - Volume persists across track changes (`0x332`) and power cycles
- **Kid-Proof Power, Sleep & Lock Controls:**
  - **Direct Boot into Kid OS:** persists `saved_id = 4` (`ebook.ap`) in `CONFIG.AP`'s `0x380000` VM slot so every power-on lands quietly on the Kid OS library grid (with saved tab, cursor, zoom, and volume — no surprise autoplay)
  - **Clean Power-Off Bar:** holding Power (~2.3s) fills a red bar left-to-right across the top edge, saves state, stops audio cleanly, and runs stock PMU shutdown; releasing early cancels cleanly
  - **30s Screen-Off Sleep:** drives the ATJ2157 BREC backlight PWM (`0xc0190418`) and GPIO pin (`0xc01c005c` / `0xc01c0220` bit 22) directly while audio keeps playing; wakes on Power tap (`0xc001002c` bit 1) or any nav button
  - **Real Lock Switch Lockout:** honors the hardware Hold/Lock switch (`key 12`/`13` + `0xc01c0234` bit 24) without freezing the playback timer
  - **Accidental-Exit Guard:** short `Back` taps on the top-level grid stay in Kid OS; holding `Back` for **15 seconds** from anywhere escapes cleanly to the stock system menu
  - **Calibrated Low-Battery Indicator:** reads `PMU_BATADC_DATA` (`0xc001003c & 0x3ff`) against the exact stock `CONFIG.AP` voltage thresholds (`< 749` amber, `< 706` red; hidden when healthy or charging)
- **Restyled Stock System Menu Tile:**
  - Patches `mainmenu.sty`, `common.sty`, and `cm_blue.sty` (block 3) so the E-book tile displays **"Kid OS"** and a custom bold geometric headphones-and-heart icon
- **One-Command Sync (`firmware/sync_m6.py`):**
  - Mirrors your MP3 library onto FAT32 without macOS `rsync`/AppleDouble churn, triggers stock `MUSIC.LIB` indexing automatically via an `AFTER_MAIN` hook in `PLAYLIST.AP`, returns to USB transfer mode unattended, reads the live FAT32 catalog, rebuilds `KIDOS.ART`, verifies SHA-256 readback, and ejects cleanly

---

## Key Reverse-Engineering Findings (ATJ2157 / Aiandcc M6)

If you or your agents are hacking on an Actions ATJ2157 player, here are the hard-won discoveries that saved us from bricking our only device:

1. **Zero-Padding Bank Injection (`EBOOK.AP`):** Stock `ebook.ap` has ~51 KB of unused zero-padded regions in its LFI file layout and 47 unused bank table slots (`0x800 + 12 * bank`). Kid OS splits cleanly into **7 Thumb-2 `-Oz -fropi` banks** (`0x18001000` + `0x181a1000..0x18241000`) patched into zero padding with zero relocation tables and zero changes to stock resident code beyond a 136-byte stub.
2. **FAT32 `fseek` is O(clusters):** On this ATJ2157 VFS (`svc 17` op `0xb`), every `fseek` walks the FAT cluster chain from the start of the file. On a 50 MB `KIDOS.ART`, 68 seeks per screen caused multi-second lag. Switching to strictly sequential 4-sector (2 KB) reads dropped Now Playing to **2 seeks (~200 ms)** and track switches / pause badge redraws to **1 seek (~25–30 ms)**.
3. **Never Mutate the Sector Cache In-Place:** The LCD driver (`0x1197d5`) takes RGB565 big-endian (`__builtin_bswap16`), while `KIDOS.ART` stores little-endian. Byte-swapping a 2 KB sector buffer in place caused two consecutive Search results sharing the same cover to double-swap into rainbow pixels. Always swap into the line buffer.
4. **Hardware Backlight Registers (Disassembled from Stock BREC `0x10fb4a..0x10fc16`):** `drv_lcd` `op14`/`op15` are DMA stride/width, *not* backlight. Real screen sleep/wake is PWM duty (`0xc0190418`), pad mux (`0xc01c005c`), and GPIO off-pin (`0xc01c0220` bit 22).
5. **Direct Boot Resume Slot (`CONFIG.AP` `0x3d7a..0x4290`):** `CONFIG.AP` reads `{0x55aa, saved_id, mode}` from VM slot **`0x380000`** (`svc 15` op `0x12`/`0x13`). Writing `saved_id = 4` (`ebook.ap`) on startup and before clean PMU shutdown makes every power-on boot straight into Kid OS without touching `CONFIG.AP` or `MANAGER.AP`.
6. **Clean PMU Shutdown (`CONFIG.AP` `0x4380..0x43f2`):** Save state, stop `MENGINE` (`0x204`), release `nand.drv` (`svc 15` op `9`), turn off backlight & speaker (`0xc01c0200` bit 23), configure wake (`0xc0010024 = 0x15`, `0xc0010028 = 0x01f00e1f`), and clear `0xc0010020` bits 1 and 0.
7. **Battery ADC Thresholds (`CONFIG.AP` `0x18da1e60`):** 10-bit ADC at `0xc001003c & 0x3ff`; stock 6-level table is `(0, 706, 749, 768, 780, 821)`.
8. **Safe NAND Rewriting Without Bricking:** Primary firmware lives in 8 MiB logical blocks `0..6`, with an untouched stock mirror right beside it. `brec_trial.c` verifies every single page of the stock mirror before erasing/writing a primary block, then verifies every written page raw. Only blocks `6` (apps), `3` (menu theme), and `0` (LFI directory/checksums) are ever written.

---

## Repository Layout

```text
├── README.md                  # You are here
├── WALKTHROUGH.md             # Full step-by-step guide (+ agent prompt) to build & flash your own M6
├── assets/
│   ├── kidos-showcase.png     # 4-up pixel-exact Kid OS screenshot showcase
│   ├── screen-shows-grid.png  # Movies & Shows 2x2 grid (240x320 @ 2x)
│   ├── screen-albums-grid.png # Albums 2x2 grid (240x320 @ 2x)
│   ├── screen-now-playing.png # Now Playing screen (240x320 @ 2x)
│   ├── screen-search.png      # Netflix-style live Search screen (240x320 @ 2x)
│   └── kidos-icon-preview.png # Custom headphones + heart Kid OS system menu icon
├── simulator/
│   ├── inline.html            # Standalone interactive M6 browser mockup (open directly in browser!)
│   ├── player.html            # Design mockup source from Astra's design session
│   ├── build.py               # Rebuilds M6.html / inline.html from your own MP3 library
│   ├── test_power.mjs         # Power/sleep/lock UX test script
│   └── README.md              # Full UX specification & simulator docs
├── firmware/
│   ├── guest_kidos.h          # Shared state & 7-bank dispatch table
│   ├── guest_kidos.c          # Bank 0: main event loop, grid nav, volume, Back guard
│   ├── guest_play.c/.h        # Bank 13: MENGINE IPC (start/adopt/play/pause/vol/stop)
│   ├── guest_kidos_draw.c     # Bank 14: fast sequential-read LCD renderer from KIDOS.ART
│   ├── guest_kidos_data.c     # Bank 15: RTA4 pack & MUSIC.LIB catalog reader
│   ├── guest_kidos_hud.c      # Bank 16: progress bar, shuffle badge, low-battery, power-off bar & PMU shutdown
│   ├── guest_kidos_search.c   # Bank 17: Netflix-style live Search keyboard & scanner
│   ├── guest_kidos_actions.c  # Bank 18: state save/restore, holds, 1x1 zoom, shuffle, sleep/wake
│   ├── guest_stage1.S         # 136-byte resident stub in EBOOK.AP
│   ├── guest_auto.S/.c/.py    # Post-USB scan transfer hook (AFTER_MAIN) in PLAYLIST.AP
│   ├── artwork.py             # RTA4 artwork pack builder (tabs, grids, captions, 32x32 thumbs, search index)
│   ├── catalog.py             # Read-only FAT32 BPB + LFN + MUSIC.LIB live catalog reader
│   ├── theme_menu.py          # Patches stock mainmenu.sty/common.sty/cm_blue.sty -> "Kid OS" + icon
│   ├── sync_m6.py             # One-command library + artwork sync
│   ├── guest_stage.py         # Offline Unicorn Cortex-M4F full-UI & bank verifier
│   ├── guest_install.sh       # Safe page-verified NAND flasher (blocks 6, 3, 0)
│   ├── brec_trial.c/.py/.S    # Service-mode BREC NAND reader/writer & host driver
│   ├── lfi.py / loader.py / bindings.py / identify.py
│   └── ...                    # Supporting reverse-engineering harnesses & headers
├── pipeline/
│   ├── load_device.py         # Fast, rsync-free, AppleDouble-free FAT32 MP3 mirror
│   ├── load-device.sh
│   └── artwork.py             # Album art extraction/caching helper
└── docs/
    ├── writer.md              # NAND block writer & rollback design notes
    ├── guest.md               # Bring-up log from stage 0 (green screen) to audible playback
    ├── bindings.md            # KEY.DRV ADC/GPIO keycodes & debounce timing
    ├── lfi.md                 # Actions LFI container format & checksums
    ├── usb_start.md           # CONFIG.AP / MANAGER.AP USB boot dispatch
    ├── recovery_review.md     # Mask ROM / MBREC / BREC recovery boundary analysis
    └── install_scope.md       # Stock FWUPDATE.AP analysis
```

> **Note on proprietary files:** This repository contains **zero** copyrighted stock firmware binaries, BREC dumps, or music files. You dump your own player's stock firmware locally into `backups/` (gitignored) using the included tools.

---

## Getting Started

Ready to build Kid OS for your own $36 M6 (or hand this repo to your own coding agents)?

👉 **Follow the complete step-by-step guide in [WALKTHROUGH.md](WALKTHROUGH.md)** — it includes exact commands, safety checkpoints, rollback instructions, and a ready-to-paste prompt for running this with your own AI agents.

## Disclaimer

Flashing NAND flash memory always carries a risk of bricking your device, especially if power or USB is interrupted mid-write. Keep your player charged, keep your host computer awake during writes, verify your stock backup first, and **never** overwrite the mirror or boot blocks. This project is provided as-is under the MIT License.
