"""
1-bit rendering shootout, on real manga pages.

Nothing here changes the app. It renders the SAME 480x800 greyscale page
through a set of candidate binarisers and scores each one, so a choice can be
made from numbers and a picture rather than from what sounds plausible.

How the scoring works, and why:

  The panel is 1-bit, but nobody looks at one pixel. At 235 dpi and ordinary
  reading distance the eye integrates a small neighbourhood, which is exactly
  what makes dithering work at all. So every score is computed on the binary
  page AFTER a Gaussian blur that stands in for that integration — comparing
  raw black-and-white pixels against a greyscale original would rank a hard
  threshold first every time and tell you nothing.

  tone      RMSE of blurred binary vs the greyscale page. How faithfully the
            page reproduces local brightness. Lower is better.
  artifact  energy left in the error after removing its smooth part: the band
            where worms, hatching and screentone moire live. Lower is better.
  lines     of the pixels that were genuinely dark ink in the original, the
            fraction that came out black. Line survival. Higher is better.
  text      connected components in the ink mask relative to the original's.
            Near 1.0 means strokes stayed whole; much higher means letters and
            lines fragmented into speckle.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import io
import os
import sys
import zipfile

import numpy as np
from scipy import ndimage
from PIL import Image, ImageFilter

import toybox_slicer as S

W, H = S.TBK_W, S.TBK_H


# ---------------------------------------------------------------- candidates

def _to_bool(a):
    """True = white, matching the .tbk convention."""
    return a.astype(bool)


def r_threshold(g):
    """The app's "none": a hard cut at the midpoint."""
    return _to_bool(np.asarray(g) >= 128)


def r_fs(g):
    """The app's default: Pillow's Floyd-Steinberg, raster order."""
    return _to_bool(np.asarray(g.convert("1", dither=Image.Dither.FLOYDSTEINBERG)))


def r_atkinson(g):
    """The app's Atkinson: 6/8 of the error, so highlights and shadows clip."""
    return _to_bool(S._atkinson(np.asarray(g), 2) >= 128)


def r_fs_serpentine(g):
    """
    Floyd-Steinberg, alternating scan direction each row.

    Raster-order FS pushes its error one way for the whole page, and in a flat
    area that bias organises the dots into diagonal worms. Reversing every
    other row cancels the bias; the kernel is unchanged.
    """
    a = np.asarray(g, dtype=np.float32)
    h, w = a.shape
    # Python lists, not numpy scalars: the loop is inherently serial — each
    # pixel needs the error from the one before it — and numpy element access
    # costs several times what a list index does. 830ms a page became 180.
    cur = a[0].tolist()
    out = np.zeros((h, w), dtype=bool)
    for y in range(h):
        nxt = a[y + 1].tolist() if y + 1 < h else None
        row = out[y]
        rng = range(w) if y % 2 == 0 else range(w - 1, -1, -1)
        step = 1 if y % 2 == 0 else -1
        for x in rng:
            old = cur[x]
            if old >= 128.0:
                row[x] = True
                err = old - 255.0
            else:
                err = old
            nx = x + step
            px = x - step
            if 0 <= nx < w:
                cur[nx] += err * 0.4375
            if nxt is not None:
                if 0 <= px < w:
                    nxt[px] += err * 0.1875
                nxt[x] += err * 0.3125
                if 0 <= nx < w:
                    nxt[nx] += err * 0.0625
        cur = nxt
    return out


def _void_and_cluster(size=64, seed=3):
    """
    A blue-noise threshold matrix, built by void-and-cluster.

    Ordered dithering with a Bayer matrix leaves a visible crosshatch. Blue
    noise is the same idea — a fixed threshold per position, no error passed
    between pixels, so no worms are possible — but with the dot positions
    arranged so their energy sits at high spatial frequency, where the eye and
    the panel both stop resolving it.
    """
    rng = np.random.RandomState(seed)
    n = size * size
    binary = np.zeros((size, size), dtype=bool)
    idx = rng.permutation(n)[: n // 10]
    binary.flat[idx] = True

    def filtered(b):
        # wrap-around Gaussian, so the matrix tiles without a seam
        f = np.fft.fft2(b.astype(np.float64))
        yy = np.fft.fftfreq(size)[:, None]
        xx = np.fft.fftfreq(size)[None, :]
        g = np.exp(-(yy ** 2 + xx ** 2) / (2 * (1.5 / size) ** 2))
        return np.real(np.fft.ifft2(f * g))

    # 1. break up the initial clusters
    while True:
        e = filtered(binary)
        tight = np.where(binary, e, -np.inf).argmax()
        binary.flat[tight] = False
        e = filtered(binary)
        loose = np.where(~binary, e, np.inf).argmin()
        if loose == tight:
            binary.flat[tight] = True
            break
        binary.flat[loose] = True

    rank = np.full((size, size), -1, dtype=np.int32)
    work = binary.copy()
    ones = int(work.sum())
    for r in range(ones - 1, -1, -1):
        e = filtered(work)
        tight = np.where(work, e, -np.inf).argmax()
        work.flat[tight] = False
        rank.flat[tight] = r
    work = binary.copy()
    for r in range(ones, n):
        e = filtered(work)
        loose = np.where(~work, e, np.inf).argmin()
        work.flat[loose] = True
        rank.flat[loose] = r
    return (rank + 0.5) / float(n)


_BLUE = None


def r_bluenoise(g):
    global _BLUE
    if _BLUE is None:
        _BLUE = _void_and_cluster(64)
    a = np.asarray(g, dtype=np.float32) / 255.0
    t = np.tile(_BLUE, (H // 64 + 1, W // 64 + 1))[:H, :W]
    return _to_bool(a >= t)


def _otsu_level(a):
    hist = np.bincount(a.ravel(), minlength=256).astype(np.float64)
    p = hist / hist.sum()
    omega = np.cumsum(p)
    mu = np.cumsum(p * np.arange(256))
    mu_t = mu[-1]
    denom = omega * (1 - omega)
    denom[denom == 0] = 1e-12
    sigma_b = (mu_t * omega - mu) ** 2 / denom
    return int(np.argmax(sigma_b))


def r_otsu(g):
    """A global cut, but at the level that best separates ink from paper."""
    a = np.asarray(g)
    return _to_bool(a >= _otsu_level(a))


def _box_mean(a, r):
    """Mean over a (2r+1) square, via an integral image."""
    pad = np.pad(a, r + 1, mode="edge")
    ii = pad.cumsum(0).cumsum(1)
    h, w = a.shape
    y0, x0 = np.arange(h), np.arange(w)
    Y0 = y0[:, None]
    X0 = x0[None, :]
    A = ii[Y0, X0]
    B = ii[Y0, X0 + 2 * r + 1]
    C = ii[Y0 + 2 * r + 1, X0]
    D = ii[Y0 + 2 * r + 1, X0 + 2 * r + 1]
    return (D - B - C + A) / float((2 * r + 1) ** 2)


def r_sauvola(g, r=12, k=0.2, R=128.0):
    """
    Local adaptive threshold, from document binarisation.

    The cut follows the local mean, lowered where the local contrast is high:
    t = m * (1 + k * (s / R - 1)). A grey or unevenly lit scan keeps its
    linework instead of flooding black, and flat paper stays paper because a
    region with no contrast gets a threshold below everything in it.
    """
    a = np.asarray(g, dtype=np.float64)
    m = _box_mean(a, r)
    s = np.sqrt(np.maximum(_box_mean(a * a, r) - m * m, 0))
    t = m * (1 + k * (s / R - 1))
    return _to_bool(a >= t)


def _sharpen(g, percent=110):
    return g.filter(ImageFilter.UnsharpMask(radius=1.2, percent=percent, threshold=2))


def r_sharp_fs(g):
    return r_fs(_sharpen(g))


def r_sharp_sauvola(g):
    return r_sauvola(_sharpen(g))


def r_sharp_bluenoise(g):
    return r_bluenoise(_sharpen(g))


def r_toneblur_fs(g):
    """
    Soften the screentone, then dither.

    Manga greys are printed halftone dots. Downscaled they alias, and
    error-diffusing an already-dotted field makes mud of it. A gentle blur
    turns the tone back into the flat grey it was meant to represent and lets
    the dither lay down its own clean pattern; a radius this small leaves
    linework alone.
    """
    return r_fs(g.filter(ImageFilter.GaussianBlur(0.7)))


def r_toneblur_sharp_fs(g):
    return r_fs(_sharpen(g.filter(ImageFilter.GaussianBlur(0.7)), 130))


def _ink_mask(g, lo=110, grad=28):
    """
    Where the page is linework rather than tone.

    Dark pixels, plus anywhere the local gradient is steep — an edge. Screentone
    is mid-grey and locally flat once it has been downscaled, so it does not
    qualify, which is the whole point.
    """
    a = np.asarray(g, dtype=np.float32)
    gx = ndimage.sobel(a, axis=1)
    gy = ndimage.sobel(a, axis=0)
    edge = np.hypot(gx, gy) / 4.0
    return ndimage.binary_dilation((a < lo) | (edge > grad), iterations=1)


def r_hybrid(g, sharpen=True):
    """
    Threshold the linework, dither the tone.

    The two jobs on a manga page pull opposite ways. Error diffusion is the
    right answer for screentone — it is the only thing that reproduces a grey
    at all — and the wrong answer for a black outline, which it breaks into
    dots along the edge. So decide per region: hard cut where the page is ink
    or edge, Floyd-Steinberg everywhere else.
    """
    src = _sharpen(g) if sharpen else g
    mask = _ink_mask(src)
    a = np.asarray(src)
    hard = a >= _otsu_level(a)
    soft = r_fs(src)
    return np.where(mask, hard, soft)


def r_hybrid_plain(g):
    return r_hybrid(g, sharpen=False)


def r_hybrid_toneblur(g):
    """Hybrid, with the screentone softened before it is dithered."""
    src = _sharpen(g)
    mask = _ink_mask(src)
    a = np.asarray(src)
    hard = a >= _otsu_level(a)
    soft = r_fs(g.filter(ImageFilter.GaussianBlur(0.7)))
    return np.where(mask, hard, soft)


def r_ink_protect(g, base=None):
    """
    Dither everything, then put the solid ink back.

    A cheaper idea than the hybrid: leave the dither in charge of the whole
    page, then force black at the pixels the SOURCE says were solid ink. Tone
    is untouched — only the pixels error diffusion stole from a black line are
    given back.
    """
    b = (base if base is not None else r_fs(g)).copy()
    a = np.asarray(g)
    b[a < 90] = False
    b[a > 240] = True
    return b


def r_serp_sharp(g):
    return r_fs_serpentine(_sharpen(g))


def r_serp_sharp_ink(g):
    src = _sharpen(g)
    return r_ink_protect(src, r_fs_serpentine(src))


def r_fs_ink(g):
    return r_ink_protect(g)


RENDERERS = [
    ("fs (current)", r_fs),
    ("threshold 128", r_threshold),
    ("atkinson", r_atkinson),
    ("fs serpentine", r_fs_serpentine),
    ("blue noise", r_bluenoise),
    ("otsu", r_otsu),
    ("sauvola", r_sauvola),
    ("sharpen + fs", r_sharp_fs),
    ("sharpen + blue noise", r_sharp_bluenoise),
    ("sharpen + sauvola", r_sharp_sauvola),
    ("toneblur + fs", r_toneblur_fs),
    ("toneblur + sharpen + fs", r_toneblur_sharp_fs),
    ("hybrid", r_hybrid_plain),
    ("hybrid + sharpen", r_hybrid),
    ("hybrid + sharp + toneblur", r_hybrid_toneblur),
    ("fs + ink protect", r_fs_ink),
    ("serpentine + sharpen", r_serp_sharp),
    ("serp + sharp + ink protect", r_serp_sharp_ink),
]


# ------------------------------------------------------------------- scoring

def _gauss(a, sigma):
    """Separable Gaussian in numpy — Pillow will not blur an "F" image."""
    a = np.asarray(a, dtype=np.float32)
    r = max(1, int(round(sigma * 3)))
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-(x ** 2) / (2 * sigma * sigma))
    k /= k.sum()
    pad = np.pad(a, ((0, 0), (r, r)), mode="edge")
    out = np.zeros_like(a)
    for i, w in enumerate(k):
        out += w * pad[:, i:i + a.shape[1]]
    pad = np.pad(out, ((r, r), (0, 0)), mode="edge")
    res = np.zeros_like(a)
    for i, w in enumerate(k):
        res += w * pad[i:i + a.shape[0], :]
    return res


def score(binary, ref):
    """
    (tone RMSE, artifact energy, line survival, text-fragment ratio).

    `ref` is the greyscale page the binary was made from — the best the panel
    could possibly do if it had 256 levels.
    """
    b = np.where(binary, 255.0, 0.0).astype(np.float32)
    r = ref.astype(np.float32)
    # sigma 1.2px ~= what the eye integrates at 235 dpi and reading distance
    seen = _gauss(b, 1.2)
    want = _gauss(r, 1.2)
    err = seen - want
    tone = float(np.sqrt((err ** 2).mean()))
    # the smooth part of the error is a tone shift; what is left is texture
    artifact = float(np.sqrt(((err - _gauss(err, 3.0)) ** 2).mean()))

    ink = r < 100                      # genuinely dark in the original
    lines = float((~binary & ink).sum() / max(1, ink.sum()))

    # Count components ONLY where the original had linework, dilated a little.
    # Counting them over the whole page measured dither speckle in flat greys —
    # thousands of isolated dots, which is the dither working as intended — and
    # reported it as text damage. Confining it to the ink neighbourhood asks
    # the question actually worth asking: did the strokes stay whole?
    near = ndimage.binary_dilation(ink, iterations=2)
    text = (_components(~binary & near) / max(1.0, _components(ink)))

    # Worms: raster-order FS drifts its error one way, which lines the dots up
    # diagonally. Compare the error's autocorrelation on the two diagonals —
    # an unbiased texture is equal on both, a wormy one is not.
    e = err - err.mean()
    d1 = float((e[:-1, :-1] * e[1:, 1:]).mean())
    d2 = float((e[:-1, 1:] * e[1:, :-1]).mean())
    worm = abs(d1 - d2) / max(1e-6, float((e ** 2).mean()))
    return tone, artifact, lines, text, worm


def _components(mask):
    """Connected components, 8-connected."""
    return float(ndimage.label(mask, structure=np.ones((3, 3)))[1])


# ---------------------------------------------------------------------- main

def pages(path, want):
    z = zipfile.ZipFile(path)
    names = [n for n in sorted(z.namelist())
             if n.lower().endswith((".jpg", ".png", ".webp"))]
    for n in want:
        im = Image.open(io.BytesIO(z.read(names[n]))).convert("L")
        yield names[n], S.fit_tbk(im, W, H)


PAGE_KINDS = {0: "screentone-heavy", 3: "line art", 6: "mixed / dark",
              17: "text-heavy"}

if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "real_in.cbz"
    rows = {}
    refs = {}
    for idx, (name, page) in zip(PAGE_KINDS, pages(src, PAGE_KINDS)):
        ref = np.asarray(page)
        refs[idx] = (name, page)
        print("\n%s  (%s)" % (name, PAGE_KINDS[idx]))
        print("  %-26s %6s %9s %7s %7s %6s"
              % ("", "tone", "artifact", "lines", "text", "worm"))
        for label, fn in RENDERERS:
            b = fn(page)
            sc = score(b, ref)
            rows.setdefault(label, []).append(sc)
            print("  %-26s %6.1f %9.1f %6.0f%% %7.2f %6.3f"
                  % (label, sc[0], sc[1], sc[2] * 100, sc[3], sc[4]))

    print("\n\nAVERAGE OVER %d PAGES" % len(PAGE_KINDS))
    print("  tone/artifact/worm: lower is better. lines: higher. "
          "text: 1.0 = strokes stayed whole")
    print("  %-26s %6s %9s %7s %7s %6s"
          % ("", "tone", "artifact", "lines", "text", "worm"))
    avg = {k: np.mean(np.array(v), axis=0) for k, v in rows.items()}
    for label, _fn in RENDERERS:
        t, a, l, x, wm = avg[label]
        print("  %-26s %6.1f %9.1f %6.0f%% %7.2f %6.3f"
              % (label, t, a, l * 100, x, wm))
