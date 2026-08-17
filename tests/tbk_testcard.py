# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

#!/usr/bin/env python3
"""
Generate a .tbk bring-up test card for the Sticky.

Nothing on the panel is verified yet — rotation, scan direction, bit order and
the SD bus are all open. A page of comic art cannot tell you which of those is
wrong. These pages can: each one is asymmetric and self-labelled, so a single
glance says what the firmware got wrong.

    python tbk_testcard.py                 # 480x800, 1-bit and 2-bit
    python tbk_testcard.py --bpp 1         # just the 1-bit card

Pages are drawn at exact pixel values and written with no dithering, so what
is in the file is exactly what is drawn here.
"""
import argparse, os
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import toybox_slicer as S

W, H = 480, 800
BLACK, WHITE = 0, 255
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_R = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def font(size, bold=True):
    try:
        return ImageFont.truetype(FONT if bold else FONT_R, size)
    except Exception:
        return ImageFont.load_default()


def blank():
    im = Image.new("L", (W, H), WHITE)
    return im, ImageDraw.Draw(im)


def centre(d, y, text, size, fill=BLACK, bold=True):
    f = font(size, bold)
    w = d.textbbox((0, 0), text, font=f)[2]
    d.text(((W - w) // 2, y), text, font=f, fill=fill)
    return y + size + 4


def footer(d, n, total, note):
    d.rectangle([0, H - 34, W, H], fill=BLACK)
    f = font(15)
    d.text((8, H - 27), "%d/%d" % (n, total), font=f, fill=WHITE)
    w = d.textbbox((0, 0), note, font=f)[2]
    d.text((W - w - 8, H - 27), note, font=f, fill=WHITE)


# ---------------------------------------------------------------- pages


def p_orientation():
    """Rotation and mirroring. Every edge and corner is different."""
    im, d = blank()
    y = centre(d, 26, "TOP", 58)
    # arrow pointing up
    d.polygon([(240, 96), (300, 176), (270, 176), (270, 250), (210, 250),
               (210, 176), (180, 176)], fill=BLACK)
    centre(d, 268, "THIS WAY UP", 26)
    # corner markers, all different
    d.rectangle([8, 8, 68, 68], fill=BLACK)                       # TL solid
    d.rectangle([W - 69, 8, W - 9, 68], outline=BLACK, width=6)   # TR hollow
    d.polygon([(8, H - 110), (68, H - 110), (8, H - 50)], fill=BLACK)  # BL triangle
    d.ellipse([W - 69, H - 110, W - 9, H - 50], fill=BLACK)       # BR circle
    f = font(22)
    d.text((10, H // 2 - 60), "L\nE\nF\nT", font=f, fill=BLACK, spacing=2)
    d.text((W - 30, H // 2 - 60), "R\nI\nG\nH\nT", font=f, fill=BLACK, spacing=2)
    y = 330
    for line in ("Solid square = top left",
                 "Hollow square = top right",
                 "Triangle = bottom left",
                 "Circle = bottom right",
                 "",
                 "Wrong corner? The panel is",
                 "rotated or mirrored.",
                 "Rotation lives in Epd::drawPixel."):
        y = centre(d, y, line, 21, bold=False) if line else y + 12
    footer(d, 1, 7, "orientation")
    return im


def p_polarity():
    """1 = white. If this page is inverted, the bit sense is flipped."""
    im, d = blank()
    centre(d, 20, "POLARITY", 44)
    d.rectangle([40, 90, W - 40, 330], fill=BLACK)
    f = font(34)
    d.text((150, 190), "BLACK", font=f, fill=WHITE)
    d.rectangle([40, 350, W - 40, 590], outline=BLACK, width=3)
    d.text((150, 450), "WHITE", font=f, fill=BLACK)
    y = 620
    for line in ("The top box must be black,",
                 "the bottom box white.",
                 "",
                 "Swapped = bit sense inverted.",
                 "Spec: 1 = white, 0 = black."):
        y = centre(d, y, line, 21, bold=False) if line else y + 10
    footer(d, 2, 7, "1 = white")
    return im


def p_bitorder():
    """
    MSB first. Reversing the bits in a byte is almost a horizontal shift for
    any repeating pattern, so stripes and rulers cannot detect it — they just
    move. A 45-degree diagonal can: one x-step per row means eight consecutive
    rows sit in one byte column, and reversing them turns a straight edge into
    an 8-row sawtooth. Lettering breaks up the same way.
    """
    im, d = blank()
    centre(d, 16, "BIT ORDER", 40)
    centre(d, 62, "diagonals must be straight, not stepped", 17, bold=False)
    a = np.asarray(im).copy()
    for k in range(6):                      # 45 deg: 1 px across per row
        x0 = 30 + k * 76
        for row in range(300):
            x = x0 + row
            if 0 <= x < W:
                a[100 + row, x] = BLACK
                if x + 1 < W:
                    a[100 + row, x + 1] = BLACK
    im = Image.fromarray(a)
    d = ImageDraw.Draw(im)
    d.rectangle([20, 420, W - 20, 500], outline=BLACK, width=2)
    f = font(52)
    d.text((36, 432), "AVWXYZ 4", font=f, fill=BLACK)
    centre(d, 512, "lettering must be clean-edged", 17, bold=False)
    y = 556
    for line in ("A sawtooth on the diagonals, or",
                 "letters shredded into 8 px blocks,",
                 "means the packing is LSB-first.",
                 "",
                 "Spec: MSB first, 8 px per byte,",
                 "60 bytes per row."):
        y = centre(d, y, line, 21, bold=False) if line else y + 10
    footer(d, 3, 7, "MSB first")
    return im


def p_geometry():
    """Stride and lost edges. A wrong row width shears the diagonals."""
    im, d = blank()
    d.rectangle([0, 0, W - 1, H - 1], outline=BLACK, width=1)      # outermost pixels
    d.rectangle([2, 2, W - 3, H - 3], outline=BLACK, width=1)
    d.line([0, 0, W - 1, H - 1], fill=BLACK, width=1)
    d.line([W - 1, 0, 0, H - 1], fill=BLACK, width=1)
    d.line([W // 2, 0, W // 2, H - 1], fill=BLACK, width=1)
    d.line([0, H // 2, W - 1, H // 2], fill=BLACK, width=1)
    d.rectangle([120, 250, 360, 470], fill=WHITE, outline=BLACK, width=2)
    y = centre(d, 262, "GEOMETRY", 32)
    for line in ("Both 1px borders must be",
                 "complete on all four sides.",
                 "Diagonals must be straight",
                 "and meet in the centre.",
                 "",
                 "Sheared = wrong row stride."):
        y = centre(d, y, line, 17, bold=False) if line else y + 6
    footer(d, 4, 7, "480 x 800, stride 60 B")
    return im


def p_grid():
    """Dropped rows/columns, and a look at real panel pixels."""
    im, d = blank()
    a = np.asarray(im).copy()
    a[::16, :] = BLACK
    a[:, ::16] = BLACK
    im = Image.fromarray(a)
    d = ImageDraw.Draw(im)
    d.rectangle([60, 300, W - 60, 500], fill=WHITE, outline=BLACK, width=2)
    y = centre(d, 312, "GRID", 32)
    for line in ("Lines every 16 px, 1 px wide.",
                 "Count 30 across, 50 down.",
                 "",
                 "Missing or doubled lines mean",
                 "rows or columns are being lost."):
        y = centre(d, y, line, 17, bold=False) if line else y + 6
    footer(d, 5, 7, "16 px grid")
    return im


def p_legibility():
    """The real question: how small can lettering be at 235 dpi?"""
    im, d = blank()
    centre(d, 16, "LEGIBILITY", 36)
    centre(d, 58, "smallest readable size decides the cut", 16, bold=False)
    y = 100
    for px in (26, 22, 19, 17, 15, 13, 11, 9, 8, 7):
        f = font(px, bold=False)
        d.text((16, y), "%2dpx  The shell dragon, most formidable" % px, font=f, fill=BLACK)
        y += px + 13
    y += 6
    d.line([10, y, W - 10, y], fill=BLACK)
    y += 10
    for px in (15, 12, 10):
        f = font(px)
        d.text((16, y), "%2dpx bold  HYAAA!! Pardon? I'm afraid not" % px, font=f, fill=BLACK)
        y += px + 13
    centre(d, y + 8, "a page is 51.9 x 86.5 mm on the panel", 15, bold=False)
    footer(d, 6, 7, "235 dpi")
    return im


def p_grey(bpp):
    """4-level ramp. On a 1-bit build this dithers — that is the point."""
    im, d = blank()
    centre(d, 16, "GREY", 40)
    f = font(20)
    labels = ["0  black", "1", "2", "3  white"]
    for i, v in enumerate((0, 85, 170, 255)):
        top = 90 + i * 120
        d.rectangle([40, top, W - 40, top + 110], fill=v, outline=BLACK, width=1)
        d.text((50, top + 44), labels[i], font=f, fill=WHITE if v < 128 else BLACK)
    y = 580
    for line in ("Four flat bands on a 2-bit build.",
                 "On a 1-bit build the middle two",
                 "dither — no 4-level waveform yet.",
                 "",
                 "Ghosting shows up here first."):
        y = centre(d, y, line, 20, bold=False) if line else y + 10
    footer(d, 7, 7, "%d-bit file" % bpp)
    return im


PAGES = [p_orientation, p_polarity, p_bitorder, p_geometry, p_grid, p_legibility]


def build(path, bpp, title):
    w = S.TbkWriter(path, title, width=W, height=H, bpp=bpp, dither="none")
    for fn in PAGES:
        w.add_page(fn())
    w.add_page(p_grey(bpp))
    w.close()
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--outdir", default=".")
    ap.add_argument("--bpp", type=int, choices=[1, 2], action="append")
    ap.add_argument("--png", action="store_true", help="also dump pages as PNG")
    a = ap.parse_args()
    for bpp in (a.bpp or [1, 2]):
        p = os.path.join(a.outdir, "Sticky testcard %d-bit.tbk" % bpp)
        build(p, bpp, "Sticky test card %d-bit" % bpp)
        print("%s  (%d pages, %.2f MB)"
              % (p, len(PAGES) + 1, os.path.getsize(p) / 1e6))
    if a.png:
        for i, fn in enumerate(PAGES + [lambda: p_grey(1)], 1):
            fn().save(os.path.join(a.outdir, "testcard_%d.png" % i))


if __name__ == "__main__":
    main()
