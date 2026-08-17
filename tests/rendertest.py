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
