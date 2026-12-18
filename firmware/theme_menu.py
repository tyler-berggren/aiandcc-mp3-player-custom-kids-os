"""Restyle the stock M6 system menu E-book tile to 'Kid OS' with a custom icon.

Patches three resource files (all in LFI block 3, zero size/offset changes):
  - common.sty, cm_blue.sty: UTF-16LE 'E-book\\0\\0' -> 'Kid OS\\0' (exact 16 bytes)
  - mainmenu.sty: replaces the 53x48 E-book icons ([8], [28]) and the middle-right
    E-book cell in all nine 240x286 main-menu screens ([6,7,9,12,14,16,18,20,22])
    with a bold geometric headphones + heart icon matching the stock menu style.
"""
from __future__ import annotations

import struct
from PIL import Image, ImageDraw

EBOOK_UTF16 = 'E-book\0\0'.encode('utf-16le')
KIDOS_UTF16 = 'Kid OS\0\0'.encode('utf-16le')
assert len(EBOOK_UTF16) == len(KIDOS_UTF16) == 16

FULL_SCREENS = (6, 7, 9, 12, 14, 16, 18, 20, 22)
SELECTED_SCREEN = 7
STANDALONE_ICONS = (8, 28)
# Middle-right cell in the 240x286 3x3 main menu grid (exact stock E-book bounds: x 175..223, y 143..186)
CELL_X, CELL_Y, CELL_W, CELL_H = 172, 140, 53, 48


def _rgb565(r: int, g: int, b: int) -> int:
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def render_kidos_icon(selected: bool) -> Image.Image:
    """Render a 53x48 bold geometric headphones + heart icon (4x supersampled)."""
    s = 4
    w, h = 53 * s, 48 * s
    mask = Image.new('L', (w, h), 0)
    d = ImageDraw.Draw(mask)
    lw = 4 * s
    # Outer headphone headband arch
    d.arc((6 * s, 4 * s, 47 * s, 44 * s), 180, 360, fill=255, width=lw)
    # Left & right earcups (bold rounded rectangles)
    d.rounded_rectangle((4 * s, 22 * s, 14 * s, 42 * s), radius=4 * s, fill=255)
    d.rounded_rectangle((39 * s, 22 * s, 49 * s, 42 * s), radius=4 * s, fill=255)
    # Inner earcup cutouts for crisp line-art feel
    d.rounded_rectangle((7 * s, 26 * s, 11 * s, 38 * s), radius=2 * s, fill=0)
    d.rounded_rectangle((42 * s, 26 * s, 46 * s, 38 * s), radius=2 * s, fill=0)
    # Cheerful heart in the center between the earcups
    cx, cy = 26.5 * s, 29 * s
    r = 4.6 * s
    d.ellipse((cx - 2 * r + 1.2 * s, cy - r, cx + 1.2 * s, cy + r), fill=255)
    d.ellipse((cx - 1.2 * s, cy - r, cx + 2 * r - 1.2 * s, cy + r), fill=255)
    d.polygon([
        (cx - 1.9 * r + 1.2 * s, cy + 0.25 * r),
        (cx + 1.9 * r - 1.2 * s, cy + 0.25 * r),
        (cx, cy + 2.3 * r),
    ], fill=255)
    alpha = mask.resize((53, 48), Image.Resampling.LANCZOS)
    img = Image.new('RGB', (53, 48), (0, 0, 0))
    px, apx = img.load(), alpha.load()
    for y in range(48):
        t = y / 47.0
        if selected:
            # Match stock coral-pink-to-red vertical gradient in mainmenu_7
            cr, cg, cb = 255, int(130 * (1.0 - t) + 20 * t), int(125 * (1.0 - t) + 25 * t)
        else:
            cr, cg, cb = 240, 240, 240
        for x in range(53):
            a = apx[x, y] / 255.0
            px[x, y] = (int(cr * a), int(cg * a), int(cb * a))
    return img


def _encode565(img: Image.Image) -> bytes:
    flat = img.convert('RGB').get_flattened_data()
    return b''.join(struct.pack('<H', _rgb565(r, g, b)) for r, g, b in flat)


def patch_files(files: dict[str, bytes]) -> dict[str, bytes]:
    """Return updated copies of common.sty, cm_blue.sty, and mainmenu.sty (same sizes)."""
    out = dict(files)
    for name in ('common.sty', 'cm_blue.sty'):
        data = out[name]
        assert EBOOK_UTF16 in data, f'Missing E-book label in {name}'
        patched = data.replace(EBOOK_UTF16, KIDOS_UTF16)
        assert len(patched) == len(data), f'{name} size changed'
        out[name] = patched

    mm = bytearray(out['mainmenu.sty'])
    icon_white = _encode565(render_kidos_icon(selected=False))
    icon_sel = _encode565(render_kidos_icon(selected=True))

    for idx in STANDALONE_ICONS:
        off, length, typ, w, h, _ = struct.unpack_from('<IIHHHH', mm, 0x400 + idx * 16)
        assert (typ, w, h, length) == (2, 53, 48, 53 * 48 * 2), f'Unexpected icon [{idx}]'
        mm[off:off + length] = icon_white

    # Replace mainmenu.sty English string [7] ('EBook') with 'Kid OS' using unused [6] ('Dictionary', 22B at 0x1bc64c)
    e_off, e_len = struct.unpack_from('<II', mm, 0x1bc4fc)
    assert mm[e_off:e_off + e_len] == 'EBook\0'.encode('utf-16le'), 'Unexpected mainmenu.sty EBook entry'
    d_off, d_len = struct.unpack_from('<II', mm, 0x1bc4f4)
    assert mm[d_off:d_off + d_len] == 'Dictionary\0'.encode('utf-16le') and d_len >= len(KIDOS_UTF16)
    mm[d_off:d_off + len(KIDOS_UTF16)] = KIDOS_UTF16
    struct.pack_into('<II', mm, 0x1bc4fc, d_off, len(KIDOS_UTF16))

    for idx in FULL_SCREENS:
        off, length, typ, w, h, _ = struct.unpack_from('<IIHHHH', mm, 0x400 + idx * 16)
        assert (typ, w, h, length) == (2, 240, 286, 240 * 286 * 2), f'Unexpected screen [{idx}]'
        src = icon_sel if idx == SELECTED_SCREEN else icon_white
        # Clear slightly wider 58x54 box around stock book (x 170..227, y 138..191) to black, then paste 53x48 icon
        zero_row = bytes(58 * 2)
        for dy in range(54):
            row_off = off + ((138 + dy) * 240 + 170) * 2
            mm[row_off:row_off + 58 * 2] = zero_row
        for dy in range(CELL_H):
            row_off = off + ((CELL_Y + dy) * 240 + CELL_X) * 2
            mm[row_off:row_off + CELL_W * 2] = src[dy * CELL_W * 2:(dy + 1) * CELL_W * 2]

    out['mainmenu.sty'] = bytes(mm)
    return out
