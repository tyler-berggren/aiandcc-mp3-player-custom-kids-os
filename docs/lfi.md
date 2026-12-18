# M6 logical firmware (LFI) offline reconstruction

Run `python3 firmware/lfi.py` from the repository root with the private backup present. [The module](lfi.py) parses, validates, and deterministically reconstructs the pinned logical firmware image (`stock.lfi`, SHA-256 `6e25b56fb83da1f23954b9126ed689010485488994e7dd001d179f0d14241756`) strictly in memory. No device access, package export, installer, boot change, or backup modification is performed.

## Observed layout in `stock.lfi`

All offsets and checksum definitions match [the backup verifier](verify_backup.py) on the captured 52,658,176-byte (102,848-sector) image.

| Region | Offset | Size | Checksum |
| --- | --- | --- | --- |
| Header (sector 0) | `0x0000` | 512 bytes | 16-bit LE word sum of `0x000..0x1fd` mod 2^16 at `0x1fe` (`0x9c1b`) |
| Directory (sectors 1–15) | `0x0200` | 7,680 bytes (240 × 32 B) | 32-bit LE word sum of `0x200..0x1fff` mod 2^32 at header `0x010` (`0x23d01283`) |
| File payloads (sectors 16–102,847) | `0x2000` | 52,649,984 bytes (133 files) | Per-file 32-bit LE word sum mod 2^32 at each entry's `+28` |

Header fields observed in the pinned image:

- `0x000..0x003`: magic `55 aa f0 0f`
- `0x004..0x00f`: null-terminated version string `1.101.38`
- `0x010..0x013`: directory 32-bit checksum (covered by the header 16-bit checksum)
- `0x04f..0x05f` and `0x080..0x09f`: vendor/build metadata (`4512482ADF0FEEEE`, `20121228_SVN9494_Formal_AddUHost`), preserved verbatim during reconstruction
- `0x1fe..0x1ff`: header 16-bit checksum

Each 32-byte directory record contains:

- `+0..+10`: 11-byte uppercase space-padded 8.3 ASCII name (8-byte stem + 3-byte extension)
- `+11..+15`: 5 reserved/flag bytes (all zero in `stock.lfi`, preserved verbatim)
- `+16..+19`: 32-bit LE starting sector (first entry starts at sector 16)
- `+20..+23`: 32-bit LE byte length (nonzero multiple of 512 in all 133 stock entries)
- `+24..+27`: 32-bit LE reserved word (zero in `stock.lfi`, preserved verbatim)
- `+28..+31`: 32-bit LE per-file payload checksum

In `stock.lfi`, all 133 entries are contiguous from byte `8,192` to byte `52,658,176` with zero-filled trailing directory slots (`133..239`) and no gaps, overlaps, or unaccounted tail bytes.

## API

- `rebuild(image: bytes) -> bytes`: primary entry point for integration. Validates `image`, reconstructs it deterministically in memory from the parsed header, directory entries, and named files, verifies exact byte-identical roundtrip, and returns `bytes`.
- `parse(image: bytes) -> LfiImage`: validates and unpacks an image into its pinned 512-byte `header`, ordered `entries`, and canonical lowercase `files` mapping.
- `build(header: bytes, entries: Sequence[LfiEntry], files: Mapping[str, bytes]) -> bytes`: deterministically packs sector-aligned payloads starting at sector 16, recomputing per-file checksums, entry sectors and sizes, the directory checksum at header offset `0x010`, and the header checksum at offset `0x1fe`.
- `checksum16(data)` / `checksum32(data)`: little-endian word-sum helpers.
- `LfiError(ValueError)`: raised on any corrupt, missing, unaligned, or overlapping input.

## Offline checks

Running `python3 firmware/lfi.py` verifies in memory:

1. Exact byte-identical roundtrip of the SHA-256-pinned `stock.lfi` (133 files, 52,658,176 bytes).
2. Deterministic in-memory reconstruction with a mutated same-size file and a resized (+512 byte) file, confirming updated per-file, directory, and header checksums and shifted subsequent sectors.
3. Rejection (`LfiError`) across 20 fault cases: truncated image, unaligned length, bad magic, corrupt header checksum, corrupt directory checksum, corrupt per-file checksum, corrupt payload, truncated tail, extra trailing sector, overlapping entries, inter-entry gap, sector inside header/directory, zero-size entry, unaligned entry size, duplicate filename, non-zero trailing directory bytes, empty directory, missing file payload, extra unreferenced file, and unaligned build payload.

## Boundaries and limits

- **No boot-record coupling:** the LFI header does not store the total image length. On the M6, BREC offset 8 declares `0x191c0` firmware sectors (`52,658,176` bytes). Resizing an LFI image in memory does not update BREC or establish that another length is accepted on hardware.
- **Checksum scope only:** matching the observed 16-bit header, 32-bit directory, and 32-bit per-file word sums proves format consistency with the captured `stock.lfi`. It does not prove that a modified image would pass hardware boot checks, updater validation, or recovery.
- **In-memory only:** this module reads `stock.lfi` read-only for self-verification and writes no output files.
