# M6 stock updater scope and compatibility evidence

Static, read-only disassembly of the pinned stock capture (`stock.lfi` and `brec0.bin`) establishes three conclusions beyond the filename discovery in [install_review.md](install_review.md):

1. **Boot records are overwritten, not preserved.** The stock updater always writes a new BREC from the update package before writing the LFI image, and neither `FWUPDATE.AP` nor `NAND.DRV` preserves the existing BREC code or its 32 MFP bytes at `BREC + 0x40`. MBREC is not written by this path.
2. **Hardware identification is NAND Flash ID lookup only.** System updates gate on a live 8-byte NAND Flash ID matched against `FLASH_ID.BIN` to pick a BREC type tag; no board, LCD, MFP, or firmware-version check appears in the system-upgrade code.
3. **LFI-only update is not supported.** Both `FWUPDATE.AP` control flow and `NAND.DRV` state coupling require a successful BREC write before LFI write and verification.

All findings below come from offline static disassembly of `FWUPDATE.AP`, `NAND.DRV`, `KER_TEXT.BIN`, `KER_DATA.BIN`, and header inspection of `brec0.bin` and `stock.lfi`. No updater code was executed, no package was generated, and no device was touched.

## 1. Boot record preservation vs. overwrite

### Code references in `FWUPDATE.AP` and `NAND.DRV`

- **Mandatory BREC write before LFI write:** In `FWUPDATE.AP` bank `g2[0]` (`0x1c011600`, file `0x4c00`), after locating both `FWIMAGE FW ` and `FLASH_IDBIN` in the decrypted `UPGRADE.HEX` directory, `0x1c0116f0` unconditionally calls `0x1c810800` (bank `g3[0]`, file `0x5400`). Any nonzero return aborts immediately (`0x1c0116f6..0x1c0116fa`) without reaching the LFI writer (`0x1c011870`) or verifier (`0x1c01178c`).
- **In-RAM BREC patching before NAND write:** `g3[0]` locates a matching BREC member in `UPGRADE.HEX`, decrypts its first `0x4000` bytes, and patches two fields in RAM before streaming it:
  - `0x1c8108ac..0x1c8108ba`: writes `(FWIMAGE_size + 0x1ff) >> 9` (new LFI sector count) to `BREC + 0x08`.
  - `0x1c8108bc..0x1c8108c8`: copies 64 bytes (`0x40`) of the matched `FLASH_ID.BIN` entry from `0x20012c` into `BREC + 0x80`.
- **BREC flash write (`SVC 0` subfunction `9`):** `g3[0]` (`0x1c8108e0`, `0x1c810924`) streams the BREC payload in `0x4000`-byte chunks through `0x110219` (`SVC 0`, `r3 = 9`), which dispatches to `NAND.DRV` `0x08000546` (file `0x1546`). On `sector == 0`, `NAND.DRV`:
  - Copies the 128-byte page map from `BREC + 0x100` to `0x204600` and copies runtime tables into `BREC + 0xc0` and `+0x180` (64 and 128 bytes). The DMA helper counts words. The driver then writes physical BREC block numbers from `0x204740` into `BREC + 0x1f0` (`0x08000650..0x08000672`).
  - Recomputes the BREC header checksum over `BREC + 0x04` (`0x1fc` bytes) via `0x0800086a`, stores it at `BREC + 0x02`, and adds `2 * checksum` to `BREC + 0x00` (`0x080006d2..0x080006ec`).
  - Erases and programs all BREC copies (starting at block-table index 2 or 3, matching `brec0.bin` `+0x1f0 = 03 04`, without writing MBREC) with spare tag `ff 88` (`0x0800071a..0x080007c6`).
- **MFP bytes are not preserved:** Neither `FWUPDATE.AP` nor `NAND.DRV` reads or preserves the 32 MFP pin-mux bytes at `BREC + 0x40`. Whatever is at `+0x40` in the package's BREC payload is written to NAND.
- **What *is* preserved (LFI header only):** Before streaming `FWIMAGE.FW` (`0x1c011870`), `FWUPDATE.AP` (`0x1c0118ac..0x1c0118d2`) calls `SVC 0x0f` subfunction `0x1b` (`KER_TEXT.BIN` `0x0011dea8` -> cached LFI reader `0x0011acf8`) to copy three ranges from the currently installed LFI header into the incoming `FWIMAGE.FW` header—`0x4f` (1 B), `0x50` (48 B, containing `4512482ADF0FEEEE` in `stock.lfi`), and `0x28` (16 B)—and recomputes the 16-bit header checksum at `0x1fe` (`0x1c0118d6..0x1c0118e2`).

## 2. Hardware identification

### Code references

- **Live storage query:** `g3[0]` (`0x1c81080c..0x1c810814`) calls `SVC 0` subfunction `6` with `r0 = 3`. In `NAND.DRV`, `0x0802061c` (`tbb` case 3 -> `0x0802064a`) returns `0x00203770`, the runtime NAND info buffer whose first 8 bytes hold the live NAND Flash ID.
- **Card vs. NAND branch:** If `SVC 0` subfunction `6` returns `0xc000`, `g3[0]` (`0x1c81081c`, `0x1c810970..0x1c81098c`) searches the `UPGRADE.HEX` directory for the 8-byte name `"CARDBREC"` (`0x1c8109d4`, file `0x55d4`).
- **NAND ID table match and BREC tag selection:** Otherwise, `0x1c8109e0` seeks to `FLASH_ID.BIN`, skips a `0x200`-byte header, and scans `(size - 0x200) / 0x80` 128-byte records (`0x1c8109f0..0x1c810a94`). Each record's first 8 bytes are compared against the live Flash ID, treating `0xff` in the table entry as a wildcard (`0x1c810a58..0x1c810a7c`). On match:
  - `0x1c810a9e..0x1c810aa8` tests `record[0x16] & 0x08`. If zero, it selects tag `0xf644` (`0x1c810bb6`).
  - If nonzero, `0x1c810aaa..0x1c810bae` dispatches on `id[0]` and `id[5]` to select a 16-bit BREC tag (`0xf645`–`0xf655`). For Intel (`id[0] == 0x89`), `0x1c810b6a..0x1c810b78` selects `0xf651`. This matches the captured `brec0.bin` header (`+0x80 = 89 84 64 3c a5 ff ff ff`, `+0x96 = 0x0c`, bit 3 set).
  - Unmatched IDs or unhandled `id[0]`/`id[5]` combinations return `0xffff`, causing `g3[0]` to fail with error `3` (`0x1c810842..0x1c81084e`).
- **BREC directory lookup:** `0x1c810964` (`0x1c81098e..0x1c8109b6`) searches the decrypted `0x4800`-byte `UPGRADE.HEX` directory for a 32-byte record whose 32-bit word at `+0x18` equals the selected tag and whose first 4 bytes equal `"BREC"` (code-referenced tail of `"CARDBREC"` at `0x1c8109d8`). Missing matches fail with error `3`.

### Distinguishing code references from non-gating strings

| Artifact | Location | Actual role |
| --- | --- | --- |
| `"CARDBREC"` / `"BREC"` | `FWUPDATE.AP` `0x55d4` / `0x55d8` | **Code-referenced** by `g3[0]` (`0x1c810982`, `0x1c8109aa`) for BREC member matching. |
| `"The brec write addr is not the border of a page: "` | `NAND.DRV` `0x1824` (`0x08000824`) | **Code-referenced** by `NAND.DRV` `0x08000588` inside `SVC 0` subfunc `9` (BREC write page-alignment guard). |
| `"card.drv"`, `"uhost.drv"` | `FWUPDATE.AP` `0x3e37`, `0x3e40` | Code-referenced in mount helper `0x18021508`, but **unreachable in system-upgrade mode** because `g0[1]` (`0x18021044`) forces `[0x200038] = 0x40` (`"nand.drv"`). |
| `"BTUPG.HEX"`, `"bt_f_upg"`, `"module_type"` | `FWUPDATE.AP` `0x393c`, `0x4648`, `0x48e4` | **Bluetooth-only path** (`[0x20002d] == 1` or `2` -> `0x18041000`), separate from `g2[0]`/`g3[0]`. |
| `"sn.txt"` | `FWUPDATE.AP` `0xf1e6` (`g1[43]`) | Shared UI/common bank; **not referenced** by `g0[1]`, `g2[0]`, or `g3[0]`. |

No code in `g0[1]`, `g2[0]`, or `g3[0]` checks PCB/board ID, LCD controller ID, `BREC + 0x40` MFP bytes, or LFI version/vendor metadata before writing.

## 3. LFI-only update support

**Not supported.** A scan of all 44 banks in `FWUPDATE.AP` confirms that only `g0[1]`, `g2[0]`, and `g3[0]` reference `SVC 0` (`0x110305`) or its LFI/BREC wrappers (`0x110095`, `0x110219`, `0x1103b1`):

- **Updater control flow:** `g0[1]` (`0x18021052..0x1802105e`) has only one system-upgrade entry (`0x1c011600`, `g2[0]`). `g2[0]` requires both `FWIMAGE FW ` and `FLASH_IDBIN` (`0x1c0116b8..0x1c0116ba`) and requires `g3[0]` (`0x1c810800`, BREC write) to return `0` before calling the LFI writer (`0x1c011870`, `SVC 0` subfunc `0xa`) and post-write verifier (`0x1c01178c`, `SVC 0` subfunc `0xb`). On success, `g2[0]` deletes `UPGRADE.HEX` (`0x1c01172e..0x1c011756`), and `g0[1]` (`0x180210a2..0x180210ae`) calls `0x110095` with `count = 0` (triggering `NAND.DRV` `0x0802048a..0x0802050c`, which writes `0xa5a5a5a5` and calls commit helper `0x08020400`) followed by a watchdog reset loop (`0x18021368`, `WD_CTL` `0xc003001c`).
- **Driver-level state coupling:** In `NAND.DRV`, `SVC 0` subfunc `9` (`0x080006ae..0x080006d0`) computes `new_lfi_blocks` (`0x204768`), `old_lfi_blocks` (`0x20476c`), and `new_lfi_sectors` (`0x204770`) from `BREC + 0x08`. Both the LFI writer (`SVC 0` subfunc `0xa`, `0x08020486`) and LFI reader (`SVC 0` subfunc `0xb`, `0x080205da`) read `0x204768` to compute the target LFI offset and resize the LFI block table against `0x20476c`.

## Limits

- **Static analysis only:** No `FWUPDATE.AP`, `FWDec.al`, or `NAND.DRV` code was executed. No authentic vendor `UPGRADE.HEX` or `FLASH_ID.BIN` capture exists in the repository, so package decryption and container header semantics inside `FWDec.al` remain unverified.
- **Untraced driver helpers:** Low-level `NAND.DRV` callees (such as block allocation `0x0800046a`, commit `0x08020400`, and raw erase/program routines) and dual-copy LFI switchover semantics were not traced end-to-end.
- **Reachability and recovery remain open:** This analysis does not establish whether `FWUPDATE.AP` is exposed in the stock UI, nor whether a fault between the BREC write (`g3[0]`) and LFI commit (`g0[1]`) leaves the device recoverable.
