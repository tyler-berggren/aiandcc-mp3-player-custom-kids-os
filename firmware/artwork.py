# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=12.1"]
# ///
"""Build a private, seekable RGB565 pack (KIDOS.ART) for M6 Kid OS."""
import argparse
import base64
import colorsys
from datetime import datetime
from hashlib import sha256
import io
import json
from pathlib import Path
from struct import pack, unpack_from
from unicodedata import normalize

from PIL import Image, ImageDraw, ImageFont

from catalog import (
    BASE,
    PRIVATE,
    catalog,
    catalog_signature,
    device_node,
    load_snapshot,
    match_library,
    require,
    resolve_live,
    save_snapshot,
    track_path,
)
from functools import lru_cache


def rgb565(group, width):
    data = base64.b64decode(group['cover'].split(',', 1)[1])
    image = Image.open(io.BytesIO(data)).convert('RGB').resize((width, width))
    return b''.join(pack('<H', (r >> 3) << 11 | (g >> 2) << 5 | b >> 3)
                    for r, g, b in image.get_flattened_data())


def available_mixes(mixes, lookup):
    result = []
    for group in mixes:
        tracks = [track for track in group['tracks'] if track_path(track) in lookup]
        if tracks:
            result.append(dict(group, tracks=tracks, rows=[lookup[track_path(t)][0] for t in tracks]))
    return result


@lru_cache(maxsize=1)
def identities():
    rows, _ = catalog()
    tracks = json.loads((BASE/'layout.json').read_text())['tracks']
    files = json.loads((BASE/'files.json').read_text())
    return b''.join(pack('<II', tracks[name]['clusters'][0], files[name]['size'])
                    for name, _, _ in rows)


def pack_identities(idents):
    return b''.join(pack('<II', cluster, size) for cluster, size in idents)


def build_artwork(mixes, shows, *, idents=None, catalog_meta=None):
    # Store each distinct large source once. Playlist records point to a
    # contiguous array of 16-bit cover and catalog row pairs in simulator playback order.
    # RTA2 (32-byte header) is kept for legacy offline tests; RTA3 (48-byte header)
    # adds catalog song count, order checksum and pack checksum for on-device checks.
    hdr_size = 48 if catalog_meta is not None else 32
    ident_bytes = pack_identities(idents) if idents is not None else identities()
    sources = {}
    table = bytearray()
    indices = bytearray()
    for group in mixes:
        table.extend(pack('<II', hdr_size+8*len(mixes)+len(indices), len(group['tracks'])))
        for track, row in zip(group['tracks'], group['rows'], strict=True):
            cover = shows.get(track[4], group)['cover']
            indices.extend(pack('<HH', sources.setdefault(cover, len(sources)), row))
    pairs = (len(mixes)+1)//2
    index = table+indices+bytes(-len(indices)%8)+ident_bytes
    start = (hdr_size+len(index)+511)//512
    large = start+113*pairs
    sectors = large+232*len(sources)
    require(0 < len(mixes) <= 65535 and sectors < 1 << 23, 'Artwork exceeds file limits')
    body = bytearray(index.ljust(start*512 - hdr_size, b'\0'))
    tiles = [rgb565(group, 113) for group in mixes]
    if len(tiles) % 2:
        tiles.append(pack('<H', 0x1084)*113**2)
    for left, right in zip(tiles[::2], tiles[1::2]):
        for i in range(0, len(left), 226):
            body.extend(left[i:i+226]+right[i:i+226]+bytes(60))
    for cover in sources:
        pixels = rgb565({'cover': cover}, 232)
        for i in range(0, len(pixels), 464):
            body.extend(pixels[i:i+464]+bytes(48))
    if catalog_meta is not None:
        cat_count, cat_csum = catalog_meta
        pack_csum = unpack_from('<I', sha256(body).digest())[0]
        header = pack('<4s11I', b'RTA3', start, pairs, large, len(sources), len(mixes),
                      len(indices)//4, sectors, cat_count, cat_csum, pack_csum, 0)
    else:
        header = pack('<4s7I', b'RTA2', start, pairs, large, len(sources), len(mixes),
                      len(indices)//4, sectors)
    data = header + bytes(body)
    require(len(data) == sectors*512, 'Bad artwork size')
    return data + sha256(data).digest()


def verify_artwork(data, mixes, *, idents=None, catalog_meta=None):
    require(len(data) >= 544 and sha256(data[:-32]).digest() == data[-32:],
            'Damaged artwork file')
    ident_bytes = pack_identities(idents) if idents is not None else identities()
    magic = data[:4]
    if catalog_meta is not None:
        require(magic == b'RTA3', 'Expected RTA3 artwork pack')
        hdr_size = 48
        _, start, pairs, large, count, groups, tracks, sectors, cat_count, cat_csum, pack_csum, reserved = unpack_from('<4s11I', data)
        require((cat_count, cat_csum) == catalog_meta and reserved == 0 and
                pack_csum == unpack_from('<I', sha256(data[48:-32]).digest())[0],
                'Artwork catalog or pack checksum mismatch')
    else:
        require(magic == b'RTA2', 'Expected RTA2 artwork pack')
        hdr_size = 32
        _, start, pairs, large, count, groups, tracks, sectors = unpack_from('<4s7I', data)
    require(groups == len(mixes) and pairs == (groups+1)//2 and
            start == (hdr_size+8*groups+8*((tracks+1)//2)+len(ident_bytes)+511)//512 and large == start+113*pairs and
            sectors == large+232*count and sectors < 1 << 23 and len(data) == sectors*512+32,
            'Wrong artwork layout')
    cursor = hdr_size+8*groups
    for i, group in enumerate(mixes):
        offset, n = unpack_from('<II', data, hdr_size+8*i)
        require(offset == cursor and n == len(group['tracks']) and cursor+4*n <= start*512,
                'Wrong artwork order')
        entries = unpack_from(f'<{2*n}H', data, offset)
        require(all(v < count for v in entries[::2]) and list(entries[1::2]) == group['rows'],
                'Wrong cover or catalog row')
        cursor += 4*n
    require(cursor == hdr_size+8*groups+4*tracks, 'Wrong track total')
    cursor += -cursor%8
    require(data[cursor:cursor+len(ident_bytes)] == ident_bytes, 'Changed track identities')
    return data[4:20]


def load_simulator_groups(root):
    html = (root/'simulator/M6.html').read_text()
    groups, _ = json.JSONDecoder().raw_decode(html.split('const library=', 1)[1])
    shows, _ = json.JSONDecoder().raw_decode(html.split('const showArt=', 1)[1])
    portraits, _ = json.JSONDecoder().raw_decode(html.split('const portraits=', 1)[1])
    return groups, shows, portraits


def _rgb565_pixel(r, g, b):
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def _image_to_rgb565_sectors(img, width, height):
    """Encode an RGB Pillow image (width <= 256) as one 512-byte sector per row."""
    rgb = img.convert('RGB')
    if rgb.size != (width, height):
        rgb = rgb.resize((width, height), Image.Resampling.LANCZOS)
    flat = rgb.get_flattened_data()
    pad = bytes(512 - width * 2)
    out = bytearray()
    for y in range(height):
        row = flat[y * width:(y + 1) * width]
        out.extend(b''.join(pack('<H', _rgb565_pixel(r, g, b)) for r, g, b in row))
        out.extend(pad)
    return bytes(out)


def _parse_tint(tint):
    """Consistent dark Kid OS background and rail (no color bleed on M6 LCD)."""
    return (16, 18, 34), 0x1084, 0x4208


@lru_cache(maxsize=4)
def _font(size):
    for path in (
        '/System/Library/Fonts/SFNS.ttf',
        '/System/Library/Fonts/HelveticaNeue.ttc',
        '/System/Library/Fonts/Helvetica.ttc',
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _truncate_text(draw, text, font, max_w):
    if draw.textlength(text, font=font) <= max_w:
        return text
    ell = '…'
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ell, font=font) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ell


def _draw_mini_note(draw, x, y, color):
    """Draw a crisp 9x11 eighth-note icon at (x, y) without relying on Unicode font glyphs."""
    draw.ellipse((x, y + 6, x + 4, y + 10), fill=color)
    draw.line((x + 4, y + 8, x + 4, y + 1), fill=color, width=2)
    draw.line((x + 4, y + 1, x + 8, y), fill=color, width=2)
    draw.line((x + 8, y, x + 8, y + 3), fill=color, width=1)


def _render_caption(name, count, tint):
    """Render a 240x38 RGB565 bottom caption strip (title + vector note + track count)."""
    bg_rgb, _, _ = _parse_tint(tint)
    img = Image.new('RGB', (240, 38), bg_rgb)
    draw = ImageDraw.Draw(img)
    display = name[:-11] if name.endswith(' Essentials') else name
    f_title = _font(15)
    f_sub = _font(12)
    title = _truncate_text(draw, display, f_title, 224)
    tw = draw.textlength(title, font=f_title)
    draw.text(((240 - tw) / 2, 1), title, fill=(255, 255, 255), font=f_title)
    num = str(count)
    nw = draw.textlength(num, font=f_sub)
    total_w = 13 + nw
    sx = (240 - total_w) / 2
    sub_color = (195, 205, 226)
    _draw_mini_note(draw, int(sx), 20, sub_color)
    draw.text((sx + 13, 19), num, fill=sub_color, font=f_sub)
    return _image_to_rgb565_sectors(img, 240, 38)


def _render_track_caption(title_text, artist_text, tint):
    """Render a 240x38 RGB565 track strip (188px centered; shifted +18px in Search beside 32x32 cover)."""
    bg_rgb = (16, 16, 32)  # exact RGB565 0x1084
    img = Image.new('RGB', (240, 38), bg_rgb)
    draw = ImageDraw.Draw(img)
    f_title = _font(14)
    f_sub = _font(12)
    title = _truncate_text(draw, title_text, f_title, 188)
    artist = _truncate_text(draw, artist_text, f_sub, 188)
    tw = draw.textlength(title, font=f_title)
    aw = draw.textlength(artist, font=f_sub)
    draw.text(((240 - tw) / 2, 2), title, fill=(255, 255, 255), font=f_title)
    draw.text(((240 - aw) / 2, 21), artist, fill=(195, 205, 226), font=f_sub)
    return _image_to_rgb565_sectors(img, 240, 38)


def _draw_tab_icon(draw, idx, cx, cy, color, s):
    """Draw one of the 4 Kid OS tab icons at 4x supersampled coordinates."""
    lw = max(2, int(2.1 * s))
    if idx == 0:  # Artists: person + small note/person
        r = 4.2 * s
        draw.ellipse((cx - 4.5*s - r, cy - 5.5*s - r, cx - 4.5*s + r, cy - 5.5*s + r), outline=color, width=lw)
        draw.arc((cx - 10.5*s, cy + 1*s, cx + 1.5*s, cy + 13*s), 180, 360, fill=color, width=lw)
        r2 = 2.8 * s
        draw.ellipse((cx + 5.5*s - r2, cy - 3.5*s - r2, cx + 5.5*s + r2, cy - 3.5*s + r2), outline=color, width=lw)
        draw.line((cx + 5.5*s, cy + 0.5*s, cx + 2*s, cy + 8*s), fill=color, width=lw)
    elif idx == 1:  # Albums: framed picture
        x0, y0, x1, y1 = cx - 9*s, cy - 8*s, cx + 9*s, cy + 8*s
        draw.rounded_rectangle((x0, y0, x1, y1), radius=3*s, outline=color, width=lw)
        draw.line((x0 + 1*s, y1 - 3*s, cx - 2*s, cy - 1*s, cx + 2*s, cy + 3*s, cx + 5*s, cy + 0.5*s, x1 - 1*s, y1 - 3*s),
                  fill=color, width=lw)
        draw.ellipse((cx + 3*s, cy - 5.5*s, cx + 6*s, cy - 2.5*s), fill=color)
    elif idx == 2:  # Playlists: 3 bars + eighth note
        for dy, length in ((-5.5, 10), (0, 8), (5.5, 6)):
            draw.line((cx - 9.5*s, cy + dy*s, cx - 9.5*s + length*s, cy + dy*s), fill=color, width=lw)
        draw.line((cx + 5*s, cy + 5.5*s, cx + 5*s, cy - 6*s, cx + 9.5*s, cy - 7.5*s), fill=color, width=lw)
        draw.ellipse((cx + 0.5*s, cy + 3.5*s, cx + 5.8*s, cy + 8.2*s), outline=color, width=lw)
    elif idx == 3:  # Movies & Shows: filmstrip + play triangle
        x0, y0, x1, y1 = cx - 8.5*s, cy - 8.5*s, cx + 8.5*s, cy + 8.5*s
        draw.rectangle((x0, y0, x1, y1), outline=color, width=lw)
        for dx in (-4.5, 4.5):
            draw.line((cx + dx*s, y0, cx + dx*s, y1), fill=color, width=lw)
        for dy in (-3, 3):
            draw.line((x0, cy + dy*s, cx - 4.5*s, cy + dy*s), fill=color, width=lw)
            draw.line((cx + 4.5*s, cy + dy*s, x1, cy + dy*s), fill=color, width=lw)
        draw.polygon(((cx - 1.8*s, cy - 3.2*s), (cx + 2.8*s, cy), (cx - 1.8*s, cy + 3.2*s)), fill=color)
    else:  # Search: magnifying glass
        r = 6.2 * s
        gx, gy = cx - 1.8 * s, cy - 1.8 * s
        draw.ellipse((gx - r, gy - r, gx + r, gy + r), outline=color, width=lw)
        draw.line((gx + 4.4 * s, gy + 4.4 * s, cx + 8.5 * s, cy + 8.5 * s), fill=color, width=lw)


def _render_tab_bars():
    """Render 5 pre-rendered 240x38 tab bars (one per active tab 0..4)."""
    s = 4
    out = bytearray()
    centers = (24, 72, 120, 168, 216)
    for active in range(5):
        img = Image.new('RGB', (240 * s, 38 * s), (26, 28, 48))
        draw = ImageDraw.Draw(img)
        draw.line((0, 37 * s, 240 * s, 37 * s), fill=(46, 49, 72), width=s)
        for i, cx in enumerate(centers):
            if i == active:
                draw.rounded_rectangle(
                    ((cx - 19) * s, 4 * s, (cx + 19) * s, 33 * s),
                    radius=9 * s,
                    fill=(113, 255, 226),
                )
                color = (16, 18, 34)
            else:
                color = (151, 155, 181)
            _draw_tab_icon(draw, i, cx * s, 18.5 * s, color, s)
        out.extend(_image_to_rgb565_sectors(img, 240, 38))
    return bytes(out)


def _fold_search(text):
    """Fold text to uppercase ASCII A-Z0-9 (stripping accents, spaces and punctuation)."""
    nfkd = normalize('NFKD', text or '').upper()
    return ''.join(ch for ch in nfkd if 'A' <= ch <= 'Z' or '0' <= ch <= '9')


def build_shelves(groups, shows, portraits, lookup):
    """Build the 4 Kid OS shelves (Artists, Albums, Playlists, Movies & Shows) matching player.html."""
    songs = []
    groups_avail = []
    for g in groups:
        g_items = []
        for t in g['tracks']:
            p = track_path(t)
            if p not in lookup:
                continue
            show_info = shows.get(t[4])
            song = {
                'name': t[0],
                'artist': t[1],
                'len': t[2],
                'album': t[3],
                'show': t[4],
                'row': lookup[p][0],
                'cover': show_info['cover'] if show_info else g['cover'],
                'tint': (show_info.get('tint') if show_info else None) or g.get('tint'),
                'group': g,
            }
            songs.append(song)
            g_items.append(song)
        if g_items:
            groups_avail.append({
                'name': g['name'],
                'mix': g['mix'],
                'cover': g['cover'],
                'tint': g.get('tint'),
                'items': g_items,
            })
    # Bluey's 8th album track is stored in Kids Party (matches player.html lines 131-135).
    bluey = next((g for g in groups_avail if g['name'].startswith('Bluey the Album')), None)
    if bluey:
        shared = next(
            (s for s in songs if s['album'] == bluey['name'] and s['group']['name'] != bluey['name']
             and s['name'].startswith('Who Likes to Dance?')),
            None,
        )
        if shared and not any(s['name'] == shared['name'] for s in bluey['items']):
            bluey['items'].insert(7, shared)

    # Tab 0: Artists sorted by track count descending (stable order on ties).
    artist_order = []
    by_artist = {}
    for s in songs:
        a = s['artist']
        if a not in by_artist:
            artist_order.append(a)
            by_artist[a] = []
        by_artist[a].append(s)
    artists = []
    for name in artist_order:
        items = by_artist[name]
        p_info = portraits.get(normalize('NFC', name), {})
        artists.append({
            'name': name,
            'cover': p_info.get('cover', items[0]['group']['cover']),
            'tint': p_info.get('tint', items[0]['group'].get('tint')),
            'items': items,
        })
    artists.sort(key=lambda a: len(a['items']), reverse=True)

    # Tab 1: Albums, Tab 2: Playlists, Tab 3: Movies & Shows
    albums = [g for g in groups_avail if not g['mix']]
    playlists = [g for g in groups_avail if g['mix']]
    movies = []
    for name, info in shows.items():
        items = [s for s in songs if s['show'] == name]
        if items:
            movies.append({
                'name': name,
                'cover': info['cover'],
                'tint': info.get('tint'),
                'items': items,
            })
    return [artists, albums, playlists, movies], songs


def build_artwork_v4(shelves, songs, *, idents, catalog_meta):
    """Build an RTA4 pack with 4 tabs (Artists, Albums, Playlists, Movies & Shows),
    pre-rendered tab bars, 113px tile grids, 240x38 collection & track captions,
    track durations, and 232px large covers."""
    require(len(shelves) == 4 and all(len(s) > 0 for s in shelves), 'Expected 4 non-empty shelves')
    hdr_size = 64
    tab_table_size = 4 * 16
    all_colls = [c for shelf in shelves for c in shelf]
    coll_table_size = len(all_colls) * 16
    pairs_base = hdr_size + tab_table_size + coll_table_size

    sources = {}
    coll_table = bytearray()
    indices = bytearray()
    for coll in all_colls:
        _, bg_565, rail_565 = _parse_tint(coll.get('tint'))
        coll_cov = sources.setdefault(coll['cover'], len(sources))
        coll_table.extend(pack('<IIHHHH', pairs_base + len(indices), len(coll['items']), bg_565, rail_565, coll_cov, 0))
        for item in coll['items']:
            cover_idx = sources.setdefault(item['cover'], len(sources))
            indices.extend(pack('<HH', cover_idx, item['row']))

    cat_count, cat_csum = catalog_meta
    by_row = {s['row']: s for s in songs}
    require(len(by_row) == cat_count, f'Track metadata count {len(by_row)} != catalog count {cat_count}')
    track_lens_bytes = b''.join(pack('<H', min(65535, max(0, int(round(by_row[r]['len']))))) for r in range(cat_count))
    search_records = bytearray()
    for r in range(cat_count):
        s = by_row[r]
        cov_idx = sources.setdefault(s['cover'], len(sources))
        fields = [s['name'], s['artist'], s['album'], s['group']['name'], s.get('show') or '']
        folded = '|'.join(_fold_search(f) for f in fields if f)
        search_records.extend(pack('<HH', cov_idx, r) + folded.encode('ascii')[:60].ljust(60, b'\0'))

    ident_bytes = pack_identities(idents)
    indices_pad = bytes(-len(indices) % 8)
    track_lens_offset = hdr_size + tab_table_size + coll_table_size + len(indices) + len(indices_pad) + len(ident_bytes)
    lens_pad = bytes(-(track_lens_offset + len(track_lens_bytes)) % 4)
    search_offset = track_lens_offset + len(track_lens_bytes) + len(lens_pad)
    index_bytes_len = (search_offset - hdr_size) + len(search_records)
    tabs_sector = (hdr_size + index_bytes_len + 511) // 512
    grid_sector = tabs_sector + 5 * 38

    tab_table = bytearray()
    cursor_coll = 0
    cursor_grid = grid_sector
    for shelf in shelves:
        pairs = (len(shelf) + 1) // 2
        tab_table.extend(pack('<IIII', cursor_coll, len(shelf), cursor_grid, pairs))
        cursor_coll += len(shelf)
        cursor_grid += 113 * pairs

    captions_sector = cursor_grid
    track_caps_sector = captions_sector + 38 * len(all_colls)
    thumbs_sector = track_caps_sector + 38 * cat_count
    large_sector = thumbs_sector + 4 * len(sources)
    sectors = large_sector + 232 * len(sources)
    require(len(all_colls) <= 65535 and sectors < 1 << 23, 'RTA4 pack exceeds file limits')

    index = (bytes(tab_table) + bytes(coll_table) + bytes(indices) + indices_pad +
             ident_bytes + track_lens_bytes + lens_pad + bytes(search_records))
    body = bytearray(index.ljust(tabs_sector * 512 - hdr_size, b'\0'))
    body.extend(_render_tab_bars())

    # Tile pairs per shelf (cache 113px tiles by cover string to avoid re-decoding duplicates).
    tile_cache = {}
    for shelf in shelves:
        tiles = []
        for coll in shelf:
            cov = coll['cover']
            if cov not in tile_cache:
                tile_cache[cov] = rgb565({'cover': cov}, 113)
            tiles.append(tile_cache[cov])
        if len(tiles) % 2:
            tiles.append(pack('<H', 0x1084) * 113**2)
        for left, right in zip(tiles[::2], tiles[1::2]):
            for i in range(0, len(left), 226):
                body.extend(left[i:i+226] + right[i:i+226] + bytes(60))

    # Collection captions: 38 sectors per collection.
    for coll in all_colls:
        body.extend(_render_caption(coll['name'], len(coll['items']), coll.get('tint')))

    # Track captions (Now Playing title + artist): 38 sectors per catalog row.
    for r in range(cat_count):
        s = by_row[r]
        body.extend(_render_track_caption(s['name'], s['artist'], s.get('tint')))

    # 32x32 RGB565 thumbnails (4 sectors = 2,048 bytes each) for inline Search results.
    for cov in sources:
        body.extend(rgb565({'cover': cov}, 32))

    # Large covers: 232 sectors per distinct cover.
    for cov in sources:
        pixels = rgb565({'cover': cov}, 232)
        for i in range(0, len(pixels), 464):
            body.extend(pixels[i:i+464] + bytes(48))

    pack_csum = unpack_from('<I', sha256(body).digest())[0]
    header = pack('<4s15I', b'RTA4', tabs_sector, grid_sector, large_sector, len(sources),
                  captions_sector, len(all_colls), sectors, cat_count, cat_csum, pack_csum,
                  hdr_size, hdr_size + tab_table_size, track_caps_sector, track_lens_offset, search_offset)
    data = header + bytes(body)
    require(len(data) == sectors * 512, 'Bad RTA4 size')
    return data + sha256(data).digest()


def verify_artwork_v4(data, shelves, *, idents, catalog_meta):
    require(len(data) >= 544 and sha256(data[:-32]).digest() == data[-32:], 'Damaged RTA4 file')
    (magic, tabs_sector, grid_sector, large_sector, covers, captions_sector, total_colls,
     sectors, cat_count, cat_csum, pack_csum, tab_off, coll_off, track_caps_sec, track_lens_off, search_off) = unpack_from('<4s15I', data)
    all_colls = [c for shelf in shelves for c in shelf]
    require(magic == b'RTA4' and total_colls == len(all_colls) and (cat_count, cat_csum) == catalog_meta and
            pack_csum == unpack_from('<I', sha256(data[64:-32]).digest())[0] and
            tab_off == 64 and coll_off == 128 and search_off > track_lens_off and
            grid_sector == tabs_sector + 5 * 38 and
            track_caps_sec == captions_sector + 38 * total_colls and
            large_sector == track_caps_sec + 38 * cat_count + 4 * covers and
            sectors == large_sector + 232 * covers and len(data) == sectors * 512 + 32,
            'Wrong RTA4 layout')
    cursor_coll = 0
    cursor_grid = grid_sector
    for t, shelf in enumerate(shelves):
        first, count, gsec, pairs = unpack_from('<4I', data, tab_off + 16 * t)
        require((first, count, gsec, pairs) == (cursor_coll, len(shelf), cursor_grid, (len(shelf) + 1) // 2),
                f'Bad RTA4 tab {t} record')
        cursor_coll += count
        cursor_grid += 113 * pairs
    require(cursor_grid == captions_sector, 'RTA4 grid/captions boundary mismatch')
    cursor = coll_off + 16 * total_colls
    for i, coll in enumerate(all_colls):
        off, n, _, _, _ = unpack_from('<IIHHI', data, coll_off + 16 * i)
        require(off == cursor and n == len(coll['items']), f'Bad RTA4 collection {i}')
        entries = unpack_from(f'<{2 * n}H', data, off)
        require(all(v < covers for v in entries[::2]) and list(entries[1::2]) == [x['row'] for x in coll['items']],
                f'Wrong cover or catalog row in collection {i}')
        cursor += 4 * n
    cursor += -cursor % 8
    ident_bytes = pack_identities(idents)
    require(data[cursor:cursor + len(ident_bytes)] == ident_bytes, 'Changed RTA4 track identities')
    require(track_lens_off == cursor + len(ident_bytes), 'Bad RTA4 track_lens_offset')


def build_pack_for_catalog(root, rows, orders, idents, music_lib):
    groups, shows, portraits = load_simulator_groups(root)
    lookup, missing = match_library(rows, orders)
    shelves, songs = build_shelves(groups, shows, portraits, lookup)
    cat_meta = catalog_signature(music_lib)
    data = build_artwork_v4(shelves, songs, idents=idents, catalog_meta=cat_meta)
    verify_artwork_v4(data, shelves, idents=idents, catalog_meta=cat_meta)
    return data, shelves, missing, cat_meta


def write_private_pack(root, data):
    # Content-addressed private output, never replace a device file or a backup.
    path = root/'firmware/private'/sha256(data).hexdigest()/'KIDOS.ART'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as out:
            out.write(data)
    require(path.read_bytes() == data, 'Artwork readback failed')
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true',
                        help='Build RTA4 pack from live MUSIC.LIB and raw disk (read-only)')
    parser.add_argument('--volume', type=Path, default=Path('/Volumes/M6'),
                        help='Mounted M6 volume path (default: /Volumes/M6)')
    parser.add_argument('--disk', type=Path,
                        help='Raw disk or sparse layout image (default: auto from --volume)')
    parser.add_argument('--snapshot', type=Path,
                        help='Save dated live snapshot to this folder')
    parser.add_argument('--from-snapshot', type=Path,
                        help='Build RTA4 pack from an existing dated snapshot folder')
    parser.add_argument('--rta2', action='store_true',
                        help='Build legacy RTA2 pack from the 2026-12-17 snapshot')
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    if args.live:
        music_lib = (args.volume / 'MUSIC.LIB').read_bytes()
        dev_plist = None
        if args.disk:
            disk_path = args.disk
        else:
            node, dev_plist = device_node(args.volume)
            disk_path = Path(node)
        with disk_path.open('rb') as stream:
            rows, orders, idents, bpb = resolve_live(
                music_lib, stream, volume=args.volume if args.volume.is_dir() else None
            )
        snap = args.snapshot or (PRIVATE / datetime.now().strftime('%Y-%m-%d'))
        save_snapshot(snap, music_lib, rows, idents, bpb, device_plist=dev_plist)
        data, shelves, missing, cat_meta = build_pack_for_catalog(root, rows, orders, idents, music_lib)
        path = write_private_pack(root, data)
        counts = '/'.join(str(len(s)) for s in shelves)
        print(f'4 tabs ({counts} collections), {len(data):,} bytes (RTA4 sig {cat_meta[0]}/{cat_meta[1]:#010x}) '
              f'verified at {path} (snapshot {snap})')
    elif args.from_snapshot:
        rows, orders, idents, music_lib = load_snapshot(args.from_snapshot)
        data, shelves, missing, cat_meta = build_pack_for_catalog(root, rows, orders, idents, music_lib)
        path = write_private_pack(root, data)
        counts = '/'.join(str(len(s)) for s in shelves)
        print(f'4 tabs ({counts} collections), {len(data):,} bytes (RTA4 sig {cat_meta[0]}/{cat_meta[1]:#010x}) '
              f'verified at {path}')
    else:
        groups, shows, portraits = load_simulator_groups(root)
        rows, orders = catalog()
        lookup, _ = match_library(rows, orders)
        if args.rta2:
            mixes = available_mixes([g for g in groups if g['mix']], lookup)
            data = build_artwork(mixes, shows)
            verify_artwork(data, mixes)
            path = write_private_pack(root, data)
            print(f'{len(mixes)} playlists, {len(data):,} bytes verified at {path}')
        else:
            tracks = json.loads((BASE/'layout.json').read_text())['tracks']
            files = json.loads((BASE/'files.json').read_text())
            idents = [(tracks[name]['clusters'][0], files[name]['size']) for name, _, _ in rows]
            music_lib = (root/'firmware/private/catalog/MUSIC.LIB').read_bytes()
            data, shelves, _, cat_meta = build_pack_for_catalog(root, rows, orders, idents, music_lib)
            path = write_private_pack(root, data)
            counts = '/'.join(str(len(s)) for s in shelves)
            print(f'4 tabs ({counts} collections), {len(data):,} bytes (RTA4 sig {cat_meta[0]}/{cat_meta[1]:#010x}) '
                  f'verified at {path}')
