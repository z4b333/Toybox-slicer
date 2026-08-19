"""The three rendering settings, as they ship.

The lab (ditherlab.py) proved these ideas on bare arrays. This checks the same
claims against the APP's own path — TbkWriter, opts, the label table — because
an idea that works in a lab and is wired up wrong ships as nothing.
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
import glob

import numpy as np
from PIL import Image

import toybox_slicer as S

OUT = "rendertest_out"
shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT)


def real_page(i=3):
    with zipfile.ZipFile("real_in.cbz") as z:
        names = [n for n in sorted(z.namelist())
                 if n.lower().endswith((".jpg", ".png"))]
        im = Image.open(io.BytesIO(z.read(names[i]))).convert("L")
    return S.fit_tbk(im, S.TBK_W, S.TBK_H)


PAGE = real_page()
REF = np.asarray(PAGE)


def write(name, **kw):
    dest = os.path.join(OUT, name + ".tbk")
    w = S.TbkWriter(dest, name, bpp=1, **kw)
    w.add_page(PAGE)
    w.close()
    with open(dest, "rb") as f:
        f.seek(int.from_bytes(f.read(64)[20:24], "little"))
        raw = f.read(S.TBK_W * S.TBK_H // 8)
    bits = np.unpackbits(np.frombuffer(raw, dtype=np.uint8))
    return bits.reshape(S.TBK_H, S.TBK_W).astype(bool)


def worm(binary):
    """Directional bias in the error — what serpentine exists to remove."""
    e = np.where(binary, 255.0, 0.0) - REF.astype(np.float32)
    e = e - e.mean()
    d1 = float((e[:-1, :-1] * e[1:, 1:]).mean())
    d2 = float((e[:-1, 1:] * e[1:, :-1]).mean())
    return abs(d1 - d2) / max(1e-6, float((e ** 2).mean()))


def lines(binary):
    ink = REF < 100
    return float((~binary & ink).sum() / max(1, ink.sum()))


base = write("fs")
serp = write("serpentine", dither="serpentine")
sharp = write("sharp", sharpen=1.0)
inkp = write("ink", ink_protect=True)
both = write("both", dither="serpentine", sharpen=1.0, ink_protect=True)

print("                    worm    lines")
for label, b in (("fs (default)", base), ("serpentine", serp),
                 ("sharpen", sharp), ("ink protect", inkp),
                 ("all three", both)):
    print("  %-16s %7.3f %6.0f%%" % (label, worm(b), lines(b) * 100))

# 1. serpentine removes the directional bias the lab measured
print("\nserpentine cuts directional bias %.0fx" % (worm(base) / worm(serp)))
assert worm(serp) < worm(base) / 5

# 2. sharpening and ink protect each keep more line
assert lines(sharp) > lines(base), "sharpening lost line instead of keeping it"
assert lines(inkp) > lines(sharp), "ink protect should be the crispest"
print("line survival: %.0f%% -> %.0f%% sharpened -> %.0f%% ink protected"
      % (lines(base) * 100, lines(sharp) * 100, lines(inkp) * 100))

# 3. DEFAULTS ARE UNCHANGED. Every one of these is off unless asked for, and
#    a page written with the defaults must be the same bytes as before they
#    existed — that is what all the tuning was done against.
assert S.DEFAULTS["dither"] == "fs"
assert S.DEFAULTS["page_sharpen"] == 0.0
assert S.DEFAULTS["ink_protect"] is False
plain = S.quantise_page(PAGE, 1, "fs")
legacy = np.asarray(PAGE.convert("1", dither=Image.Dither.FLOYDSTEINBERG),
                    dtype=np.uint8)
assert np.array_equal(plain, legacy), "the default page path changed"
print("default page bytes identical to the pre-change path: yes")

# 4. the label table resolves, including the two that both start with "Floyd"
for label, value in S.DITHER_CHOICES:
    assert S.dither_value(label) == value, label
assert S.dither_value("Floyd–Steinberg") == "fs"
assert S.dither_value("Floyd–Steinberg, serpentine") == "serpentine"
assert S.dither_value("something else entirely") == "fs"
print("dither labels resolve by table, not by first letter: yes")

# 5. serpentine works at 2bpp as well as 1bpp, and stays in range
for bpp, top in ((1, 1), (2, 3)):
    v = S.quantise_page(PAGE, bpp, "serpentine")
    assert v.min() >= 0 and v.max() <= top, (bpp, v.min(), v.max())
    assert v.shape == (S.TBK_H, S.TBK_W)
print("serpentine valid at 1bpp and 2bpp: yes")

# 6. and the wallpaper / cover path takes it too, at the right size
data = S.make_tbi(PAGE, fit=True, dither="serpentine")
assert len(data) == S.TBI_FILE_SIZE
print("serpentine .tbi is %d bytes: yes" % len(data))

print("\nRENDERING CHECKS PASSED")


# ---- serpentine: the vectorised next-row scatter must not move a pixel -----
# The inner loop is irreducible (error diffusion is serial), but the error
# pushed DOWN is bulk work and now happens once a row in numpy. Float addition
# is not associative, so this guards the ORDER those shifts are added in.
import numpy as np

def _serpentine_reference(g, levels):
    """The scalar loop this replaced, kept here as the thing to match."""
    a = g.astype(np.float32); h, w = a.shape
    step = 255.0 / (levels - 1)
    out = np.zeros((h, w), dtype=np.uint8)
    cur = a[0].tolist()
    for y in range(h):
        nxt = a[y + 1].tolist() if y + 1 < h else None
        row = out[y]
        rng = range(w) if y % 2 == 0 else range(w - 1, -1, -1)
        d = 1 if y % 2 == 0 else -1
        for x in rng:
            old = cur[x]; new = round(old / step) * step
            if new < 0.0: new = 0.0
            elif new > 255.0: new = 255.0
            row[x] = int(new); err = old - new
            nx = x + d; px = x - d
            if 0 <= nx < w: cur[nx] += err * 0.4375
            if nxt is not None:
                if 0 <= px < w: nxt[px] += err * 0.1875
                nxt[x] += err * 0.3125
                if 0 <= nx < w: nxt[nx] += err * 0.0625
        cur = nxt
    return out

_rs = np.random.RandomState(7)
_cases = [("flat mid grey", np.full((800, 480), 128, dtype=np.uint8)),
          ("smooth gradient",
           np.tile(np.linspace(0, 255, 480).astype(np.uint8), (800, 1))),
          ("pure noise", _rs.randint(0, 256, (800, 480)).astype(np.uint8))]
_ok = True
for _name, _img in _cases:
    for _lv in (2, 4):
        _same = np.array_equal(_serpentine_reference(_img, _lv),
                               S._serpentine(_img, _lv))
        _ok &= _same
        print("serpentine %-16s %d levels: %s"
              % (_name, _lv, "identical" if _same else "MOVED PIXELS"))
assert _ok, "the vectorised serpentine is not byte-identical to the scalar loop"
print("\nSERPENTINE IDENTITY HELD")


# ---- the three page-filling options ---------------------------------------
# All three default OFF, so existing output is untouched. What each one is
# for, and the measurement that justifies it:
#   side_trim  - some webtoons bake flat bars down both sides; cropping them
#                once per chapter gives the art the full panel width
#   tbk_fill   - aim the cut at the ceiling and search backwards
#   flat_pad   - pad with a flat tone rather than a repeated (textured) row

print("\n---- page filling ----")

# 1. flat_pad kills the vertical smear. A repeated textured row makes every
#    column an unbroken stripe; a flat band dithers normally.
_a = np.full((500, 480), 200, dtype=np.uint8)
_a[-1] = np.tile(np.array([20, 240], dtype=np.uint8), 240)
_im = Image.fromarray(_a, "L")
_runs = {}
for _flat in (False, True):
    _p = S.fit_tbk(_im, 480, 800, flat_pad=_flat)
    _band = np.asarray(_p)[650:]
    _v = S.quantise_page(_p, 1, "fs")[650:]
    _ch = (_v[1:] != _v[:-1]).mean()
    _runs[_flat] = 1.0 / max(_ch, 1e-9)
    print("flat_pad=%-5s band spread %3d, mean vertical run %8.1f px"
          % (_flat, int(_band.max()) - int(_band.min()), _runs[_flat]))
assert _runs[True] < 5, "flat padding still streaks"
assert _runs[False] > 100, "the smear this guards against has gone away"
# and the tone is preserved: a dark edge must not become a white band
_d = np.full((500, 480), 20, dtype=np.uint8)
_pd = np.asarray(S.fit_tbk(Image.fromarray(_d, "L"), 480, 800, flat_pad=True))
assert _pd[-1].max() < 40, "a dark page gained a light band"
print("dark page keeps a dark band:", int(_pd[-1].max()))

# 2. side_trim measures ONE crop for the whole chapter, in fractions, and
#    gets the fractions RIGHT. Bars at a known 25% / 10%.
import tempfile
_dir = tempfile.mkdtemp()
_paths = []
for _i in range(6):
    _w, _h = 1000, 1600
    _c = np.full((_h, _w), 40, dtype=np.uint8)          # flat bars
    _art = np.random.RandomState(_i).randint(0, 255, (_h, 650)).astype(np.uint8)
    _c[:, 250:900] = _art                                # art from 25% to 90%
    _p = _os.path.join(_dir, "s%02d.png" % _i)
    Image.fromarray(_c, "L").save(_p)
    _paths.append(_p)
_l, _r = S.measure_side_bars(_paths)
print("bars measured: left %.2f (want 0.25), right %.2f (want 0.90)" % (_l, _r))
assert abs(_l - 0.25) < 0.03 and abs(_r - 0.90) < 0.03, (_l, _r)

# a picture with NO bars must be left alone
_flat = _os.path.join(_dir, "full.png")
Image.fromarray(np.random.RandomState(9).randint(0, 255, (800, 600))
                .astype(np.uint8), "L").save(_flat)
assert S.measure_side_bars([_flat]) == (0.0, 1.0), "invented a margin"
print("full-bleed picture left alone: yes")

# and a picture that is MOSTLY bar is refused rather than cropped to a sliver
_thin = _os.path.join(_dir, "thin.png")
_c = np.full((800, 1000), 40, dtype=np.uint8)
_c[:, 470:530] = np.random.RandomState(3).randint(0, 255, (800, 60))
Image.fromarray(_c, "L").save(_thin)
assert S.measure_side_bars([_thin], log=lambda m: None) == (0.0, 1.0), \
    "cropped away almost the whole picture"
print("implausible 94% margin refused: yes")

# the strip applies that one crop to every slice, so the scale never drifts
_st = S.VirtualStrip(_paths, 480, upscale=True, side_trim=True)
_widths = {seg[1] for seg in _st.segments}
print("one scale for the whole chapter:", len(_widths) == 1)
assert len(_widths) == 1

# 3. defaults are untouched: fit_tbk with flat_pad off is the old function
_old = np.asarray(S.fit_tbk(_im, 480, 800))
_new = np.asarray(S.fit_tbk(_im, 480, 800, flat_pad=False))
assert np.array_equal(_old, _new)
print("\nPAGE-FILLING CHECKS PASSED")


# ---- every dither control resolves through a TABLE -------------------------
# Three routes offer a dither: book pages, wallpapers, and epub artwork. Each
# has been broken the same way at least once -- a hardcoded list missing an
# option, or `startswith()` standing in for a lookup. This asserts all three
# together so the next one cannot be missed.
print("\n---- dither plumbing ----")

_ROUTES = [("pages",         S.DITHER_CHOICES,      S.dither_value),
           ("wallpaper",     S.WALL_DITHER_CHOICES, S.wall_dither_value),
           ("epub artwork",  S.ART_DITHER_CHOICES,  S.art_dither_value),
           ("page split",    S.PAGE_SPLIT_CHOICES,  S.page_split_value)]

for _name, _table, _fn in _ROUTES:
    _vals = [v for _t, v in _table]
    # every LABEL resolves to its own value, and no two labels collide
    for _t, _v in _table:
        assert _fn(_t) == _v, (_name, _t, _fn(_t), _v)
    # every raw VALUE survives a round trip -- the CLI and DEFAULTS pass these
    for _v in _vals:
        assert _fn(_v) == _v, ("%s: raw %r became %r" % (_name, _v, _fn(_v)))
    # an unknown label falls back rather than raising
    assert _fn("no such option") in _vals
    print("%-14s %d options: %s" % (_name, len(_table), ", ".join(_vals)))

# serpentine must be reachable everywhere it makes sense, not just on pages
for _name, _table, _fn in _ROUTES[:3]:
    assert "serpentine" in [v for _t, v in _table], \
        "%s cannot reach serpentine" % _name
print("serpentine reachable on all three routes: yes")

# a settings file from before the epub labels were merged still thresholds
assert S.art_dither_value("hard threshold — for text plates") == "none"
print("old saved epub label still thresholds: yes")

# and the epub renderer actually USES it -- not collapsed back to fs
_probe = {}
_real_make_tbi = S.make_tbi
def _spy(im, fit=False, dither="fs", adjust=None, stretch=False):
    _probe["dither"] = dither
    return _real_make_tbi(im, fit=fit, dither=dither, adjust=adjust,
                          stretch=stretch)
S.make_tbi = _spy
try:
    S.sample_pages("epub", "epub_src", dict(S.DEFAULTS, art_dither="serpentine"),
                   count=1, seed=1)
finally:
    S.make_tbi = _real_make_tbi
print("renderer received:", _probe.get("dither"))
assert _probe.get("dither") == "serpentine", \
    "the epub path collapsed the choice back to fs"

print("\nDITHER PLUMBING CHECKS PASSED")


# ---- single-page splitting -------------------------------------------------
# An ordinary page shown WHOLE, then again in parts, so the reader always
# sees what the following pages zoom into. Same shape as "whole spread, then
# each half", which is why the whole page comes first.
print("\n---- page splitting ----")

_src = Image.fromarray(
    np.tile(np.arange(1000, dtype=np.uint16).astype(np.uint8)[:, None], (1, 700)))
_w, _h = _src.size
for _p, _want in (("2", 2), ("3", 3), ("4", 4)):
    _parts = S.split_page(_src, _p, rtl=False, overlap=0.06)
    assert len(_parts) == _want, (_p, len(_parts))
print("2/3/4 return 2/3/4 parts: yes")

# parts OVERLAP -- their heights must exceed an exact division
_two = S.split_page(_src, "2", rtl=False, overlap=0.06)
assert sum(x.height for x in _two) > _h, "halves do not overlap"
_exact = S.split_page(_src, "2", rtl=False, overlap=0.0)
assert sum(x.height for x in _exact) == _h, "zero overlap still overlapped"
print("overlap adds %d rows; zero overlap is exact" %
      (sum(x.height for x in _two) - _h))

# quarters follow rtl: the RIGHT of each row leads, rows still top first
def _corner(img):
    return int(np.asarray(img)[0, 0])
_ltr = S.split_page(_src, "4", rtl=False, overlap=0.0)
_rtl = S.split_page(_src, "4", rtl=True, overlap=0.0)
assert [_ltr[1], _ltr[0], _ltr[3], _ltr[2]][0].size == _rtl[0].size
# the first LTR quarter starts at x=0, the first RTL quarter does not
assert np.array_equal(np.asarray(_ltr[0]), np.asarray(_src.crop((0, 0, _w//2, _h//2))))
assert np.array_equal(np.asarray(_rtl[0]), np.asarray(_src.crop((_w//2, 0, _w, _h//2))))
print("rtl leads with the right-hand quarter, top row first: yes")

# nothing is lost: every part is a real crop of the source, in order
_top, _bot = S.split_page(_src, "2", rtl=False, overlap=0.0)
assert np.array_equal(np.concatenate([np.asarray(_top), np.asarray(_bot)]),
                      np.asarray(_src)), "the two halves do not rebuild the page"
print("halves rebuild the original exactly: yes")

# end to end: one page in, 1 + N pages out, and OFF is unchanged
def _pages(split):
    o = dict(S.DEFAULTS)
    o.update(width=480, height=800, mode="page", trim_margins="off",
             spreads="off", page_split=split, rtl=False)
    return len(list(S.page_images(["manga_src/001.png"], o, log=lambda m: None)))
for _s, _want in (("off", 1), ("2", 3), ("3", 4), ("4", 5)):
    _got = _pages(_s)
    print("  page_split=%-3s -> %d picture(s)" % (_s, _got))
    assert _got == _want, (_s, _got, _want)
assert S.DEFAULTS["page_split"] == "off", "splitting must default off"

print("\nPAGE SPLIT CHECKS PASSED")
