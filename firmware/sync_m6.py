#!/usr/bin/env python3
"""One-command M6 sync: load library + artwork, rescan, rebuild KIDOS.ART and KIDOS.COL, verify and eject.

Usage:
  python3 firmware/sync_m6.py [--volume /Volumes/M6] [--password-file <file>] [--dry-run] [--skip-load] [--no-eject]

Requires the post-scan transfer hook (AFTER_MAIN) in PLAYLIST.AP so the player
returns to USB transfer mode automatically after stock MUSIC.LIB indexing finishes.
Never touches backups/m6/private/2026-12-17.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'firmware'
PIPELINE = ROOT / 'pipeline'
PRIVATE = ROOT / 'backups/m6/private'
EXPECTED_UUID = 'YOUR_M6_VOLUME_UUID'
MARKER_NAME = 'KIDSYNC.BIN'


def fail(msg: str) -> None:
    print(f'sync_m6: {msg}', file=sys.stderr)
    raise SystemExit(1)


def run(cmd: list[str], *, check: bool = True, stdin_file: Path | None = None, capture: bool = False):
    if stdin_file is not None:
        with stdin_file.open('rb') as f:
            return subprocess.run(cmd, check=check, stdin=f, capture_output=capture, text=capture)
    return subprocess.run(cmd, check=check, capture_output=capture, text=capture)


def check_device(volume: Path) -> None:
    ident = run([sys.executable, str(FIRMWARE / 'identify.py')], capture=True).stdout
    if '"usb_id": "10d6:1101"' not in ident:
        fail('M6 not found in USB transfer mode (expected 10d6:1101)')
    if not volume.is_dir():
        fail(f'Volume not mounted at {volume}')
    info = run(['diskutil', 'info', str(volume)], capture=True).stdout
    if EXPECTED_UUID not in info:
        fail(f'Volume at {volume} does not match expected M6 UUID {EXPECTED_UUID}')


def write_marker(volume: Path) -> None:
    marker = volume / MARKER_NAME
    marker.write_bytes(bytes(4096))
    apple_double = volume / f'._ {MARKER_NAME}'.replace(' ', '')
    if apple_double.exists():
        apple_double.unlink()
    os.sync()


def remove_marker(volume: Path) -> None:
    for name in (MARKER_NAME, f'._{MARKER_NAME}'):
        p = volume / name
        if p.exists():
            p.unlink()
    os.sync()


def eject_volume(volume: Path) -> None:
    for attempt in range(6):
        res = run(['diskutil', 'eject', str(volume)], check=False, capture=True)
        if res.returncode == 0:
            return
        if attempt == 5:
            fail(f'Could not eject {volume} (keep the Mac screen unlocked): {res.stderr.strip()}')
        time.sleep(3)


def wait_for_rescan(volume: Path, timeout: int = 240) -> float:
    start = time.monotonic()
    seen_without_record = None
    marker = volume / MARKER_NAME
    while True:
        time.sleep(3)
        elapsed = time.monotonic() - start
        if marker.is_file():
            try:
                head = marker.read_bytes()[:4]
            except OSError:
                head = b''
            if head == b'RSYN':
                return elapsed
            if elapsed > 8 and seen_without_record is None:
                seen_without_record = elapsed
                print(f'Volume returned after {elapsed:.0f}s without RSYN marker yet...')
            if seen_without_record is not None and elapsed - seen_without_record > 20:
                fail('Player returned to transfer mode without running the post-scan sync hook (RSYN missing)')
        if elapsed > timeout:
            fail(f'Timed out after {timeout}s waiting for player to finish rescan and return to transfer mode')


def copy_and_verify(src: Path, dst: Path) -> None:
    expected = sha256(src.read_bytes()).hexdigest()
    shutil.copyfile(src, dst)
    ad = dst.with_name(f'._{dst.name}')
    if ad.exists():
        ad.unlink()
    os.sync()
    actual = sha256(dst.read_bytes()).hexdigest()
    if actual != expected:
        try:
            dst.unlink()
            os.sync()
        except OSError:
            pass
        fail(f'Readback SHA-256 mismatch for {dst.name}: expected {expected[:12]}, got {actual[:12]}')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--volume', type=Path, default=Path('/Volumes/M6'))
    ap.add_argument('--password-file', type=Path,
                    help='File containing sudo password for read-only raw disk catalog read')
    ap.add_argument('--dry-run', action='store_true', help='Preview library sync only, touch nothing')
    ap.add_argument('--skip-load', action='store_true', help='Skip load_device.py (rescan and rebuild pack only)')
    ap.add_argument('--skip-rescan', action='store_true',
                    help='Skip eject/rescan (rebuild pack from current MUSIC.LIB and raw disk)')
    ap.add_argument('--no-eject', action='store_true', help='Leave M6 mounted after copying and verifying pack')
    args = ap.parse_args()

    check_device(args.volume)

    loader_py = PIPELINE / '.venv/bin/python'
    py = str(loader_py) if loader_py.exists() else sys.executable

    if args.dry_run:
        run([py, str(PIPELINE / 'load_device.py'), '--dry-run', str(args.volume)])
        return

    if not args.skip_load:
        print('1/5 Mirroring library and custom artwork to M6...')
        run([py, str(PIPELINE / 'load_device.py'), str(args.volume)])
    else:
        print('1/5 Skipping library mirror (--skip-load).')

    if not args.skip_rescan:
        print('2/5 Triggering post-USB rescan and automatic return to transfer mode...')
        write_marker(args.volume)
        eject_volume(args.volume)
        elapsed = wait_for_rescan(args.volume)
        print(f'    Player rescanned and returned to transfer mode in {elapsed:.0f}s.')
        check_device(args.volume)
    else:
        print('2/5 Skipping rescan (--skip-rescan).')

    print('3/5 Reading live MUSIC.LIB and FAT directories (read-only)...')
    snap_dir = PRIVATE / datetime.now().strftime('%Y-%m-%d-%H%M%S')
    cat_cmd = [sys.executable, str(FIRMWARE / 'catalog.py'), '--live',
               '--volume', str(args.volume), '--snapshot', str(snap_dir)]
    if args.password_file:
        run(['sudo', '-S', '-p', '', *cat_cmd], stdin_file=args.password_file)
    else:
        run(['sudo', *cat_cmd])
    # Ensure the snapshot folder is owned by the current user (sudo created it as root).
    uid, gid = os.getuid(), os.getgid()
    chown_cmd = ['chown', '-R', f'{uid}:{gid}', str(snap_dir)]
    if args.password_file:
        run(['sudo', '-S', '-p', '', *chown_cmd], stdin_file=args.password_file)
    else:
        run(['sudo', *chown_cmd])

    print('4/5 Building and verifying KIDOS.ART (RTA4)...')
    art_out = run(['uv', 'run', str(FIRMWARE / 'artwork.py'), '--from-snapshot', str(snap_dir)],
                  capture=True)
    print('   ', art_out.stdout.strip())
    # Extract verified path from artwork.py output ("... verified at <path>")
    art_path = Path(art_out.stdout.strip().rsplit('verified at ', 1)[1])
    if not art_path.is_file():
        fail(f'Built artwork pack not found at {art_path}')

    print('5/5 Copying KIDOS.ART to M6 and verifying readback...')
    copy_and_verify(art_path, args.volume / 'KIDOS.ART')
    for stale in ('KIDOS.COL', '._KIDOS.COL'):
        p = args.volume / stale
        if p.exists():
            p.unlink()
    remove_marker(args.volume)
    print(f'    Verified KIDOS.ART ({art_path.stat().st_size:,} B) on {args.volume}.')

    if not args.no_eject:
        eject_volume(args.volume)
        print('Done: M6 synced, verified and safely ejected.')
    else:
        print(f'Done: M6 synced and verified (still mounted at {args.volume}).')


if __name__ == '__main__':
    main()
