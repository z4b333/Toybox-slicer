"""
Build the sample folders every other script in tests/ reads.

The checks in here assert things about real conversions -- gutter cuts,
dither bytes, epub artwork, cover sidecars -- so they need something to
convert. Rather than commit a few hundred megabytes of somebody's manga,
this draws its own: synthetic but the right SHAPE, which is all the tests
care about. Webtoon slices are long and narrow with blank gutters between
panels; page scans are 1400x2000 with a generous scanner margin, a spread,
screentone and small lettering; the epub carries an SVG the device cannot
read, so the "could not prepare" path is exercised too.

    python tests/make_fixtures.py

Everything lands one level up, beside the app, which is where the tests
chdir to. Safe to re-run: it rebuilds from scratch.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import io
import os
import shutil
import zipfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]


def font(size):
    for p in FONTS:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def tone(draw, box, seed, density=0.5):
    """Screentone: the thing naive thresholding destroys, so it must be here."""
    x0, y0, x1, y1 = box
    rng = np.random.RandomState(seed)
    step = 6
    for y in range(y0, y1, step):
        for x in range(x0, x1, step):
            if rng.random() < density:
                draw.ellipse((x, y, x + 3, y + 3), fill=90)


# ---------------------------------------------------------------------------
# manga_src -- page scans, plus a .cbz of the same pages
# ---------------------------------------------------------------------------

def manga_page(n, spread=False, margin=90):
    w, h = (2800, 2000) if spread else (1400, 2000)
    im = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(im)
    rng = np.random.RandomState(n)
    # art sits inside a generous scanner border -- that border is what the
    # margin trim is supposed to find and remove
    ax0, ay0, ax1, ay1 = margin, margin, w - margin, h - margin
    d.rectangle((ax0, ay0, ax1, ay1), outline=0, width=4)
    rows = 3
    for r in range(rows):
        py0 = ay0 + 20 + r * (ay1 - ay0 - 40) // rows
        py1 = py0 + (ay1 - ay0 - 40) // rows - 24
        cols = 1 if r == 1 else 2
        for c in range(cols):
            px0 = ax0 + 20 + c * (ax1 - ax0 - 40) // cols
            px1 = px0 + (ax1 - ax0 - 40) // cols - 24
            d.rectangle((px0, py0, px1, py1), outline=0, width=3)
            if (r + c) % 2 == 0:
                tone(d, (px0 + 8, py0 + 8, px1 - 8, py1 - 8),
                     n * 10 + r * 3 + c, 0.35 + 0.3 * rng.random())
            else:
                d.ellipse((px0 + 60, py0 + 40, px0 + 260, py0 + 240),
                          outline=0, width=5)
                # SOLID INK, and it has to be here: "keep solid ink solid"
                # is a claim about filled black areas and thick strokes,
                # which a page of outlines and screentone cannot test.
                d.ellipse((px0 + 300, py0 + 60, px0 + 430, py0 + 190), fill=0)
                d.polygon([(px0 + 90, py1 - 190), (px0 + 250, py1 - 250),
                           (px0 + 330, py1 - 140), (px0 + 140, py1 - 110)],
                          fill=0)
                d.line((px0 + 40, py0 + 300, px1 - 40, py0 + 340),
                       fill=0, width=14)
            # small lettering: the hardest thing to keep legible at 480px
            d.text((px0 + 18, py1 - 62), "page %03d  panel %d%d" % (n, r, c),
                   fill=0, font=font(26))
    return im


def build_manga():
    shutil.rmtree("manga_src", ignore_errors=True)
    os.makedirs("manga_src", exist_ok=True)
    pages = []
    for i in range(1, 9):
        im = manga_page(i, spread=(i == 5))
        im.save("manga_src/%03d.png" % i)
        pages.append(("%03d.png" % i, im))
    with zipfile.ZipFile("manga_src/Volume 01.cbz", "w",
                         zipfile.ZIP_DEFLATED) as z:
        for name, im in pages:
            buf = io.BytesIO()
            im.save(buf, "PNG")
            z.writestr(name, buf.getvalue())
    print("manga_src: 8 pages (one spread) + Volume 01.cbz")


# ---------------------------------------------------------------------------
# src -- webtoon: one long strip per chapter, cut into slices
# ---------------------------------------------------------------------------

def webtoon_strip(chapter, panels=14, width=720):
    """A tall strip: panels separated by blank gutters, which is exactly what
    the smart cutter is meant to snap to."""
    rng = np.random.RandomState(chapter)
    blocks = []
    for i in range(panels):
        ph = int(700 + rng.random() * 900)
        blocks.append(ph)
    gutter = 70
    total = sum(blocks) + gutter * (len(blocks) + 1)
    im = Image.new("L", (width, total), 255)
    d = ImageDraw.Draw(im)
    y = gutter
    for i, ph in enumerate(blocks):
        d.rectangle((30, y, width - 30, y + ph), outline=0, width=3)
        if i % 3 == 0:
            tone(d, (40, y + 10, width - 40, y + ph - 10), chapter * 7 + i, 0.4)
        else:
            d.ellipse((90, y + 60, 360, y + 330), outline=0, width=5)
        # a caption block: two lines that must not be split between pages
        d.text((46, y + ph - 96), "Chapter %d, panel %d" % (chapter, i + 1),
               fill=0, font=font(30))
        d.text((46, y + ph - 56), "second line of the same caption",
               fill=0, font=font(30))
        y += ph + gutter
    return im


def build_webtoon():
    shutil.rmtree("src", ignore_errors=True)
    os.makedirs("src", exist_ok=True)
    for ch in (1, 2, 3, 4, 5, 10, 97):
        strip = webtoon_strip(ch)
        # sliced the way a real download arrives: fixed-height pieces that
        # ignore where the panels actually end
        slice_h = 1829
        with zipfile.ZipFile("src/Episode %03d.cbz" % ch, "w",
                             zipfile.ZIP_DEFLATED) as z:
            n = 0
            for top in range(0, strip.height, slice_h):
                piece = strip.crop((0, top, strip.width,
                                    min(top + slice_h, strip.height)))
                if piece.height < 20:
                    continue
                n += 1
                buf = io.BytesIO()
                piece.convert("RGB").save(buf, "JPEG", quality=88)
                z.writestr("%03d.jpg" % n, buf.getvalue())
    print("src: 7 webtoon chapters, 720px slices")


# ---------------------------------------------------------------------------
# edtest -- pictures for the editor and the wallpaper tab
# ---------------------------------------------------------------------------

def build_edtest():
    shutil.rmtree("edtest", ignore_errors=True)
    os.makedirs("edtest/in", exist_ok=True)
    os.makedirs("edtest/out", exist_ok=True)
    for i in (1, 2, 3):
        im = manga_page(i * 3)
        # give each a different overall tone so the editor's brightness,
        # contrast and gamma checks have something to move
        im = im.point(lambda v, k=i: max(0, min(255, int(v * (0.7 + 0.15 * k)))))
        im.save("edtest/in/pic%d.png" % i)
    print("edtest/in: 3 pictures")


# ---------------------------------------------------------------------------
# epub_src and arttest_src -- real epubs, one with an unreadable SVG
# ---------------------------------------------------------------------------

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf"
    media-type="application/oebps-package+xml"/></rootfiles>
</container>"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="id">urn:uuid:%(uuid)s</dc:identifier>
    <dc:title>%(title)s</dc:title>
    <dc:language>en</dc:language>
    <meta name="cover" content="cover"/>
  </metadata>
  <manifest>
    <item id="cover" href="img/cover.png" media-type="image/png"
          properties="cover-image"/>
%(items)s
  </manifest>
  <spine>
%(spine)s
  </spine>
</package>"""

CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>%(title)s</title></head>
<body>
<h1>%(title)s</h1>
<p>%(text)s</p>
%(imgs)s
<p>The paragraph after the picture, so a bookmark has something to land on.</p>
</body></html>"""


def picture(w, h, label, seed):
    im = Image.new("L", (w, h), 245)
    d = ImageDraw.Draw(im)
    rng = np.random.RandomState(seed)
    # A "rule" strip is only 60px tall, so every span here is clamped rather
    # than assumed -- randint(60, 30) is a crash, not a small circle.
    for _ in range(9):
        x0 = rng.randint(0, max(1, w // 2))
        y0 = rng.randint(0, max(1, h // 2))
        dw = rng.randint(20, max(21, w // 2))
        dh = rng.randint(20, max(21, h // 2))
        d.ellipse((x0, y0, x0 + dw, y0 + dh), outline=0, width=4)
    tone(d, (10, 10, max(11, w - 10), max(11, h - 10)), seed, 0.25)
    d.text((20, max(2, h - 60)), label, fill=0, font=font(min(34, max(10, h // 3))))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def build_epub(path, title, plates=False):
    """plates=True makes every picture WIDE, which is the case the artwork
    turn-sideways option exists for."""
    imgs = {"img/cover.png": picture(900, 1400, "cover", 1)}
    names = []
    for i, (w, h) in enumerate([(2200, 1400), (900, 1400), (2000, 1200)]
                               if plates else
                               [(900, 1400), (1600, 900), (900, 1400)], 1):
        n = "img/a%d.png" % i
        imgs[n] = picture(w, h, "plate %d" % i, i + 10)
        names.append(n)
    imgs["img/rule.png"] = picture(600, 60, "rule", 99)
    names.append("img/rule.png")

    items, spine, chapters = [], [], []
    for c in (1, 2):
        cn = "ch%d.xhtml" % c
        body = "\n".join('<p><img src="%s" alt=""/></p>' % n
                         for n in (names[:2] if c == 1 else names[2:]))
        if c == 2:
            body += '\n<p><img src="img/vector.svg" alt=""/></p>'
        chapters.append((cn, CHAPTER % {
            "title": "Chapter %d" % c,
            "text": "Body text that must not change by one character, because "
                    "reading positions are counted in visible codepoints. " * 3,
            "imgs": body}))
        items.append('    <item id="%s" href="%s" '
                     'media-type="application/xhtml+xml"/>' % (cn[:-6], cn))
        spine.append('    <itemref idref="%s"/>' % cn[:-6])
    for i, n in enumerate(names, 1):
        items.append('    <item id="i%d" href="%s" media-type="image/png"/>'
                     % (i, n))
    items.append('    <item id="svg" href="img/vector.svg" '
                 'media-type="image/svg+xml"/>')

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        # mimetype MUST be first and stored -- the tests assert this survives
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER, zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", OPF % {
            "uuid": "0000-%04d" % (abs(hash(title)) % 10000), "title": title,
            "items": "\n".join(items), "spine": "\n".join(spine)},
            zipfile.ZIP_DEFLATED)
        for cn, xml in chapters:
            z.writestr("OEBPS/" + cn, xml, zipfile.ZIP_DEFLATED)
        for n, data in imgs.items():
            z.writestr("OEBPS/" + n, data, zipfile.ZIP_DEFLATED)
        # the device has no vector renderer and never will: this is here so
        # the "could not prepare" path is exercised on every run
        z.writestr("OEBPS/img/vector.svg",
                   '<svg xmlns="http://www.w3.org/2000/svg" width="400" '
                   'height="400"><circle cx="200" cy="200" r="150"/></svg>',
                   zipfile.ZIP_DEFLATED)


# ---------------------------------------------------------------------------
# real_in.cbz -- one chapter of scan-shaped pages, at scan resolution
# ---------------------------------------------------------------------------

def build_real():
    """`rendertest.py` measures dither quality on a page from here, so this
    wants scan proportions (1067x1600) and real tonal range rather than the
    flat panels the other fixtures use."""
    from PIL import ImageFilter
    with zipfile.ZipFile("real_in.cbz", "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(1, 57):
            im = manga_page(i).resize((1067, 1600), Image.LANCZOS)
            # LARGE FLAT GREYS. This is where Floyd-Steinberg's directional
            # bias shows up as faint diagonal worms, and it is the whole
            # thing serpentine is measured against -- a page of outlines and
            # dot screentone has no flat area for a worm to form in, and the
            # 29x improvement collapses to about 2x.
            dd = ImageDraw.Draw(im)
            for k, (bx, by, bw, bh, lv) in enumerate((
                    (60, 120, 940, 300, 150), (60, 620, 460, 380, 118),
                    (560, 620, 440, 380, 186), (60, 1120, 940, 340, 134))):
                dd.rectangle((bx, by, bx + bw, by + bh), fill=lv)
            # SCANNED ink, not drawn ink. Drawn strokes are pure 0 with hard
            # edges, which every rendering option preserves perfectly -- the
            # "keep solid ink solid" and "sharpen lines" measurements both
            # saturate at 100% and stop discriminating. A real scan gives its
            # ink soft edges and a floor nearer 30 than 0, so there is
            # headroom for one option to beat another. Blur first, then lift
            # the floor, in that order: lifting first would just be washed
            # back out by the blur.
            im = im.filter(ImageFilter.GaussianBlur(1.1))
            im = im.point(lambda v: int(28 + v * (255 - 28) / 255.0))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=90)
            z.writestr("%03d.jpg" % i, buf.getvalue())
    print("real_in.cbz: 56 scan-shaped pages")


def build_epubs():
    shutil.rmtree("epub_src", ignore_errors=True)
    shutil.rmtree("arttest_src", ignore_errors=True)
    build_epub("epub_src/An Illustrated Book.epub", "An Illustrated Book")
    build_epub("arttest_src/Plates.epub", "Plates", plates=True)
    print("epub_src + arttest_src: 2 epubs (5 pictures each, one an SVG)")


if __name__ == "__main__":
    build_manga()
    build_webtoon()
    build_edtest()
    build_real()
    build_epubs()
    print("\nFixtures built. Now run any of the checks, e.g.:\n"
          "    python tests/tbispec.py\n"
          "    python tests/convtest.py")
