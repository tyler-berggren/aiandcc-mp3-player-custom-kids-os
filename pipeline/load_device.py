#!/usr/bin/env python3
"""Mirror the library onto an MP3 player. rsync-free on purpose.

/usr/bin/rsync is openrsync on this Mac, and it is hostile to this job on
FAT32 (all measured on the M6, 2026-11-24 — details in LEARNINGS.md):

- `-t` makes macOS write an AppleDouble `._*` sidecar per file, ~800 per
  pass. 194 MB of real audio took ~16 minutes; ~15 of them were metadata
  ops at USB latency, not transfers.
- FAT32 readdir reports NFD-normalized names while the library uses NFC,
  so every non-ASCII filename (accents, Korean) fails rsync's byte-exact
  reconciliation forever: --delete removes it, the next pass re-copies it.

This walker copies by relative path, treats a file as current when its
size matches (library MP3s are write-once, so size is a sufficient
identity), writes no metadata, and retires device-only files — the
removal half of the mirror — after NFC-normalized name matching.
"""

from __future__ import annotations

import argparse
import filecmp
from pathlib import Path
from tempfile import TemporaryDirectory
from artwork import Artwork, device_copy
import os
import shutil
import sys
import unicodedata

# Player/database/system files: never copied, never deleted.
PROTECTED_NAMES = {
    ".DS_Store",
    ".library-index.json",
    ".artwork",
    ".fseventsd",
    ".Spotlight-V100",
    ".Trashes",
    "System Volume Information",
    # Kid OS files in the device root: the artwork pack, its column copy and the
    # test files of firmware/guest.md. They are built for the player's catalog,
    # not mirrored from the library.
    "KIDOS.ART",
    "KIDOS.COL",
    "KIDKEY.BIN",
    "KIDLOG.BIN",
    "KIDREG.BIN",
    "KIDSYNC.BIN",
}
PROTECTED_NAMES_BYTES = {n.encode() for n in PROTECTED_NAMES}
PROTECTED_PREFIXES = (b"._",)
PROTECTED_SUFFIXES = (b".LIB",)


def is_junk(name: bytes) -> bool:
    return (
        name in {n.encode() for n in PROTECTED_NAMES}
        or name.startswith(PROTECTED_PREFIXES)
        or name.endswith(PROTECTED_SUFFIXES)
    )


def key(rel: bytes) -> str:
    """Match key for a relative path: NFC, so NFD-on-FAT32 names compare
    equal to the library's NFC names."""
    return unicodedata.normalize("NFC", os.fsdecode(rel))


def walk(root: bytes) -> dict[str, tuple[bytes, int]]:
    """{normalized relpath: (absolute path, size)} for every real media file."""
    out: dict[str, tuple[bytes, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not is_junk(d))
        for name in filenames:
            if is_junk(name):
                continue
            p = os.path.join(dirpath, name)
            if not os.path.isfile(p):
                continue  # sockets/symlink oddities: not ours to manage
            rel = os.path.relpath(p, root)
            out[key(rel)] = (p, os.path.getsize(p))
    return out


def prune_empty_dirs(root: bytes, dry: bool) -> int:
    """Remove directories (except the root) left empty by removals."""
    removed = 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        if dirpath == root:
            continue
        try:
            if not os.listdir(dirpath):
                if not dry:
                    os.rmdir(dirpath)
                removed += 1
        except OSError:
            pass
    return removed


def scrub(root: bytes, dry: bool) -> int:
    """Delete AppleDouble/Finder junk rsync-era passes may have left."""
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PROTECTED_NAMES_BYTES]
        for name in filenames:
            if name.startswith(PROTECTED_PREFIXES) or name == b".DS_Store":
                p = os.path.join(dirpath, name)
                if not dry:
                    os.unlink(p)
                n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("device", nargs="?", default="/Volumes/M6")
    ap.add_argument("--dry-run", action="store_true", help="list actions, change nothing")
    args = ap.parse_args()

    dev = os.fsencode(args.device)
    lib = os.fsencode(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "library"))

    if not os.path.isdir(dev):
        sys.exit(f"device not mounted at {args.device} (connect it, or pass the mount path)")
    if not os.access(dev, os.W_OK):
        sys.exit(f"{args.device} is not writable")
    if not os.path.isdir(lib):
        sys.exit(f"library not found at {os.fsdecode(lib)}")

    lib_files = walk(lib)
    dev_files = walk(dev)

    artwork = Artwork(os.fsdecode(lib))
    delete = sorted(k for k in dev_files if k not in lib_files)
    copy = []
    with TemporaryDirectory() as tmp:
        for k, (src, size) in sorted(lib_files.items()):
            jpg = artwork.track(k) if k.lower().endswith('.mp3') else None
            if jpg:
                src = Path(os.fsdecode(src))
                staged = Path(tmp) / 'export.mp3'
                device_copy(src, staged, jpg)
                src = os.fsencode(staged)
                size = staged.stat().st_size
            if k in dev_files and dev_files[k][1] == size:
                if not jpg or filecmp.cmp(src, dev_files[k][0], shallow=False):
                    continue
            copy.append(k)
            print(f"copy   {k}")
            if not args.dry_run:
                dst = dev_files[k][0] if k in dev_files else os.path.join(dev, os.fsencode(k))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
    for k in delete:
        print(f"delete {k}")
        if not args.dry_run:
            os.unlink(dev_files[k][0])

    if not args.dry_run:
        scrubbed = scrub(dev, dry=False)
        pruned = prune_empty_dirs(dev, dry=False)
    else:
        scrubbed = pruned = 0

    matched = len(lib_files) - len(copy)
    action = "would copy" if args.dry_run else "copied"
    print(f"done: {len(lib_files)} in library — {len(copy)} {action}, "
          f"{matched} current, {len(delete)} deleted"
          + (f", {scrubbed} junk scrubbed" if scrubbed else ""))
    if not args.dry_run:
        print(f"safely eject before unplugging: diskutil eject {args.device}")


if __name__ == "__main__":
    main()
