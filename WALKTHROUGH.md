# Kid OS Walkthrough — Build & Flash Guide (for Humans and AI Agents)

This walkthrough takes you from a stock **$36 Aiandcc M6 (ATJ2157, 64 GB NAND)** to a fully flashed **Kid OS** player with your own MP3 library and custom album artwork.

> **Using an AI coding agent?** Jump to [Handing This to Your Own Agent](#handing-this-to-your-own-agent) at the bottom — you can paste that prompt directly and let your agent drive the offline builds while asking your confirmation before every NAND write.

---

## Prerequisites

- **Hardware:** Aiandcc M6 MP3 player (Actions Semiconductor ATJ2157, USB ID `10d6:1101` in transfer mode, `10d6:10d6` in ADFU service mode) + reliable USB data cable.
- **Host OS:** macOS (scripts use `diskutil` for clean unmount/eject; Linux users can adapt unmount/eject to `udisksctl`/`umount`).
- **Toolchain:**
  - `uv` (Python runner — automatically installs `unicorn`, `pyelftools`, `pillow`, `pyusb` per script)
  - `clang` with `armv7m-none-eabi` Thumb-2 target (Homebrew `llvm` or Xcode/ARM toolchain)
  - `libusb` (`brew install libusb`) and a C compiler for building the host ADFU/BREC tools
  - [`actions_dump`](https://github.com/google/actions-tools) (or your pinned `actions_dump.c`) for `adfu_reboot` and raw ADFU RAM upload/reset

---

## Standing Safety Rules (Read First!)

1. **Always keep a read-only stock backup** of your player's `stock.lfi`, `brec0.bin`, `mbrec0.bin`, and `brec-job-write/` artifacts before ever writing NAND. Never modify that backup directory.
2. **Only write primary blocks `6`, `3`, and `0`.** Never touch the stock mirror blocks, MBREC, or BREC. `brec_trial` enforces this automatically by reading and verifying every single page of the stock mirror before erasing a primary block.
3. **Keep the player charged and your Mac awake** during every flash and USB copy. macOS `loginwindow` blocks `diskutil eject` if the screen locks. Never force-unmount `/Volumes/M6`.
4. **Verify offline in Unicorn first.** Never flash a build that hasn't passed both `guest_stage.py 8` and `guest_auto.py`.

---

## Step 1 — Identify Your M6 & Record Its Volume UUID

Plug the M6 into your Mac in normal USB transfer mode (it mounts as `/Volumes/M6`).

```bash
uv run firmware/identify.py
diskutil info /Volumes/M6 | grep -E "Volume UUID|Disk Size"
```

Verify you see:
- `"usb_id": "10d6:1101"`
- Your M6's **Volume UUID** (replace `YOUR_M6_VOLUME_UUID` in `firmware/guest_install.sh` and `firmware/sync_m6.py` with your own player's UUID so scripts refuse to touch any other drive!).

---

## Step 2 — Dump Stock Firmware & Build Host Tools

1. Build the host ADFU + BREC tools (`actions_dump` and `brec_trial`) using `firmware/ram_probe.sh` and `firmware/brec_trial.c`:
   ```bash
   cc -O2 firmware/brec_trial.c -lusb-1.0 -o tools/brec_trial
   ```
2. Follow `docs/writer.md` to capture your player's read-only stock firmware dump (`stock.lfi`, `brec-job-write/`, `stock0.bin`, `stock6.bin`) into `backups/m6/private/<date>/firmware/`.
3. **Do not skip the read-only verification:** confirm `stock.lfi` parses cleanly with `firmware/lfi.py` and note its SHA-256 (update `STOCK` in `firmware/probe_ui.py` if your M6 ships with a different firmware revision).

---

## Step 3 — Prepare Your MP3 Library & Build `KIDOS.ART`

Organize your MP3s in a `library/` folder as `Artist/Album/NN Title.mp3` (with embedded ID3 tags and cover art, or custom covers in `library/.artwork/`).

1. **Mirror your MP3s onto the M6** (no macOS `rsync`, no `._*` AppleDouble clutter):
   ```bash
   ./pipeline/load-device.sh /Volumes/M6
   ```
2. **Let the M6 index `MUSIC.LIB`:** eject cleanly, unplug, let the M6 finish its stock "Updating playlist..." scan, then plug back into USB transfer mode.
3. **Build the `KIDOS.ART` artwork pack** from the live M6 catalog:
   ```bash
   uv run firmware/artwork.py --live /Volumes/M6
   ```
   This unmounts `/Volumes/M6` briefly to read the FAT32 BPB and LFN directory entries read-only, remounts, saves a dated catalog snapshot, and builds a verified `RTA4` pack (`KIDOS.ART`) containing:
   - 5-tab top icon bar (Artists, Albums, Playlists, Movies & Shows, Search)
   - 113×113 2×2 grid cover pairs
   - 232×232 large Now Playing / 1×1 covers
   - 32×32 inline Search cover thumbnails
   - 240×38 anti-aliased captions & track title/artist strips
   - 64-byte folded ASCII search index for instant on-device live Search

---

## Step 4 — Build & Verify Kid OS Offline in Unicorn

Before touching NAND, compile all 7 Thumb-2 banks, patch the `"Kid OS"` system menu theme, and run the full Unicorn Cortex-M4F emulator test suite (covers 5-tab browsing, 1×1 zoom, live Search, playback/volume/pause, shuffle, 30s backlight sleep/wake, 15s Back-hold exit, and state save/restore):

```bash
# 1. Verify all 7 Kid OS banks in Unicorn emulation
uv run firmware/guest_stage.py 8 /tmp/kidos-s8

# 2. Build the combined 3-block image (EBOOK.AP + PLAYLIST.AP AFTER_MAIN sync hook + "Kid OS" menu theme)
uv run firmware/guest_auto.py /tmp/kidos-image - AFTER_MAIN EBOOK_STAGE=8 THEME_MENU
```

You should see:
- `Stage 8: ... Stock loader reaches the stub.`
- `Post-scan sync image + Stage 8 EBOOK.AP: ... Battery and no-request cases enter stock untouched.`
- Three verified block files in `/tmp/kidos-image/`: `block6.bin`, `block3.bin`, and `block0.bin`.

---

## Step 5 — Flash Kid OS to Your M6

With the M6 plugged in and mounted at `/Volumes/M6`, and your Mac screen awake:

```bash
bash firmware/guest_install.sh ./tools /path/to/sudo-password-file /tmp/kidos-image kidos-v1
```

What `guest_install.sh` does:
1. Checks USB ID (`10d6:1101`), volume UUID, and live `MUSIC.LIB` signature.
2. Unmounts `/Volumes/M6` and reboots into ADFU service mode (`10d6:10d6`).
3. Verifies every page of the stock mirror for blocks `6`, `3`, and `0`.
4. Rewrites primary blocks `6`, `3`, and `0` and verifies every written page raw (`0 bad pages`).
5. Resets the M6 back into stock USB transfer mode (~28s) and confirms `MUSIC.LIB` is byte-for-byte unchanged.

Now copy your built `KIDOS.ART` to `/Volumes/M6/KIDOS.ART` (takes ~5–6 min for a 50 MB / 1,000-track library over USB), verify its SHA-256, and eject cleanly:

```bash
cp firmware/private/<sha256>/KIDOS.ART /Volumes/M6/KIDOS.ART
diskutil eject /Volumes/M6
```

Unplug, open the **"Kid OS"** headphones-and-heart tile in the system menu, and enjoy! From then on, powering off and back on boots straight into Kid OS automatically.

---

## Step 6 — Future Music Updates (One Command!)

Once Kid OS is installed (including the `AFTER_MAIN` hook in `PLAYLIST.AP`), adding new songs to `library/` is a single command:

```bash
uv run firmware/sync_m6.py
```

`sync_m6.py` automatically:
1. Mirrors new/removed MP3s with `pipeline/load_device.py`
2. Drops the `KIDSYNC.BIN` marker and ejects so the M6 runs its stock `MUSIC.LIB` scan
3. Waits for `PLAYLIST.AP` to automatically return the M6 to USB transfer mode
4. Reads the updated live catalog, rebuilds `KIDOS.ART`, copies & SHA-256 verifies it, removes the marker, and ejects cleanly

---

## Rolling Back to 100% Stock

Because `brec_trial` never touches the stock mirror, boot blocks, or USB transfer mode, rolling back to factory stock is just flashing your saved `stock6.bin`, `stock3.bin`, and `stock0.bin` back through `guest_install.sh`:

```bash
mkdir -p /tmp/rollback-stock
cp backups/m6/private/<date>/firmware/brec-job-write/stock6.bin /tmp/rollback-stock/block6.bin
cp backups/m6/private/<date>/firmware/brec-job-write/stock0.bin /tmp/rollback-stock/block0.bin
# Plus stock3.bin extracted from stock.lfi[3*8MB : 4*8MB]
bash firmware/guest_install.sh ./tools /path/to/sudo-password-file /tmp/rollback-stock rollback-stock
```

---

## Controls Cheat Sheet (Kid OS)

| Control | Action |
|---|---|
| **Up / Down / Left / Right** | Browse covers, scroll Search results, prev/next track in Now Playing |
| **Center (Play)** | Open collection / play track / play-pause in Now Playing |
| **M (tap)** | Cycle tabs: Artists → Albums → Playlists → Movies & Shows → Search |
| **M (hold 0.5s)** | Toggle 1×1 Big Cover mode |
| **Note (tap)** | Jump back to Now Playing (while audio is playing) |
| **Note (hold 0.5s)** | Toggle Shuffle Collection |
| **Center (hold 0.5s)** | Toggle Shuffle All |
| **Vol + / Vol −** | Adjust volume (top bar, persisted across tracks & reboots) |
| **Power (tap)** | Wake screen from 30s sleep |
| **Power (hold ~2.3s)** | Red top progress bar → clean shutdown (boots back into Kid OS) |
| **Lock switch** | Locks out all buttons without interrupting playback |
| **Back (tap)** | Now Playing → Grid; Search results → Keyboard; Keyboard → Grid; Grid → no-op |
| **Back (hold 15s)** | Escape to stock M6 system menu from anywhere |

---

## Handing This to Your Own Agent

Want to let your own AI coding agent customize or flash Kid OS on your M6? Paste this prompt:

> Read `README.md`, `WALKTHROUGH.md`, and `docs/writer.md` in this repo. I have an Aiandcc M6 (ATJ2157) MP3 player and want to install Kid OS with my own MP3 library.
>
> Follow the safety rules strictly:
> 1. Never modify my stock backup directory once captured.
> 2. Verify every firmware change offline with `uv run firmware/guest_stage.py 8` and `uv run firmware/guest_auto.py` before touching NAND.
> 3. Ask for my explicit `go` immediately before every step that writes or erases NAND.
> 4. Keep my Mac awake and never force-unmount `/Volumes/M6`.
>
> Start by checking `uv run firmware/identify.py` and walking me through Step 1.
