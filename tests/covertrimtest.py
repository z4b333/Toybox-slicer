#!/usr/bin/env python3
"""
The cover is not trimmed. Everything after it still is.

    python tests/covertrimtest.py

Border trimming earns its keep on interior plates -- a scan margin or a flat
field is dead space on a 480x800 panel. On a cover it is the opposite: the
band the title sits in IS the design, and cropping to the ink rescales the
whole picture so the book stops looking like its own cover.

The check has to be two-sided. "The cover came out untrimmed" passes trivially
if trimming stopped working everywhere, so this also asserts that a later
plate with the same border still gets trimmed, and that the cover would have
come out different had the rule not been there.

Leaves the book it builds in covertrim_src/, because tests/webbooktest.js
converts it through the browser as well -- the two must agree about which
picture is the cover, not just about pixels.
"""
import os
import io
import shutil
import sys
import zipfile

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import toybox_slicer as ts        # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "covertrim_src")
BOOK = os.path.join(OUT, "Bordered Cover.epub")


def plate(w, h, border, label, seed):
    """A picture with a flat border of `border` px all round."""
    rng = np.random.default_rng(seed)
    a = np.full((h, w), 24, dtype=np.uint8)          # a plate bled to near-black
    inner = rng.integers(40, 240, (h - 2 * border, w - 2 * border), dtype=np.uint8)
    a[border:h - border, border:w - border] = inner
    im = Image.fromarray(a)
    ImageDraw.Draw(im).text((border + 8, border + 8), label, fill=255)
    return im


def build():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT, exist_ok=True)
    pics = {
        # 1200x1800 with a fat flat border, the shape of a real cover.
        "OEBPS/img/cover.jpg": plate(1200, 1800, 140, "COVER", 1),
        # The same border on an interior plate, so the only difference between
        # them is position in the book.
        "OEBPS/img/plate1.jpg": plate(1200, 1800, 140, "PLATE ONE", 2),
        "OEBPS/img/plate2.jpg": plate(900, 1200, 90, "PLATE TWO", 3),
    }
    with zipfile.ZipFile(BOOK, "w") as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/book.opf" '
                   'media-type="application/oebps-package+xml"/></rootfiles>'
                   '</container>')
        z.writestr("OEBPS/book.opf",
                   '<?xml version="1.0"?><package version="3.0" '
                   'xmlns="http://www.idpf.org/2007/opf"><metadata/>'
                   '<manifest>'
                   '<item id="c" href="img/cover.jpg" media-type="image/jpeg" '
                   'properties="cover-image"/>'
                   '<item id="p1" href="img/plate1.jpg" media-type="image/jpeg"/>'
                   '<item id="p2" href="img/plate2.jpg" media-type="image/jpeg"/>'
                   '<item id="d1" href="p1.xhtml" media-type="application/xhtml+xml"/>'
                   '<item id="d2" href="p2.xhtml" media-type="application/xhtml+xml"/>'
                   '<item id="d3" href="p3.xhtml" media-type="application/xhtml+xml"/>'
                   '</manifest>'
                   '<spine><itemref idref="d1"/><itemref idref="d2"/>'
                   '<itemref idref="d3"/></spine></package>')
        for n, doc in (("p1", "cover"), ("p2", "plate1"), ("p3", "plate2")):
            z.writestr("OEBPS/%s.xhtml" % n,
                       '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
                       '<body><img src="img/%s.jpg"/></body></html>' % doc)
        for name, im in pics.items():
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=92)
            z.writestr(name, buf.getvalue())
    return pics


def tbi_of(path, entry):
    with zipfile.ZipFile(path) as z:
        return z.read(ts.art_entry_name(entry))


def source(entry):
    """
    The picture as the converter sees it — decoded back out of the epub.

    Not the PIL object that was saved into it: that one never went through
    JPEG, so every pixel is a little different and every comparison below
    would fail for a reason that has nothing to do with trimming.
    """
    with zipfile.ZipFile(BOOK) as z:
        im = Image.open(io.BytesIO(z.read(entry)))
        im.load()
        return im


def main():
    build()
    print("built %s" % BOOK)

    dest = os.path.join(OUT, "out.epub")
    got, bad, total = ts.add_epub_art(
        BOOK, dest,
        {"art_trim": True, "art_turn": True, "art_dither": "fs",
         "art_stretch": False},
        log=lambda *a: None)
    assert (got, bad, total) == (3, 0, 3), (got, bad, total)
    print("prepared %d picture(s)" % got)

    fails = 0

    def check(name, ok, detail=""):
        nonlocal fails
        if ok:
            print("  ok    %s" % name)
        else:
            fails += 1
            print("  FAIL  %s%s" % (name, "  — " + detail if detail else ""))

    # 1. The cover is exactly what it would be with trimming switched off.
    cover_src = source("OEBPS/img/cover.jpg")
    untrimmed = ts.make_tbi(cover_src, fit=True, dither="fs")
    trimmed = ts.make_tbi(ts.trim_border(cover_src), fit=True, dither="fs")
    got_cover = tbi_of(dest, "OEBPS/img/cover.jpg")
    check("cover is not trimmed", got_cover == untrimmed)

    # 2. ...and the rule is doing something: trimming it WOULD have differed.
    #    Without this the check above passes on a broken trim_border.
    diff = sum(1 for a, b in zip(untrimmed, trimmed) if a != b)
    check("the rule changes the cover", got_cover != trimmed,
          "trimmed and untrimmed renders are identical, so this proves nothing")
    print("        (%d of %d bytes differ between the two renders)"
          % (diff, len(untrimmed)))

    # 3. The very next plate, same border, IS still trimmed.
    p1 = source("OEBPS/img/plate1.jpg")
    check("plate 1 is still trimmed",
          tbi_of(dest, "OEBPS/img/plate1.jpg")
          == ts.make_tbi(ts.trim_border(p1), fit=True, dither="fs"))
    p2 = source("OEBPS/img/plate2.jpg")
    check("plate 2 is still trimmed",
          tbi_of(dest, "OEBPS/img/plate2.jpg")
          == ts.make_tbi(ts.trim_border(p2), fit=True, dither="fs"))

    # 4. trim_border really does bite on this border, or 3 proves nothing.
    check("trim_border bites on this border", ts.trim_border(p1) is not p1)

    # 5. Turning trimming off entirely leaves the cover where it was.
    dest2 = os.path.join(OUT, "out_notrim.epub")
    ts.add_epub_art(BOOK, dest2,
                    {"art_trim": False, "art_turn": True, "art_dither": "fs",
                     "art_stretch": False}, log=lambda *a: None)
    check("art_trim=off gives the same cover",
          tbi_of(dest2, "OEBPS/img/cover.jpg") == got_cover)
    check("art_trim=off changes the plates",
          tbi_of(dest2, "OEBPS/img/plate1.jpg")
          != tbi_of(dest, "OEBPS/img/plate1.jpg"))

    # 6. The declared cover is found, and here it agrees with page one.
    check("OPF cover is read", ts.epub_declared_cover(BOOK) == "OEBPS/img/cover.jpg",
          repr(ts.epub_declared_cover(BOOK)))

    print("\nCOVER TRIM CHECKS %s" % ("PASSED" if not fails else "FAILED"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
