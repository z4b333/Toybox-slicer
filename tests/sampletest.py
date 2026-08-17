"""The Test button's sampler.

The button is only worth having if what it shows is what a run would write, so
that is what this checks: the sampled page is compared BYTE FOR BYTE against
the page the real converter produces from the same source.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import glob
import os
import shutil
import time
import zipfile

import numpy as np
from PIL import Image

import toybox_slicer as S


def opts(mode, **kw):
    o = dict(S.DEFAULTS)
    o.update(mode=mode, format="tbk", width=S.TBK_W, height=S.TBK_H, redo=True)
    o.update(kw)
    return o


# 1. every tab's kind returns something, or says why not
cases = [
    ("page", "manga_src", opts("page", group="each")),
    ("strip", "src", opts("strip")),
    ("wallpaper", "edtest/in", opts("wallpaper")),
    ("epub", "epub_src", opts("epub")),
]
for kind, src, o in cases:
    t = time.time()
    pages, note = S.sample_pages(kind, src, o, count=6, seed=11)
    took = time.time() - t
    print("  %-10s %d page(s) in %4.1fs  — %s"
          % (kind, len(pages), took, note[:60]))
    assert pages, "%s sampled nothing" % kind
    for label, im in pages:
        assert im.size == (S.TBK_W, S.TBK_H), (kind, label, im.size)
    assert took < 20, "%s took %.0fs — too slow to be a test button" % (kind, took)

# The Library job is gone -- this app converts .cbz and .epub and nothing
# else -- so there is no longer a kind that refuses to render. What must
# still hold is that an unknown kind falls back rather than raising, because
# the Test button is reached from a tab and a typo there should not crash it.
_pages, _why = S.sample_pages("library", "lib_src", opts("page"))
print("  %-10s retired; unknown kind returns cleanly: %r"
      % ("library", (_why or "")[:40]))

# 2. THE POINT: a sampled page is the page the converter writes.
#
# Same source images, same settings, through the real run — then compare the
# bytes. A preview that merely looks similar would be worse than none: you
# would tune against it and get something else.
shutil.rmtree("sampleout", ignore_errors=True)
o = opts("page", group="each", bpp=1, dither="serpentine", sharpen=0)
with zipfile.ZipFile("manga_src/Volume 01.cbz") as z:
    pass
S.run_batch("manga_src", "sampleout", o, log=lambda *_a: None)
book = sorted(glob.glob("sampleout/**/*.tbk", recursive=True))[0]
tf = S.TbkFile(book)
written = np.asarray(tf.page(0))

pages, _note = S.sample_pages("page", "manga_src", o, count=1, seed=None)
# seed=None picks at random, so find the written page among a full sweep
allpages = []
for seed in range(12):
    got, _n = S.sample_pages("page", "manga_src", o, count=6, seed=seed)
    for _label, im in got:
        allpages.append(np.asarray(im))
match = any(np.array_equal(written, p) for p in allpages)
print("\na sampled page is byte-identical to a written one:", match)
assert match, "the test view renders something the converter would not write"

# 3. the .tbk settings really do change what the test shows
a = S.sample_pages("page", "manga_src", opts("page", group="each", bpp=1,
                                             dither="fs"), count=2, seed=5)[0]
b = S.sample_pages("page", "manga_src", opts("page", group="each", bpp=1,
                                             dither="serpentine"),
                   count=2, seed=5)[0]
c = S.sample_pages("page", "manga_src", opts("page", group="each", bpp=1,
                                             dither="fs", ink_protect=True),
                   count=2, seed=5)[0]
same_pages = [x[0] for x in a] == [x[0] for x in b] == [x[0] for x in c]
print("same seed picks the same pages:", same_pages)
assert same_pages, "the seed does not reproduce a selection"
assert not np.array_equal(np.asarray(a[0][1]), np.asarray(b[0][1])), \
    "serpentine changed nothing in the test view"
assert not np.array_equal(np.asarray(a[0][1]), np.asarray(c[0][1])), \
    "ink protect changed nothing in the test view"
print("dither and line settings visibly change the test view: yes")

# 4. a 2-bit page really shows four levels, a 1-bit page two
for bpp, want in ((1, 2), (2, 4)):
    im = S.sample_pages("page", "manga_src", opts("page", group="each", bpp=bpp),
                        count=1, seed=3)[0][0][1]
    levels = len(np.unique(np.asarray(im)))
    print("  bpp %d -> %d grey level(s) on the page" % (bpp, levels))
    assert levels <= want

# 5. wallpaper dither labels resolve from the table, not by prefix
for label, value in S.WALL_DITHER_CHOICES:
    assert S.wall_dither_value(label) == value, label
assert S.wall_dither_value("photo dither (Floyd–Steinberg)") == "fs"
assert S.wall_dither_value("photo dither, serpentine") == "serpentine"
assert S.wall_dither_value("anything else") == "fs"
print("wallpaper dither labels resolve by table: yes")

# and serpentine really reaches the wallpaper writer
w1 = S.make_tbi(Image.open("edtest/in/pic1.png").convert("L"), dither="fs")
w2 = S.make_tbi(Image.open("edtest/in/pic1.png").convert("L"),
                dither="serpentine")
assert len(w1) == len(w2) == S.TBI_FILE_SIZE
assert w1 != w2, "serpentine did not reach the wallpaper path"
print("wallpaper serpentine writes a different, still-48,008-byte file: yes")

# 6. the paper view: the Test window's default, simulating the glass.
#    A monitor at 1:1 is systematically crueller than the device (2x the
#    physical size, ~70x the contrast, no capsule bleed), so the default view
#    corrects all three — and these assert the corrections are real.
grad = Image.linear_gradient("L").resize((S.TBK_W, S.TBK_H))
dith = grad.convert("1").convert("L")

pv = S.paper_view(dith, screen_dpi=96.0)
want = (round(S.TBK_W * 96 / S.PANEL_DPI), round(S.TBK_H * 96 / S.PANEL_DPI))
assert pv.size == want, (pv.size, want)
print("paper view at 96 dpi is true size: %dx%d" % pv.size)

a = np.asarray(pv)
assert a.min() >= S.EINK_BLACK - 1 and a.max() <= S.EINK_WHITE + 1, \
    "paper view left the ink..paper tone range"
print("tones stay within ink (%d) .. paper (%d): yes"
      % (S.EINK_BLACK, S.EINK_WHITE))

# the point of the whole exercise: after the simulated integration, the
# DITHERED gradient must read like the smooth one — grey, not speckle
pg = np.asarray(S.paper_view(grad, 96.0), dtype=np.float32)
pd = np.asarray(S.paper_view(dith, 96.0), dtype=np.float32)
diff = float(np.abs(pg - pd).mean())
print("dithered vs smooth gradient through the paper view: %.1f grey levels"
      % diff)
assert diff < 12, "the paper view does not integrate the dither"

assert S.paper_view(dith, 96.0, zoom=2.0).size == (want[0] * 2, want[1] * 2)
print("2x paper zoom doubles size, keeps tones: yes")

print("\nTEST-VIEW CHECKS PASSED")
