"""Epub artwork: border trimming and wide-picture turning.

Both settings exist to put more of the picture on the glass, so both are
checked by MEASURING the panel area the picture ends up covering — not by
trusting that the code ran.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import os, io, zipfile, shutil, glob
import numpy as np
from PIL import Image, ImageDraw
import toybox_slicer as S

OUT = "arttest_out"
SRC = "arttest_src"
shutil.rmtree(OUT, ignore_errors=True)
shutil.rmtree(SRC, ignore_errors=True)
os.makedirs(SRC)


def drawing(w, h, border=0, bg=255, ink=40):
    """
    A picture with a flat border of `border` px around real content.

    The content reaches the edge of the content area on every side, so a
    picture built with border=0 has nothing to trim — otherwise "clean" would
    quietly mean "clean apart from the flat field I drew round it", and the
    no-op check below would be testing nothing.
    """
    im = Image.new("L", (w, h), bg)
    d = ImageDraw.Draw(im)
    cw, ch = w - 2 * border, h - 2 * border
    rng = np.random.RandomState(7)
    for i in range(14):
        y = border + int(ch * (i + 0.5) / 14.0)
        d.line([(border, y), (border + cw - 1, y)], fill=ink, width=5)
    for i in range(10):
        x = border + int(cw * (i + 0.5) / 10.0)
        d.line([(x, border), (x, border + ch - 1)], fill=int(rng.randint(60, 190)),
               width=4)
    d.ellipse([border + 6, border + 6, border + cw // 4, border + ch // 4], fill=ink)
    return im


PLATES = {
    "tall_bordered.png": drawing(900, 1400, border=140),      # 16% border
    "black_bordered.png": drawing(900, 1400, border=120, bg=0, ink=250),
    "wide.png": drawing(2000, 900, border=0),                 # 2.2:1
    "square_clean.png": drawing(1000, 1000, border=0),
}

# The book opens on a cover, because real ones do — and the first picture in
# reading order is never trimmed, so a fixture without one would put
# tall_bordered.png in that position and quietly measure the exception
# instead of the rule. Same border as tall_bordered.png on purpose: the only
# difference between the two is where they sit in the book, which is what
# makes the cover assertions below mean anything.
COVER = "cover.png"
COVER_IM = drawing(900, 1400, border=140)


def make_epub(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/book.opf" '
                   'media-type="application/oebps-package+xml"/></rootfiles>'
                   '</container>')
        items, refs = [], []
        for i, name in enumerate([COVER] + list(PLATES), 1):
            items.append('<item id="i%d" href="Images/%s" media-type="image/png"/>'
                         % (i, name))
        items.append('<item id="c1" href="ch1.xhtml" '
                     'media-type="application/xhtml+xml"/>')
        refs.append('<itemref idref="c1"/>')
        z.writestr("OEBPS/book.opf",
                   '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
                   'version="3.0" unique-identifier="id"><metadata '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   '<dc:title>Plates</dc:title><dc:identifier id="id">x</dc:identifier>'
                   '</metadata><manifest>%s</manifest><spine>%s</spine></package>'
                   % ("".join(items), "".join(refs)))
        body = "".join('<p>text</p><img src="Images/%s" alt="%s"/>' % (n, n)
                       for n in [COVER] + list(PLATES))
        z.writestr("OEBPS/ch1.xhtml",
                   '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
                   '<head><title>Plates</title></head><body>%s</body></html>' % body)
        for name, im in [(COVER, COVER_IM)] + list(PLATES.items()):
            buf = io.BytesIO()
            im.save(buf, "PNG")
            z.writestr("OEBPS/Images/%s" % name, buf.getvalue())


make_epub(os.path.join(SRC, "Plates.epub"))


def art_of(book, name):
    """The prepared 480x800 bitmap the reader would blit, as an array."""
    with zipfile.ZipFile(book) as z:
        raw = z.read("toybox/OEBPS/Images/%s.tbi" % os.path.splitext(name)[0])
    assert len(raw) == S.TBI_HEADER + S.TBI_BYTES, len(raw)
    bits = np.unpackbits(np.frombuffer(raw[8:], dtype=np.uint8))
    return bits.reshape(S.TBK_H, S.TBK_W)


def used(page):
    """Fraction of the panel that is not the blank surround."""
    rows = np.where((page != page[0, 0]).any(axis=1))[0]
    cols = np.where((page != page[0, 0]).any(axis=0))[0]
    if not len(rows) or not len(cols):
        return 0.0
    return ((rows[-1] - rows[0] + 1) * (cols[-1] - cols[0] + 1)
            / float(S.TBK_W * S.TBK_H))


def run(tag, **extra):
    out = os.path.join(OUT, tag)
    o = dict(S.DEFAULTS)
    o.update(mode="epub", redo=True)
    o.update(extra)
    S.run_epubs(SRC, out, o, log=lambda *_a: None)
    return glob.glob(os.path.join(out, "*.epub"))[0]


plain = run("plain", art_trim=False, art_turn=False)
trimmed = run("trim", art_trim=True, art_turn=False)
both = run("both", art_trim=True, art_turn=True)

print("panel area used, before -> after")
for name in PLATES:
    a, b, c = (used(art_of(plain, name)), used(art_of(trimmed, name)),
               used(art_of(both, name)))
    print("  %-20s %5.1f%%  trim %5.1f%%  trim+turn %5.1f%%"
          % (name, a * 100, b * 100, c * 100))

# 1. how big the ART is drawn, which is the point of trimming.
#
# Panel-area-used is the wrong measure for a border that is not the same
# colour as the surround: a black-bordered plate already "covers" the glass,
# with a quarter of that coverage being dead frame. What matters is the scale
# the picture is drawn at, and cropping can only ever raise it.
def art_scale(name):
    im = PLATES[name]
    cut = S.trim_border(im)
    fit = lambda i: min(S.TBK_W / float(i.width), S.TBK_H / float(i.height))
    return fit(cut) / fit(im)


print("\nhow much bigger the art is drawn after trimming")
for name in PLATES:
    print("  %-20s %.2fx" % (name, art_scale(name)))
for name in ("tall_bordered.png", "black_bordered.png"):
    assert art_scale(name) > 1.15, "%s gained nothing from trimming" % name
for name in PLATES:
    assert art_scale(name) >= 1.0, "%s got SMALLER from trimming" % name

# a white border also shows up as panel area, because it is indistinguishable
# from the surround once fitted
a, b = used(art_of(plain, "tall_bordered.png")), used(art_of(trimmed, "tall_bordered.png"))
print("white-bordered plate covers %+.0f%% more panel" % (100 * (b / a - 1)))
assert b > a * 1.10

# 1b. THE COVER IS THE EXCEPTION. Same border as tall_bordered.png, same
# book, one position earlier — and it comes out whole, because on a cover the
# flat band is the design rather than dead space.
assert np.array_equal(art_of(trimmed, COVER), art_of(plain, COVER)), \
    "the cover was trimmed"
assert not np.array_equal(art_of(trimmed, COVER),
                          art_of(trimmed, "tall_bordered.png")), \
    "cover and plate came out identical, so this proves nothing about the rule"
print("cover left whole while the same plate later in the book is trimmed: yes")

# 2. a clean picture is left exactly as it was — no silent re-crop
for name in ("square_clean.png", "wide.png"):
    assert np.array_equal(art_of(plain, name), art_of(trimmed, name)), name
print("clean pictures untouched by trimming: yes")

# 3. a wide picture turned sideways covers far more glass
a, c = used(art_of(plain, "wide.png")), used(art_of(both, "wide.png"))
print("wide.png upright %.1f%% -> turned %.1f%% (%.1fx)" % (a * 100, c * 100, c / a))
assert c > a * 2.0, "turning a 2.2:1 picture should more than double its area"

# 4. and a portrait picture is NEVER turned
assert np.array_equal(art_of(trimmed, "tall_bordered.png"),
                      art_of(both, "tall_bordered.png"))
print("portrait pictures never turned: yes")

# 5. the book is still a valid epub, text untouched, nothing but toybox/ added
with zipfile.ZipFile(both) as z, zipfile.ZipFile(os.path.join(SRC, "Plates.epub")) as o:
    new = [n for n in z.namelist() if n not in o.namelist()]
    assert all(n.startswith("toybox/") for n in new), new
    assert z.namelist()[0] == "mimetype"
    assert z.read("OEBPS/ch1.xhtml") == o.read("OEBPS/ch1.xhtml"), "text was edited"
print("only toybox/ entries added, text byte-identical: yes")

# 6. trim_border refuses the cases that would ruin a picture
flat = Image.new("L", (400, 400), 128)
assert S.trim_border(flat) is flat, "a flat picture was cropped"
rule = Image.new("L", (600, 8), 255)
ImageDraw.Draw(rule).line([(0, 4), (599, 4)], fill=0, width=2)
assert S.trim_border(rule).height >= 2
print("flat picture and a hairline rule survive: yes")

print("\nEPUB ARTWORK CHECKS PASSED")
