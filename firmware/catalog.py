"""Resolve this M6's saved MUSIC.LIB rows against its backed-up FAT directory entries."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack, unpack_from
import subprocess
import tempfile
from unicodedata import normalize
from urllib.parse import unquote

PRIVATE = Path(__file__).resolve().parents[1] / 'backups/m6/private'
BASE = PRIVATE / '2026-12-17'
DATA, CLUSTER = 8192000, 65536


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fnv1a32(data):
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xffffffff
    return h


def catalog_signature(data):
    """Return (song_count, order_checksum) for a MUSIC.LIB byte buffer."""
    require(len(data) >= 48 and data[:8] == b'MUSIC\0\0\0', 'Unrecognized catalog')
    count, _ = unpack_from('<HH', data, 8)
    order_sector, _ = unpack_from('<HH', data, 36)
    begin = order_sector * 512
    end = begin + count * 2
    require(count > 0 and end <= len(data), 'Truncated catalog order table')
    return count, fnv1a32(data[begin:end])


def _lfn_checksum(short11):
    s = 0
    for b in short11:
        s = (((s & 1) << 7) + (s >> 1) + b) & 0xff
    return s


def _short_name(entry):
    stem = entry[:8].rstrip(b' ').decode('ascii', 'replace')
    ext = entry[8:11].rstrip(b' ').decode('ascii', 'replace')
    if entry[12] & 0x08:
        stem = stem.lower()
    if entry[12] & 0x10:
        ext = ext.lower()
    return f'{stem}.{ext}' if ext else stem


class FatReader:
    """Read-only FAT32 directory reader for a raw disk or sparse layout image."""

    def __init__(self, stream):
        self.stream = stream
        stream.seek(0)
        bpb = stream.read(512)
        require(len(bpb) == 512 and bpb[510:512] == b'\x55\xaa', 'Bad FAT32 boot sector')
        bps, spc, rsvd, nfats = unpack_from('<HBHB', bpb, 11)
        fatsz, _, root = unpack_from('<III', bpb, 36)
        require(bps in (512, 1024, 2048, 4096) and spc > 0 and nfats > 0 and fatsz > 0 and root >= 2,
                'Unexpected FAT32 BPB')
        self.bps = bps
        self.spc = spc
        self.rsvd = rsvd
        self.nfats = nfats
        self.fatsz = fatsz
        self.root = root
        self.fat_offset = rsvd * bps
        self.data_offset = (rsvd + nfats * fatsz) * bps
        self.cluster_size = spc * bps
        self.bpb = {
            'bytes_per_sector': bps,
            'sectors_per_cluster': spc,
            'reserved_sectors': rsvd,
            'num_fats': nfats,
            'fat_sectors': fatsz,
            'root_cluster': root,
            'data_offset': self.data_offset,
            'cluster_size': self.cluster_size,
        }
        self._fat_pages = {}
        self._dirs = {}

    def _read_exact(self, offset, size):
        self.stream.seek(offset)
        buf = self.stream.read(size)
        require(len(buf) == size, f'Short disk read at {offset}')
        return buf

    def next_cluster(self, cluster):
        page_idx = (cluster * 4) // 4096
        if page_idx not in self._fat_pages:
            self._fat_pages[page_idx] = self._read_exact(self.fat_offset + page_idx * 4096, 4096)
        raw = unpack_from('<I', self._fat_pages[page_idx], (cluster * 4) % 4096)[0] & 0x0fffffff
        return raw

    def cluster_chain(self, start):
        chain, seen = [], set()
        c = start
        while 2 <= c < 0x0ffffff8:
            require(c not in seen and len(chain) < 4096, f'Corrupt FAT chain at {start}')
            seen.add(c)
            chain.append(c)
            c = self.next_cluster(c)
        require(chain, f'Empty FAT chain at {start}')
        return chain

    def read_dir(self, start_cluster):
        if start_cluster in self._dirs:
            return self._dirs[start_cluster]
        raw = b''.join(
            self._read_exact(self.data_offset + (c - 2) * self.cluster_size, self.cluster_size)
            for c in self.cluster_chain(start_cluster)
        )
        entries = {}
        lfn_parts = {}
        lfn_csum = None
        for off in range(0, len(raw), 32):
            rec = raw[off:off + 32]
            first = rec[0]
            if first == 0x00:
                break
            if first == 0xe5:
                lfn_parts.clear()
                lfn_csum = None
                continue
            attr = rec[11]
            if attr == 0x0f:
                seq = first & 0x3f
                if first & 0x40:
                    lfn_parts = {}
                    lfn_csum = rec[13]
                if rec[13] == lfn_csum and seq > 0:
                    chars = rec[1:11] + rec[14:26] + rec[28:32]
                    lfn_parts[seq] = chars
                else:
                    lfn_parts.clear()
                    lfn_csum = None
                continue
            if attr & 0x08:
                lfn_parts.clear()
                lfn_csum = None
                continue
            if lfn_parts and lfn_csum == _lfn_checksum(rec[:11]):
                ordered = b''.join(lfn_parts[k] for k in sorted(lfn_parts))
                name = ordered.decode('utf-16-le', 'strict').split('\x00', 1)[0]
            else:
                name = _short_name(rec)
            lfn_parts.clear()
            lfn_csum = None
            cluster = (unpack_from('<H', rec, 20)[0] << 16) | unpack_from('<H', rec, 26)[0]
            size = unpack_from('<I', rec, 28)[0]
            entries[off] = (name, attr, cluster, size)
        self._dirs[start_cluster] = entries
        return entries


def _volume_sizes(volume):
    """Map NFC-normalized relative path -> byte size for files on the mounted volume."""
    sizes = {}
    root = os.fsencode(volume)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(b'.')]
        for fn in filenames:
            if fn.startswith(b'._'):
                continue
            full = os.path.join(dirpath, fn)
            rel = normalize('NFC', os.fsdecode(os.path.relpath(full, root)))
            sizes[rel] = os.path.getsize(full)
    return sizes


def resolve_live(music_lib, disk_stream, volume=None, *, vol_sizes=None):
    """Resolve MUSIC.LIB rows directly against a FAT32 disk stream (read-only)."""
    require(len(music_lib) >= 48 and music_lib[:8] == b'MUSIC\0\0\0', 'Unrecognized catalog')
    count, start = unpack_from('<HH', music_lib, 8)
    require(count > 0, 'Empty catalog')
    orders = []
    for sector in unpack_from('<HH', music_lib, 36):
        order = unpack_from(f'<{count}H', music_lib, sector * 512)
        require(sorted(order) == list(range(count)), 'Invalid song order')
        orders.append(order)
    require(all(orders[1][row] == rank for rank, row in enumerate(orders[0])),
            'Song index tables are not inverses')
    reader = FatReader(disk_stream)
    if vol_sizes is None and volume is not None:
        vol_sizes = _volume_sizes(volume)
    rows = []
    identities = []
    for index in range(count):
        pos = start * 512 + index * 256
        require(pos + 256 <= len(music_lib), f'Truncated catalog at row {index}')
        require(music_lib[pos + 148:pos + 152] == b'MP3\0', f'Unexpected format at row {index}')
        parent, offset = unpack_from('<II', music_lib, pos + 156)
        require((parent, offset) == unpack_from('<II', music_lib, pos + 184), 'Inconsistent locator')
        expected = reader.root
        parts = []
        entry_cluster = 0
        entry_size = 0
        for level in range(3):
            directory, at = unpack_from('<II', music_lib, pos + 168 + 8 * level)
            require(directory == expected, f'Broken directory path at row {index} level {level}')
            entries = reader.read_dir(directory)
            require(at in entries, f'Missing directory entry at row {index} level {level} offset {at}')
            name, attr, entry_cluster, entry_size = entries[at]
            require(bool(attr & 0x10) == (level < 2), f'Bad directory attribute at row {index}')
            parts.append(name)
            expected = entry_cluster
        full_path = normalize('NFC', '/'.join(parts))
        require(parts[-1].lower().endswith('.mp3') and entry_size > 0, f'Wrong MP3 at row {index}: {full_path}')
        if vol_sizes is not None:
            require(full_path in vol_sizes and vol_sizes[full_path] == entry_size,
                    f'Disk/volume mismatch for {full_path}: disk={entry_size}, volume={vol_sizes.get(full_path)}')
        rows.append((full_path, parent, offset))
        identities.append((entry_cluster, entry_size))
    require(len(set(row[0] for row in rows)) == count, 'Repeated track mapping')
    return rows, orders, identities, reader.bpb


def device_node(volume):
    """Return the macOS block device path (e.g. /dev/disk4) for a mounted volume."""
    import plistlib
    raw = subprocess.check_output(['diskutil', 'info', '-plist', str(volume)])
    info = plistlib.loads(raw)
    node = info.get('DeviceNode')
    require(bool(node), f'Could not find DeviceNode for {volume}')
    return node, raw


def save_snapshot(out_dir, music_lib, rows, identities, bpb, device_plist=None):
    """Write a dated catalog snapshot beside 2026-12-17, never touching 2026-12-17."""
    out_dir = Path(out_dir).resolve()
    require(out_dir != BASE.resolve() and BASE.resolve() not in out_dir.parents,
            'Refusing to modify the 2026-12-17 recovery snapshot')
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    count, csum = catalog_signature(music_lib)
    lib_path = out_dir / 'MUSIC.LIB'
    lib_path.write_bytes(music_lib)
    os.chmod(lib_path, 0o600)
    meta = {
        'created': datetime.now().astimezone().isoformat(timespec='seconds'),
        'music_lib_sha256': sha256(music_lib).hexdigest(),
        'count': count,
        'order_checksum': csum,
        'bpb': bpb,
        'rows': [
            [path, parent, offset, cluster, size]
            for (path, parent, offset), (cluster, size) in zip(rows, identities, strict=True)
        ],
    }
    cat_path = out_dir / 'catalog.json'
    cat_path.write_text(json.dumps(meta, indent=2) + '\n')
    os.chmod(cat_path, 0o600)
    if device_plist is not None:
        plist_path = out_dir / 'device.plist'
        plist_path.write_bytes(device_plist)
        os.chmod(plist_path, 0o600)
    return out_dir


def load_snapshot(snapshot_dir):
    """Load a dated live catalog snapshot written by save_snapshot()."""
    snapshot_dir = Path(snapshot_dir)
    music_lib = (snapshot_dir / 'MUSIC.LIB').read_bytes()
    meta = json.loads((snapshot_dir / 'catalog.json').read_text())
    require(sha256(music_lib).hexdigest() == meta['music_lib_sha256'], 'Snapshot MUSIC.LIB hash mismatch')
    count, csum = catalog_signature(music_lib)
    require(count == meta['count'] and csum == meta['order_checksum'], 'Snapshot signature mismatch')
    orders = []
    for sector in unpack_from('<HH', music_lib, 36):
        order = unpack_from(f'<{count}H', music_lib, sector * 512)
        require(sorted(order) == list(range(count)), 'Invalid song order')
        orders.append(order)
    rows = [(r[0], r[1], r[2]) for r in meta['rows']]
    identities = [(r[3], r[4]) for r in meta['rows']]
    require(len(rows) == count, 'Snapshot row count mismatch')
    return rows, orders, identities, music_lib


def read_at(stream, cluster, offset, size):
    require(cluster >= 2 and 0 <= offset < CLUSTER and offset % 32 == 0, 'Bad FAT address')
    stream.seek(DATA+(cluster-2)*CLUSTER+offset)
    data = stream.read(size)
    require(len(data) == size, 'Short layout read')
    return data


def first_cluster(entry):
    return (unpack_from('<H', entry, 20)[0] << 16) | unpack_from('<H', entry, 26)[0]


def resolve(stream, manifest, files, current=None, *, visit=None):
    root = read_at(stream, 2, 0, CLUSTER)
    matches = [root[i:i+32] for i in range(0, CLUSTER, 32) if root[i:i+11] == b'MUSIC   LIB']
    require(len(matches) == 1, 'Expected one music catalog')
    entry, = matches
    info = files['MUSIC.LIB']
    require(unpack_from('<I', entry, 28)[0] == info['size'], 'Catalog length changed')
    # This capture has a contiguous catalog. Verify before interpreting its contents.
    data = read_at(stream, first_cluster(entry), 0, info['size'])
    require(sha256(data).hexdigest() == info['sha256'] and data[:8] == b'MUSIC\0\0\0',
            'Unrecognized catalog')
    count, start = unpack_from('<HH', data, 8)
    paths = {track['clusters'][0]: name for name, track in manifest['tracks'].items()}
    require(count == len(paths) == len(manifest['tracks']), 'Catalog and backup disagree')
    orders = []
    for sector in unpack_from('<HH', data, 36):
        order = unpack_from(f'<{count}H', data, sector*512)
        require(sorted(order) == list(range(count)), 'Invalid song order')
        orders.append(order)
    require(all(orders[1][row] == rank for rank, row in enumerate(orders[0])),
            'Song index tables are not inverses')
    if current is not None:
        require(len(current) == len(data) and current[:48] == data[:48],
                'Different catalog layout or song count')
        for sector in unpack_from('<HH', data, 36):
            begin = sector*512
            require(current[begin:begin+count*2] == data[begin:begin+count*2],
                    'Song order changed')
    rows = []
    for index in range(count):
        pos = start*512 + index*256
        if current is not None:
            require(current[pos:pos+244] == data[pos:pos+244],
                    f'Catalog row {index} changed. Do not reuse the snapshot mapping.')
        require(data[pos+148:pos+152] == b'MP3\0', f'Unexpected format at row {index}')
        parent, offset = unpack_from('<II', data, pos+156)
        require((parent, offset) == unpack_from('<II', data, pos+184), 'Inconsistent locator')
        # Follow all three directory levels, including repeated filenames.
        expected = 2
        for level in range(3):
            directory, at = unpack_from('<II', data, pos+168+8*level)
            require(directory == expected, f'Broken directory path at row {index}')
            item = read_at(stream, directory, at, 32)
            require(item[0] not in (0, 229) and not item[11] & 8 and
                    bool(item[11] & 16) == (level < 2), f'Bad directory entry at row {index}')
            expected = first_cluster(item)
        name = paths[expected]
        require(item[8:11] == b'MP3' and unpack_from('<I', item, 28)[0] == files[name]['size'],
                f'Wrong MP3 at row {index}')
        if visit:
            visit(name, data[pos:pos+256], stream)
        rows.append((name, parent, offset))
    require(len(set(row[0] for row in rows)) == count, 'Repeated track mapping')
    return rows, orders


def catalog(current=None, *, visit=None):
    manifest = json.loads((BASE/'layout.json').read_text())
    files = json.loads((BASE/'files.json').read_text())
    archive = BASE/'layout.zst'
    require(sha256(archive.read_bytes()).hexdigest() == manifest['compressed'], 'Damaged layout')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'fat-layout'
        subprocess.run(['zstd', '-dq', '--sparse', str(archive), '-o', str(path)], check=True)
        with path.open('rb') as stream:
            return resolve(stream, manifest, files, current, visit=visit)


def track_path(track):
    path = normalize('NFC', unquote(track[5]))
    require(path.startswith('../library/'), 'Unexpected simulator source')
    return path[len('../library/'):]


def match_library(rows, orders):
    # Match by complete NFC path, never by display title or leaf filename.
    by_path = {normalize('NFC', name): (index, orders[1][index], parent, offset)
               for index, (name, parent, offset) in enumerate(rows)}
    require(len(by_path) == len(rows), 'Ambiguous normalized paths')
    html = (Path(__file__).resolve().parents[1]/'simulator/M6.html').read_text()
    groups, _ = json.JSONDecoder().raw_decode(html.split('const library=', 1)[1])
    missing, matched = set(), set()
    for group in groups:
        for track in group['tracks']:
            path = track_path(track)
            (matched if path in by_path else missing).add(path)
    require(matched == set(by_path), 'Some catalog entries have no simulator source')
    return by_path, missing


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare', type=Path, help='Read a current MUSIC.LIB without modifying it')
    parser.add_argument('--live', action='store_true',
                        help='Read live MUSIC.LIB from --volume and FAT directories read-only from --disk')
    parser.add_argument('--volume', type=Path, default=Path('/Volumes/M6'),
                        help='Mounted M6 volume path (default: /Volumes/M6)')
    parser.add_argument('--disk', type=Path,
                        help='Raw disk or sparse layout image to read FAT directories from (default: auto from --volume)')
    parser.add_argument('--snapshot', type=Path,
                        help='Write a dated snapshot to this folder (default with --live: backups/m6/private/<date>)')
    parser.add_argument('--from-snapshot', type=Path,
                        help='Load rows from an existing dated snapshot folder')
    args = parser.parse_args()
    if args.live:
        music_lib = (args.volume / 'MUSIC.LIB').read_bytes()
        vol_sizes = _volume_sizes(args.volume) if args.volume.is_dir() else None
        dev_plist = None
        unmounted = False
        if args.disk:
            disk_path = args.disk
        else:
            node, dev_plist = device_node(args.volume)
            disk_path = Path(node)
            import time
            for attempt in range(6):
                res = subprocess.run(['diskutil', 'unmount', str(args.volume)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                if res.returncode == 0:
                    unmounted = True
                    break
                if attempt == 5:
                    raise RuntimeError(f'Could not unmount {args.volume}: {res.stderr.strip()}')
                time.sleep(3)
        try:
            with disk_path.open('rb') as stream:
                rows, orders, idents, bpb = resolve_live(
                    music_lib, stream, vol_sizes=vol_sizes
                )
        finally:
            if unmounted:
                subprocess.run(['diskutil', 'mount', str(disk_path)], check=True, stdout=subprocess.DEVNULL)
        count, csum = catalog_signature(music_lib)
        snap = args.snapshot or (PRIVATE / datetime.now().strftime('%Y-%m-%d'))
        save_snapshot(snap, music_lib, rows, idents, bpb, device_plist=dev_plist)
        lookup, missing = match_library(rows, orders)
        print(f'live: {len(lookup)} unique MP3s (sig {count}/{csum:#010x}), '
              f'{len(set(row[1] for row in rows))} parent directories -> {snap}')
        if missing:
            print(f'{len(missing)} simulator files absent from live catalog',
                  sorted({p.split("/")[0] for p in missing}))
    elif args.from_snapshot:
        rows, orders, _, music_lib = load_snapshot(args.from_snapshot)
        count, csum = catalog_signature(music_lib)
        lookup, missing = match_library(rows, orders)
        print(f'snapshot: {len(lookup)} unique MP3s (sig {count}/{csum:#010x}), '
              f'{len(set(row[1] for row in rows))} parent directories')
        if missing:
            print(f'{len(missing)} simulator files absent from snapshot',
                  sorted({p.split("/")[0] for p in missing}))
    else:
        rows, orders = catalog(args.compare.read_bytes() if args.compare else None)
        lookup, missing = match_library(rows, orders)
        print(f'{len(lookup)} unique MP3s, inverse song tables verified, '
              f'{len(set(row[1] for row in rows))} parent directories')
        print(f'{len(missing)} simulator files absent from snapshot',
              sorted({p.split("/")[0] for p in missing}))
