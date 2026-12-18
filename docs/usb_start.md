# Startup USB dispatch in stock CONFIG.AP and MANAGER.AP

Offline read-only inspection of the hash-pinned December 17 `stock.lfi` capture (`6e25b56fb83da1f23954b9126ed689010485488994e7dd001d179f0d14241756`). The separate hardware observations below used stock firmware. No firmware changes were made.

## Summary

**Yes, conditionally.** On a normal boot (`CONFIG.AP` argument `0`), stock `CONFIG.AP` checks for a queued USB-host event (`0x90`) **before** calling the saved-app / `PLAYLIST.AP` resume dispatcher (`0x18041180`). If `0x90` arrives before `CONFIG.AP` finishes its non-blocking startup queue drain, `CONFIG.AP` runs the USB connect prompt (`0x18d81a00`, which defaults to transfer and auto-accepts after five 1-second ticks), sends `MSG_CREAT_APP` (`0x201`) for `udisk.ap` (ID 22, argument 1) directly to `MANAGER.AP`, and exits without invoking the saved foreground app.

**This does not establish guaranteed independent recovery from a failing foreground app.** Whether `UDISK.AP` wins the startup race depends on host USB timing relative to `CONFIG.AP`'s logo animation and drain loop, an unverified hardware/PHY probe window, and an intact kernel/`MANAGER.AP`/`CONFIG.AP`/`UDISK.AP` chain. Once a failing foreground app is actually running, `MANAGER.AP` cannot preempt it into `UDISK.AP`.

## Beyond prior ROM review

[recovery_review.md](recovery_review.md) examined the immutable mask ROM and MBREC/BREC boundary, showing that valid internal boot records always win over SD/MMC and enter the kernel on every reboot. That left open whether stock userland startup (`MANAGER.AP` -> `CONFIG.AP`) always resumes the saved foreground app first, or whether an already-connected USB host can divert startup into `UDISK.AP` before any saved foreground app runs.

## Evidence from captured stock binaries

### 1. Kernel USB host vs. adapter detection starts before `MANAGER.AP`

- `ker_init.bin` (`0x114650`) installs `0x0011ab71` as the USB detector pointer at `0x202064` (`ker_data.bin` initializes `0x201fe4` and `0x202069` to `0`).
- `ker_init.bin` (`0x11403a..0x11404e`) registers `0x0011b425` (USB detect) and `0x0011b3db` (card detect) via `0x17900001` (`SVC 0x0f[0x21]`) with argument `r1 = 2`, before loading `manager.ap` at `0x11415c..0x11416c`. The system tick setup in `ker_text.bin` (`0x11b374`) loads `0x0003a980` (240,000 cycles at 24 MHz = 10 ms per tick).
- `ker_text.bin` `0x11ab52` (`SVC 0x0f[0x4f]`) checks VBUS/adapter presence via PMU `0xc0010028` bit 30 (`0x40000000`) or `0xc0010040 > 0x200`, returning `1` when power is present.
- `ker_text.bin` `0x11ab70` implements a multi-poll state machine in `0x201fe4`:
  - When VBUS is present and `*(0x201fe4) == 0`: enables/probes USB PHY at `0xc0140000` (`0x11aa1c`), checks `*(0xc014010c)` (`0x11aae4`), sets `*(0x201fe4) = 1`, and returns `-1`.
  - While `1 <= *(0x201fe4) <= 0x1f4` (500 polls): if `*(0xc014010c) != 0` (USB host bus activity), sets `*(0x201fe4) = 0x1f6`, tears down the probe PHY (`0x11aaf4`), and returns **`0` (USB host)**. Otherwise increments `*(0x201fe4)` and returns **`1` (adapter/pending)**; on reaching `0x1f5`, tears down the probe PHY and stays at `1`.
  - When VBUS is absent: tears down probe PHY if active, resets `*(0x201fe4) = 0`, and returns `-1`.
- `ker_text.bin` `0x11b424` calls `*(0x202064)` (`0x11ab71`) and compares the result with signed byte `*(0x202069)`. On change it posts to **message queue 3** (`0x11cbcc`):
  - `0` -> **`0x90`** (USB host connected)
  - `1` -> **`0xa0`** (adapter / charger)
  - otherwise -> **`0x91`** (USB disconnected)

Because `0x11ab70` returns `1` on poll #2 whenever `*(0xc014010c)` is still zero, a connected USB host that has not yet driven bus activity posts `0xa0` first and `0x90` on a later poll once `*(0xc014010c)` becomes nonzero.

### 2. `MANAGER.AP` always launches `CONFIG.AP` first

- `MANAGER.AP` `0x1e037500` (file `0x3800`) initializes system state (`0x1e037544`, `0x1e077554`), registers itself as ID 18 (`0x12`), and launches `"config.ap"` in foreground slot 0 with argument `0` (`0x1e037522..0x1e03752c`), then enters its main loop (`0x113694..0x113716`).
- `MANAGER.AP`'s main loop reads **only queue 0** (`SVC 0x0f[0x19]`, `r0 = 0`), refreshes `WD_CTL` (`0xc003001c |= 1`) every iteration, and dispatches `0x201` (`MSG_CREAT_APP`) via `0x1e0d7500` (file `0x4c00`) -> `0x1e0d7608` (file `0x4d08`) using the 12-byte name table at `0x1e0b752a` (file `0x482a`), where ID 22 (`0x16`) is `"udisk.ap"` and ID 26 (`0x1a`) is `"mtp.ap"`.

### 3. `CONFIG.AP` prioritizes `0x90` over `0xa0` and skips saved-app resume

- On normal boot (`r4 == 0`), `CONFIG.AP` `0x18021000` (file `0x3800`) reads VM settings (`0x18021540`), registers itself as foreground app ID 21 (`0x15`, `0x1802151c`), installs `drv_I2C.drv`, `key.drv`, `drv_lcd.drv`, `drv_ui.drv`, and `aud_dev.drv`, configures PMU/RTC, runs `0x180c1000` and `0x180a1000`, and plays `logo.sty` (`0x180412e0(0)` -> `0x18d01a00`, stepping through frames with 50 ms per-frame delay `0x32` via `SVC 0x0f[0x31]` sleeps without draining messages).
- `CONFIG.AP` then drains pending messages in a **non-blocking** loop (`0x180211d2..0x18021242`) via `0x11019c` (`get_app_msg`), which polls **queue 3** (`0x110092`), broadcasts events to active non-manager apps (`0x18a41a3c`), and reads `CONFIG.AP`'s own queue:
  - `0x90` sets `r7 = 1` (`0x180211e4..0x180211ea`).
  - `0x83` (alarm) sets `r8 = 1` and sleeps 50 ticks (`0x180211ee..0x18021202`).
  - `0xa0` (adapter) sets `r9 = 1` and sleeps 50 ticks (`0x32`, nominally 500 ms) before looping (`0x18021206..0x18021218`), giving a host-connected USB bus an additional window to post `0x90`.
- After the queue empties (`0x18021244..0x18021270`), `CONFIG.AP` checks flags in strict order:
  1. **`r7 == 1` (`0x90`) first**: calls `0x180213c8` with `0x90`.
  2. `r8 == 1` (`0x83`) second.
  3. `r9 == 1` (`0xa0`) third: branches to `0x1802131e` -> if VBUS is still present (`SVC 0x0f[0x4f] != 0`), enters the offline charging loop (`0x18061000`).
- Inside `0x180213c8` (`file 0x3bc8`) for `0x90` (`0x180213f2..0x1802142e`):
  - Calls `0x18d81a00` (file `0xfc00`), which presents a two-option USB dialog (`0x18d81b7c`) with default active index `0`, option results `[0x8016, 0x8017]` (`0x18d81e9e`), and a 1,000 ms timer (`0x18d81b45`) that increments `*(0x2000f1)`. When `*(0x2000f1) == 5` (`0x18d81bf8..0x18d81c06`, 5-second timeout with no button press), it returns `0x18d81e9e[active]` = **`0x8016`**.
  - At `0x18d81a98..0x18d81aa0`, `0x18d81a00` checks current app ID `*(0x2000c0)->byte[1] == 0x15` (`CONFIG.AP`). For `CONFIG.AP`, it returns `0x8016` directly instead of sending `0x205`.
  - Back in `0x180213f8..0x1802142c`, on `0x8016`, `CONFIG.AP` reads VM setting byte `*(0x2001a4 + 0xd)` (`SETTING_AP_ID_ONLINE_DEVICE`, `0` in `CONFIG.TXT` = MSC, `1` = MTP), builds `0x201` with `app_id = 0x16` (`udisk.ap`) when `0` or `0x1a` (`mtp.ap`) when nonzero and `arg = 1`, sends it to `MANAGER.AP` (`0x12`) via `0x18a41bb8`, and returns **`0x8015`**.
- Back in `0x18021294..0x180212bc`:
  - `r5 == 0x8015` branches directly to `0x1802133a` (exit `CONFIG.AP`), **skipping `0x18041180`** (saved-app resume / `PLAYLIST.AP`).
  - Only when `r5` is neither `0x8015` nor `0x801c` (for example, if the user selects Charge & Play / presses Back returning `0x8017`, or if neither `0x90` nor `0xa0` was seen) does execution reach `0x180212b8: bl 0x18041180`.
- An offline Unicorn check of `0x180213c8` with `msg = 0x90` confirmed:
  - `*(0x2001a4 + 0xd) == 0`, dialog result `0x8016` -> sends `(recipient=18, (0x201, 22, 1))`, returns `0x8015`.
  - `*(0x2001a4 + 0xd) == 1`, dialog result `0x8016` -> sends `(recipient=18, (0x201, 26, 1))`, returns `0x8015`.
  - Dialog result `0x8017` -> sends nothing, returns `0x8017`.

### 4. Failure modes that still block `UDISK.AP`

- **Late `0x90` (charging-screen trap):** If `0xa0` is drained but `0x90` has not arrived by the end of the 50-tick sleep, `CONFIG.AP` enters `0x18061000` (offline charging). That loop checks keys (`0x22`/`0x23`), VBUS removal (`SVC 0x0f[0x4f]`), and alarm `0x83` (`0x18061188..0x1806119c`), **not `0x90`**. Exiting charging via the power button calls `0x18041180` (`0x180611e6`) — resuming the saved foreground app.
- **No `0x90` or `0xa0` before drain completes:** `CONFIG.AP` falls straight through to `0x18041180` and launches the saved foreground app.
- **Runtime USB plug-in after a foreground app hangs:** `MANAGER.AP` never polls queue 3; only the active foreground app's `get_app_msg` drains queue 3 and sends `0x205` to `MANAGER.AP`. Even if `0x205` reached `MANAGER.AP`, `0x1e0f753c..0x1e0f7568` (file `0x503c..0x5068`) sends `0x102` (`MSG_APP_QUIT`) to the running foreground app and **blocks in a loop** on `SVC 0x10[0xf]` until that app exits before launching `udisk.ap` (`0x1e0f75f4`).

## Executable check

Run `uv run firmware/boot_demo.py`. The [CONFIG test](loader.py) starts at 0x180211d2 with synthetic pending messages, zero initial flags and modeled prompt responses. It runs the captured queue loop, event prioritization, online mode selection and packet construction. The empty queue and declined transfer reach saved-app dispatch. Adapter alone reaches the charging branch. Host alone, adapter then host, and alarm then host request UDISK with argument 1 when transfer is accepted. Host then adapter with the MTP setting requests MTP instead. Both adapter and alarm trigger the observed 50-tick delay call. Adapter also runs the handler at 0x180214d6 after the delay. Queue delivery, peripheral services and prompt timing are modeled. For both virtual app routes the harness passes the full eight-byte CONFIG request through the same native router used for saved-app resume, then through the captured MANAGER handler. With launch permission absent, granted or invalid, the recipient and argument must remain UDISK/1 or MTP/1. For UDISK the stock loader must also reach the original entry on the trial image. The harness stops before transfer code executes.

A separate late-host case starts at saved-app dispatch with the experimental ID saved, no wake flags and a synthetic power reading of 0x201. The policy and router must choose stock Home. This protects against guest resume in the model only. It does not force the file-transfer screen or cover an unpowered reading.

## Stock hardware observations

On December 17, 2026 the owner shut down while a song was playing, then attached USB with no buttons held. The M6 displayed a USB choice after the logo and entered transfer unattended. The Mac observed normal storage with a matching [USB inventory](m6-usb.json) and mounted the 66,823,651,328-byte disk. This was one cold connection with healthy stock firmware. No instrumentation observed the actual event queue or measured the timer.

For the connected restart, the Mac unmounted the volume while USB stayed connected. The owner held Power until restart, released it, and observed the logo, USB prompt and unattended transfer. The Mac saw a new USB registry object on the same port, a byte-for-byte match to the saved USB inventory, and an automatically mounted M6 disk of the same capacity. Running `python3 firmware/catalog.py --compare /Volumes/M6/MUSIC.LIB` matched all 907 saved track records and both order tables across 31 directories. The 93 additional Bluey and Super Simple Songs files in the simulator are outside that snapshot.

Both observations demonstrate normal USB storage on a working stock system. Neither exercised an installed guest hang, a damaged boot record, ROM service entry from that state or physical firmware restoration.

## What remains unverified

- **Physical startup timing and USB host handshake:** Real boot duration from `ker_init.bin` timer registration through `logo.sty` completion, the exact wall-clock period of `0x17900001(..., r1=2)` (inferred 20 ms from the 10 ms tick), and whether a macOS host reliably sets `*(0xc014010c)` before `CONFIG.AP` exits its drain loop when the cable is already attached across power-on or hardware restart.
- **Power-on cause with USB attached:** Whether a connected reset or power-on from off with USB attached always enters `CONFIG.AP` with `r0 = 0`, and whether PMU/VBUS wake behavior interacts with `0x18021000` or BREC before `MANAGER.AP` starts (including the retained-RAM service-mode check at BREC `0x4f6` noted in [README.md](README.md)).
- **`0x18d81a00` on real hardware:** Actual visual prompt text in `COMMON.STY`, whether the 5-second auto-accept timer (`0x18d81b45`) fires reliably during `CONFIG.AP` startup without user input, and whether `UDISK.AP` launched with `arg = 1` exposes normal mass storage and accepts a stock service-mode restart.
- **Persistence of `*(0x2001a4 + 0xd)`:** Whether future boots consistently keep `SETTING_AP_ID_ONLINE_DEVICE = 0` (MSC/`udisk.ap`) rather than MTP (`mtp.ap`).
- **Behavior if a failing foreground app is already hung:** Whether an 8-second ONOFF hardware restart (`0xc001002c`) with USB already attached cleanly resets the SoC into `ker_init.bin` -> `MANAGER.AP` -> `CONFIG.AP` -> `UDISK.AP`, or whether a hung foreground app or damaged VM state can prevent reaching `0x18021244`.
