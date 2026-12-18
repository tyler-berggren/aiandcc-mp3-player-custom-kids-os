# M6 stock key events, offline only

Run `uv run firmware/bindings.py` with the private verified firmware capture and Thumb-capable Clang. The [trace](bindings.py) executes the stock KEY.DRV registration block, scan callback, debounce, repeat logic, message packing, and MUSIC.AP unpacking. Unicorn models registers, configuration setup and OS services. No device connection, firmware export or physical register access is involved.

## Queue contract

KEY.DRV file offset 0x2800 reaches SVC 15/33 with callback 0x112bab and argument 2. Each simulated tick calls that Thumb entry. The model supplies zero for auxiliary check 15/79, successful sends and an empty queue for the driver's occasional receive before releasing an extended hold. The period in milliseconds is unknown.

At file offset 0x838 the driver packs a 32-bit word and sends it to queue 4 via SVC 15/24. MUSIC.AP file offset 0x2c64 invokes SVC 15/25 with R0 = 4, R1 = destination and R2 = 0. Return zero indicates a received word. For type 0, bits 8–15 hold the key and bits 16–31 hold flags. The trace stops at 0x1104aa before the stock UI handler. Queue 4 is a shared service identifier. No dedicated task identity or ownership follows from it.

| Event | Flag | Observed in a clean continuous press |
| --- | --- | --- |
| Press | 0x2000 | Fourth scan |
| Hold | 0x1000 | Scan 36 |
| Repeat | 0x0800 | Scan 44 and every eight scans thereafter |
| Release | 0x0400 | Second idle scan |

The first ADC channel produces 4, 5, 130, 6 and 131. The second produces 128, 10, 3, 7 and 9. Earlier physical Back, ♪ and M readings correspond to 128, 10 and 3. Driving bit 1 of 0xc001002c in the model produces 129. Toggling bit 24 of 0xc01c0234 yields distinct 12 and 13 press codes. Physical side controls, switch polarity and scan timing still need confirmation.

## Adapter boundary

The [Thumb polling adapter](key_events.h) calls the captured Manager service stub at 0x113721 and uses 144 bytes in this isolated build. Its output is the short key ID on release or the ID OR 0x100 once at the hold threshold. Tests exercise Back and M without extra taps, short navigation, rollover, input priority, debounce, repeats, empty receives and malformed sequences. A power hold is only an input event. An independent five-second clock and release cancellation must precede any shutdown.

The harness replays each word separately to the stock and prototype readers. A real foreground app needs one queue consumer, timed polling, and forwarding of system events and unsupported keys from the retained raw word. Do not install a competing reader. Return 0 means no UI action and 0xffffffff means no successful receive. Neither should be passed as an exit or key to the grid. Both [virtual app trials](README.md#separate-foreground-app-emulator-only) fit the polling adapter alongside the grid and sender. The host schedules mirrored packets. Real scheduling and live input handoff remain unverified.
