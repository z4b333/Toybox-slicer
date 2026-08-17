"""
The 1-bit shootout, as something you can look at.

Numbers rank candidates; they do not tell you whether an artifact is visible
from 30cm. Every page here is drawn at the panel's own 235 dpi, so a viewer at
100% — or a print at 100% — shows the page at its true 51.9 x 86.5 mm. The
zoom sheets are 3x nearest-neighbour, which is the only honest way to show a
dither pattern: any smooth resampling averages the dots back into the grey
they were standing in for.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import io
import os
import zipfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import toybox_slicer as S
import ditherlab as D

DPI = 235
SHEET = (2756, 1949)          # A4 landscape at 235 dpi
W, H = S.TBK_W, S.TBK_H

SHOWN = [
    ("Floyd-Steinberg (current)", D.r_fs),
    ("FS, serpentine", D.r_fs_serpentine),
    ("sharpen + FS", D.r_sharp_fs),
    ("sharpen + serpentine", D.r_serp_sharp),
    ("sharpen + serp + ink protect", D.r_serp_sharp_ink),
    ("Atkinson", D.r_atkinson),
    ("blue noise", D.r_bluenoise),
    ("hard threshold", D.r_threshold),
]

# Interior pages, chosen for what they stress. Page 1 is the volume cover and
# is deliberately NOT here: a painted cover is the one thing on the disc that
# is not typical manga, and judging a manga renderer on it would mislead.
PAGES = {3: "screentone-heavy", 8: "mixed panels + tone",
         30: "heavy blacks + tone", 17: "text and line art"}


def font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "C:\\Windows\\Fonts\\segoeui.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


F_TITLE = font(30)
F_LABEL = font(22)


def source_pages(path):
    z = zipfile.ZipFile(path)
    names = [n for n in sorted(z.namelist())
             if n.lower().endswith((".jpg", ".png", ".webp"))]
    for i, kind in PAGES.items():
        im = Image.open(io.BytesIO(z.read(names[i]))).convert("L")
        yield names[i], kind, S.fit_tbk(im, W, H)


def busiest(ref, want, cw=170, ch=115):
    """
    The most interesting crop of a page, by what we want to look at.

    "tone" finds the flattest mid-grey — where worms and moire show. "text"
    finds the densest fine detail — where a dither eats linework.
    """
    a = np.asarray(ref, dtype=np.float32)
    best, at = -1, (0, 0)
    for y in range(0, H - ch, 40):
        for x in range(0, W - cw, 40):
            win = a[y:y + ch, x:x + cw]
            if want == "tone":
                mid = float(((win > 70) & (win < 200)).mean())
                flat = 1.0 / (1.0 + float(np.abs(np.diff(win, axis=1)).mean()))
                v = mid * flat
            else:
                v = float(np.abs(np.diff(win, axis=1)).mean()) * \
                    float((win < 90).mean() > 0.02)
            if v > best:
                best, at = v, (x, y)
    return at + (cw, ch)


def sheet(title, tiles, tile_w, tile_h, cols=5):
    """One A4 landscape sheet, bilevel throughout."""
    im = Image.new("1", SHEET, 1)
    d = ImageDraw.Draw(im)
    d.text((40, 26), title, font=F_TITLE, fill=0)
    gap_x = max(12, (SHEET[0] - cols * tile_w) // (cols + 1))
    top = 90
    for i, (label, bitmap) in enumerate(tiles):
        col, row = i % cols, i // cols
        x = gap_x + col * (tile_w + gap_x)
        y = top + row * (tile_h + 78)
        d.text((x, y), label, font=F_LABEL, fill=0)
        im.paste(bitmap, (x, y + 34))
        d.rectangle([x - 1, y + 33, x + tile_w, y + 34 + tile_h], outline=0)
    return im


def as_image(mask):
    """A candidate's output as a bilevel PIL image (True = white)."""
    return Image.fromarray(mask).convert("1")


def main(src="real_in.cbz", dest="1-bit rendering.pdf"):
    sheets = []
    for name, kind, page in source_pages(src):
        ref = page
        # The greyscale page leads every sheet: without it you are comparing
        # candidates to each other and not to what the page is meant to be.
        rendered = [("greyscale source (the target)", page.convert("L"))]
        rendered += [(label, as_image(fn(page))) for label, fn in SHOWN]
        sheets.append(sheet(
            "%s — %s — actual size on the panel (51.9 x 86.5 mm at 100%%)"
            % (name, kind), rendered, W, H))
        for want in ("tone", "text"):
            x, y, cw, ch = busiest(ref, want)
            crops = [(label, bm.crop((x, y, x + cw, y + ch))
                      .resize((cw * 3, ch * 3), Image.NEAREST))
                     for label, bm in rendered]
            sheets.append(sheet(
                "%s — %s detail at 3x  (the dots as the panel lays them down)"
                % (name, "screentone" if want == "tone" else "linework"),
                crops, cw * 3, ch * 3))
        print("  %s done" % name)
    sheets[0].save(dest, save_all=True, append_images=sheets[1:],
                   resolution=DPI)
    print("%s — %d sheets, %.1f MB"
          % (dest, len(sheets), os.path.getsize(dest) / 1e6))


if __name__ == "__main__":
    main()
