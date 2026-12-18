"""Offline deterministic logical firmware (LFI) parser and reconstructor. In-memory only."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import pack_into, unpack_from
from typing import Mapping, Sequence

SECTOR_SIZE = 512
HEADER_SIZE = 512
DIRECTORY_OFFSET = 512
DIRECTORY_SIZE = 7680
DATA_OFFSET = 8192
DATA_SECTOR = DATA_OFFSET // SECTOR_SIZE
ENTRY_SIZE = 32
MAX_ENTRIES = DIRECTORY_SIZE // ENTRY_SIZE

MAGIC = b'\x55\xaa\xf0\x0f'
DIR_CHECKSUM_OFFSET = 16
HEADER_CHECKSUM_OFFSET = 510

STOCK_SHA256 = '6e25b56fb83da1f23954b9126ed689010485488994e7dd001d179f0d14241756'
BASE = Path(__file__).resolve().parents[1] / 'backups/m6/private/2026-12-17/firmware'


class LfiError(ValueError):
    """Raised when an LFI image or reconstruction input is corrupt or inconsistent."""


@dataclass(frozen=True)
class LfiEntry:
    """Single 32-byte LFI directory entry."""
    raw_name: bytes
    name: str
    flags: bytes
    sector: int
    size: int
    reserved: int
    checksum: int


@dataclass(frozen=True)
class LfiImage:
    """Parsed and validated in-memory representation of a logical firmware image."""
    header: bytes
    entries: tuple[LfiEntry, ...]
    files: dict[str, bytes]


def _as_bytes(data: bytes | bytearray | memoryview, label: str) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, (bytearray, memoryview)):
        return bytes(data)
    raise LfiError(f'{label} must be bytes-like')


def checksum16(data: bytes | bytearray | memoryview) -> int:
    """16-bit little-endian word sum modulo 2^16."""
    buf = _as_bytes(data, 'checksum16 input')
    if len(buf) % 2 != 0:
        raise LfiError(f'Unaligned 16-bit checksum region ({len(buf)} bytes)')
    return sum(unpack_from(f'<{len(buf) // 2}H', buf)) & 0xffff


def checksum32(data: bytes | bytearray | memoryview) -> int:
    """32-bit little-endian word sum modulo 2^32."""
    buf = _as_bytes(data, 'checksum32 input')
    if len(buf) % 4 != 0:
        raise LfiError(f'Unaligned 32-bit checksum region ({len(buf)} bytes)')
    return sum(unpack_from(f'<{len(buf) // 4}I', buf)) & 0xffffffff


def _decode_name(raw_name: bytes) -> str:
    if len(raw_name) != 11:
        raise LfiError(f'Directory name must be 11 bytes, got {len(raw_name)}')
    if any(b < 0x20 or b > 0x7e for b in raw_name):
        raise LfiError(f'Non-printable ASCII in directory name {raw_name!r}')
    stem = raw_name[:8].rstrip(b' ')
    ext = raw_name[8:11].rstrip(b' ')
    if not stem or b' ' in stem or b' ' in ext:
        raise LfiError(f'Malformed 8.3 directory name {raw_name!r}')
    canonical = stem + (b'.' + ext if ext else b'')
    return canonical.decode('ascii').lower()


def parse(image: bytes) -> LfiImage:
    """Parse and strictly validate a logical firmware image in memory."""
    buf = _as_bytes(image, 'image')
    if len(buf) < DATA_OFFSET:
        raise LfiError(f'Image too short ({len(buf)} bytes, need at least {DATA_OFFSET})')
    if len(buf) % SECTOR_SIZE != 0:
        raise LfiError(f'Image length {len(buf)} is not a multiple of {SECTOR_SIZE}')

    header = buf[:HEADER_SIZE]
    if header[:4] != MAGIC:
        raise LfiError(f'Invalid LFI magic {header[:4]!r}')

    expected_header_sum, = unpack_from('<H', header, HEADER_CHECKSUM_OFFSET)
    actual_header_sum = checksum16(header[:HEADER_CHECKSUM_OFFSET])
    if actual_header_sum != expected_header_sum:
        raise LfiError(
            f'Header checksum mismatch: expected {expected_header_sum:#06x}, '
            f'got {actual_header_sum:#06x}'
        )

    directory = buf[DIRECTORY_OFFSET:DATA_OFFSET]
    expected_dir_sum, = unpack_from('<I', header, DIR_CHECKSUM_OFFSET)
    actual_dir_sum = checksum32(directory)
    if actual_dir_sum != expected_dir_sum:
        raise LfiError(
            f'Directory checksum mismatch: expected {expected_dir_sum:#010x}, '
            f'got {actual_dir_sum:#010x}'
        )

    entries: list[LfiEntry] = []
    files: dict[str, bytes] = {}
    cursor = DATA_OFFSET

    for slot in range(MAX_ENTRIES):
        pos = DIRECTORY_OFFSET + slot * ENTRY_SIZE
        rec = buf[pos:pos + ENTRY_SIZE]
        if rec[0] == 0:
            if any(buf[pos:DATA_OFFSET]):
                raise LfiError(f'Non-zero trailing bytes after directory terminator at slot {slot}')
            break

        raw_name = rec[:11]
        name = _decode_name(raw_name)
        if name in files:
            raise LfiError(f'Duplicate directory entry {name!r} at slot {slot}')

        flags = rec[11:16]
        sector, size, reserved, expected_file_sum = unpack_from('<IIII', rec, 16)
        if size == 0:
            raise LfiError(f'Zero-size directory entry {name!r} at slot {slot}')
        if size % SECTOR_SIZE != 0:
            raise LfiError(
                f'Unaligned file size {size} for {name!r} at slot {slot} '
                f'(must be a multiple of {SECTOR_SIZE})'
            )

        offset = sector * SECTOR_SIZE
        if offset < DATA_OFFSET:
            raise LfiError(
                f'Entry {name!r} at slot {slot} starts inside header/directory '
                f'(sector {sector} < {DATA_SECTOR})'
            )
        if offset + size > len(buf):
            raise LfiError(
                f'Entry {name!r} at slot {slot} extends past end of image '
                f'({offset + size} > {len(buf)})'
            )
        if offset < cursor:
            raise LfiError(
                f'Overlapping directory entry {name!r} at slot {slot}: '
                f'sector {sector} < expected {cursor // SECTOR_SIZE}'
            )
        if offset > cursor:
            raise LfiError(
                f'Gap before directory entry {name!r} at slot {slot}: '
                f'sector {sector} > expected {cursor // SECTOR_SIZE}'
            )

        payload = buf[offset:offset + size]
        actual_file_sum = checksum32(payload)
        if actual_file_sum != expected_file_sum:
            raise LfiError(
                f'File checksum mismatch for {name!r} at slot {slot}: '
                f'expected {expected_file_sum:#010x}, got {actual_file_sum:#010x}'
            )

        entries.append(LfiEntry(
            raw_name=raw_name,
            name=name,
            flags=flags,
            sector=sector,
            size=size,
            reserved=reserved,
            checksum=expected_file_sum,
        ))
        files[name] = payload
        cursor = offset + size

    if not entries:
        raise LfiError('Empty LFI directory')
    if cursor != len(buf):
        raise LfiError(f'Unaccounted trailing bytes: {len(buf) - cursor} bytes after final file')

    return LfiImage(header=header, entries=tuple(entries), files=files)


def build(
    header: bytes,
    entries: Sequence[LfiEntry],
    files: Mapping[str, bytes],
) -> bytes:
    """Deterministically reconstruct an LFI image in memory from header, directory and files."""
    hdr = _as_bytes(header, 'header')
    if len(hdr) != HEADER_SIZE:
        raise LfiError(f'Header must be {HEADER_SIZE} bytes, got {len(hdr)}')
    if hdr[:4] != MAGIC:
        raise LfiError(f'Invalid LFI magic {hdr[:4]!r}')
    if not entries:
        raise LfiError('Cannot build an LFI image with an empty directory')
    if len(entries) > MAX_ENTRIES:
        raise LfiError(f'Too many directory entries ({len(entries)} > {MAX_ENTRIES})')

    seen: set[str] = set()
    for slot, entry in enumerate(entries):
        canonical = _decode_name(entry.raw_name)
        if canonical != entry.name:
            raise LfiError(
                f'Entry name mismatch at slot {slot}: {entry.name!r} != {canonical!r}'
            )
        if canonical in seen:
            raise LfiError(f'Duplicate directory entry {canonical!r} at slot {slot}')
        seen.add(canonical)
        if len(entry.flags) != 5:
            raise LfiError(f'Entry flags must be 5 bytes for {canonical!r}')
        if not (0 <= entry.reserved <= 0xffffffff):
            raise LfiError(f'Entry reserved field out of range for {canonical!r}')

    missing = seen - set(files.keys())
    if missing:
        raise LfiError(f'Missing file payload(s): {", ".join(sorted(missing))}')
    extra = set(files.keys()) - seen
    if extra:
        raise LfiError(f'Unexpected unreferenced file(s): {", ".join(sorted(extra))}')

    directory = bytearray(DIRECTORY_SIZE)
    payloads = bytearray()
    sector = DATA_SECTOR

    for slot, entry in enumerate(entries):
        payload = _as_bytes(files[entry.name], f'file {entry.name!r}')
        if len(payload) == 0:
            raise LfiError(f'Zero-size payload for {entry.name!r}')
        if len(payload) % SECTOR_SIZE != 0:
            raise LfiError(
                f'Unaligned payload size {len(payload)} for {entry.name!r} '
                f'(must be a multiple of {SECTOR_SIZE})'
            )
        file_sum = checksum32(payload)
        pack_into(
            '<11s5sIIII',
            directory,
            slot * ENTRY_SIZE,
            entry.raw_name,
            entry.flags,
            sector,
            len(payload),
            entry.reserved,
            file_sum,
        )
        payloads.extend(payload)
        sector += len(payload) // SECTOR_SIZE

    new_header = bytearray(hdr)
    dir_sum = checksum32(directory)
    pack_into('<I', new_header, DIR_CHECKSUM_OFFSET, dir_sum)
    header_sum = checksum16(new_header[:HEADER_CHECKSUM_OFFSET])
    pack_into('<H', new_header, HEADER_CHECKSUM_OFFSET, header_sum)

    return bytes(new_header) + bytes(directory) + bytes(payloads)


def rebuild(image: bytes) -> bytes:
    """Validate an LFI image and deterministically reconstruct it byte-for-byte in memory."""
    parsed = parse(image)
    rebuilt = build(parsed.header, parsed.entries, parsed.files)
    if rebuilt != image:
        raise LfiError('Reconstructed image is not byte-identical to input')
    return rebuilt


def stock_image() -> bytes:
    """Load the SHA-256-pinned stock logical firmware image read-only into memory."""
    image = (BASE / 'stock.lfi').read_bytes()
    digest = sha256(image).hexdigest()
    if digest != STOCK_SHA256:
        raise LfiError(f'Unrecognized stock.lfi digest {digest}')
    return image


def _reseal(buf: bytearray) -> bytes:
    """Recompute directory and header checksums on a test buffer to isolate structural faults."""
    pack_into('<I', buf, DIR_CHECKSUM_OFFSET, checksum32(buf[DIRECTORY_OFFSET:DATA_OFFSET]))
    pack_into('<H', buf, HEADER_CHECKSUM_OFFSET, checksum16(buf[:HEADER_CHECKSUM_OFFSET]))
    return bytes(buf)


def _expect_error(fn, expected_substring: str, label: str) -> None:
    try:
        fn()
    except LfiError as exc:
        if expected_substring not in str(exc):
            raise AssertionError(
                f'{label}: expected {expected_substring!r} in error {str(exc)!r}'
            ) from exc
        return
    raise AssertionError(f'{label}: expected LfiError containing {expected_substring!r}')


def verify() -> None:
    """Run offline in-memory roundtrip, reconstruction and rejection checks."""
    image = stock_image()
    parsed = parse(image)
    assert len(parsed.entries) == 133, f'Expected 133 entries, got {len(parsed.entries)}'
    assert len(image) == 52_658_176, f'Unexpected stock length {len(image)}'

    # 1. Exact byte-identical roundtrip on pinned stock.lfi.
    rebuilt = rebuild(image)
    assert rebuilt == image, 'Stock roundtrip was not byte-identical'
    assert sha256(rebuilt).hexdigest() == STOCK_SHA256

    # 2. Deterministic in-memory reconstruction with a modified file (same size).
    target_name = parsed.entries[0].name
    alt_files = dict(parsed.files)
    mutated = bytearray(alt_files[target_name])
    mutated[0] ^= 0x01
    alt_files[target_name] = bytes(mutated)
    modified = build(parsed.header, parsed.entries, alt_files)
    assert len(modified) == len(image)
    assert modified != image
    assert rebuild(modified) == modified
    parsed_mod = parse(modified)
    assert parsed_mod.entries[0].checksum != parsed.entries[0].checksum
    assert parsed_mod.header[DIR_CHECKSUM_OFFSET:DIR_CHECKSUM_OFFSET + 4] != (
        parsed.header[DIR_CHECKSUM_OFFSET:DIR_CHECKSUM_OFFSET + 4]
    )
    assert parsed_mod.header[HEADER_CHECKSUM_OFFSET:] != parsed.header[HEADER_CHECKSUM_OFFSET:]

    # 3. Deterministic in-memory reconstruction with a resized sector-aligned file.
    grown_files = dict(parsed.files)
    grown_files[target_name] = parsed.files[target_name] + bytes(SECTOR_SIZE)
    grown = build(parsed.header, parsed.entries, grown_files)
    assert len(grown) == len(image) + SECTOR_SIZE
    assert rebuild(grown) == grown
    parsed_grown = parse(grown)
    assert parsed_grown.entries[1].sector == parsed.entries[1].sector + 1

    # 4. Negative / rejection tests (all in memory).
    _expect_error(lambda: rebuild(image[:4096]), 'Image too short', 'short image')
    _expect_error(lambda: rebuild(image[:-1]), 'not a multiple of 512', 'unaligned image')

    bad_magic = bytearray(image)
    bad_magic[0] ^= 0xff
    _expect_error(lambda: rebuild(bytes(bad_magic)), 'Invalid LFI magic', 'bad magic')

    bad_hdr = bytearray(image)
    bad_hdr[100] ^= 0x01
    _expect_error(lambda: rebuild(bytes(bad_hdr)), 'Header checksum mismatch', 'corrupt header')

    bad_dir_sum = bytearray(image)
    bad_dir_sum[DIR_CHECKSUM_OFFSET] ^= 0x01
    pack_into('<H', bad_dir_sum, HEADER_CHECKSUM_OFFSET, checksum16(bad_dir_sum[:HEADER_CHECKSUM_OFFSET]))
    _expect_error(lambda: rebuild(bytes(bad_dir_sum)), 'Directory checksum mismatch', 'bad dir sum')

    bad_file_sum = bytearray(image)
    bad_file_sum[DIRECTORY_OFFSET + 28] ^= 0x01
    _expect_error(lambda: rebuild(_reseal(bad_file_sum)), 'File checksum mismatch', 'bad file sum')

    bad_payload = bytearray(image)
    bad_payload[DATA_OFFSET] ^= 0x80
    _expect_error(lambda: rebuild(bytes(bad_payload)), 'File checksum mismatch', 'corrupt payload')

    truncated_tail = image[:-SECTOR_SIZE]
    _expect_error(lambda: rebuild(truncated_tail), 'extends past end of image', 'truncated tail')

    extra_tail = image + bytes(SECTOR_SIZE)
    _expect_error(lambda: rebuild(extra_tail), 'Unaccounted trailing bytes', 'extra tail')

    overlap = bytearray(image)
    pack_into('<I', overlap, DIRECTORY_OFFSET + ENTRY_SIZE + 16, parsed.entries[0].sector)
    _expect_error(lambda: rebuild(_reseal(overlap)), 'Overlapping directory entry', 'overlap')

    gap = bytearray(image)
    pack_into('<I', gap, DIRECTORY_OFFSET + ENTRY_SIZE + 16, parsed.entries[1].sector + 1)
    _expect_error(lambda: rebuild(_reseal(gap)), 'Gap before directory entry', 'gap')

    before_data = bytearray(image)
    pack_into('<I', before_data, DIRECTORY_OFFSET + 16, DATA_SECTOR - 1)
    _expect_error(lambda: rebuild(_reseal(before_data)), 'starts inside header/directory', 'sector<16')

    zero_size = bytearray(image)
    pack_into('<I', zero_size, DIRECTORY_OFFSET + 20, 0)
    _expect_error(lambda: rebuild(_reseal(zero_size)), 'Zero-size directory entry', 'zero size')

    unaligned_size = bytearray(image)
    pack_into('<I', unaligned_size, DIRECTORY_OFFSET + 20, parsed.entries[0].size - 4)
    _expect_error(lambda: rebuild(_reseal(unaligned_size)), 'Unaligned file size', 'unaligned size')

    dup_name = bytearray(image)
    dup_name[DIRECTORY_OFFSET + ENTRY_SIZE:DIRECTORY_OFFSET + ENTRY_SIZE + 11] = parsed.entries[0].raw_name
    _expect_error(lambda: rebuild(_reseal(dup_name)), 'Duplicate directory entry', 'duplicate name')

    trailing_dir = bytearray(image)
    trailing_dir[DIRECTORY_OFFSET + 134 * ENTRY_SIZE] = 0x41
    _expect_error(lambda: rebuild(_reseal(trailing_dir)), 'Non-zero trailing bytes', 'dir garbage')

    empty_dir = bytearray(image[:DATA_OFFSET])
    empty_dir[DIRECTORY_OFFSET:DATA_OFFSET] = bytes(DIRECTORY_SIZE)
    _expect_error(lambda: rebuild(_reseal(empty_dir)), 'Empty LFI directory', 'empty dir')

    missing_files = dict(parsed.files)
    del missing_files[target_name]
    _expect_error(
        lambda: build(parsed.header, parsed.entries, missing_files),
        'Missing file payload',
        'missing file',
    )

    extra_files = dict(parsed.files)
    extra_files['extra.bin'] = bytes(SECTOR_SIZE)
    _expect_error(
        lambda: build(parsed.header, parsed.entries, extra_files),
        'Unexpected unreferenced file',
        'extra file',
    )

    bad_payload_len = dict(parsed.files)
    bad_payload_len[target_name] = parsed.files[target_name][:-1]
    _expect_error(
        lambda: build(parsed.header, parsed.entries, bad_payload_len),
        'Unaligned payload size',
        'unaligned build payload',
    )

    print(
        f'LFI offline verification passed: {len(parsed.entries)} files, '
        f'{len(rebuilt):,} bytes exact roundtrip (SHA-256 {STOCK_SHA256}), '
        f'2 in-memory rebuild checks and 20 rejection cases passed.'
    )


if __name__ == '__main__':
    verify()
