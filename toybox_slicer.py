#!/usr/bin/env python3
"""
TOYBOX Slicer - turn comics, manga and ebooks into pages for the Sticky.

For the Seeed reTerminal Sticky running Toybox: 480x800, one bit, .tbk.
Double-click to open the GUI, or run from a terminal with arguments for
batch/scripted use:

    python toybox_slicer.py INPUT_DIR -o OUTPUT_DIR

The engine still writes .cbz, .pdf and loose images at any size, and the
CLI still reaches them (-f, -W, -H) -- the GUI does not offer them, because
the Sticky cannot open them.

Requires: Pillow, numpy   ->   pip install pillow numpy
Tkinter ships with the standard Python installer on Windows and macOS.
On Linux you may need:  sudo apt install python3-tk
"""

import io
import json
import os
import urllib.parse
import urllib.request
import re
import sys
import shutil
import zipfile
import argparse
import tempfile
import traceback

from xml.etree import ElementTree

import numpy as np
from PIL import Image

# Long strips are far bigger than Pillow's default "decompression bomb" limit.
Image.MAX_IMAGE_PIXELS = None

APP_NAME = "TOYBOX Slicer"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".avif")
ARCHIVE_EXTS = (".cbz", ".zip")

# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------


def no_tick(phase, done=0, total=0, chapter=None):
    """Where progress goes when nobody is watching."""




# A number, decimal point included when a digit follows it. "099.5" is one
# number; "001.jpg" is the number 1 and then ".jpg", because "jpg" is not a
# digit. Without the decimal case "Chapter 099.5.cbz" sorted BEFORE
# "Chapter 099.cbz" — the tokens came out [99, ".", 5, ".cbz"] against
# [99, ".cbz"], and "." sorts before ".cbz". A chapter in the wrong place
# then read as "not in ascending order" and took volume ranges down with it.
_NUM_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _tokens(text):
    """
    Alternating text and number pieces, EMPTY PIECES KEPT.

    re.split puts an empty string wherever a match starts or ends the string,
    which is what keeps every key alternating text, number, text, number. Drop
    them "to tidy up" and a name beginning with a digit produces a number
    where another name produces text, and sorting dies comparing str to int.
    """
    out = []
    for t in _NUM_TOKEN_RE.split(text):
        if t and t[0].isdigit():
            try:
                val = float(t)
                out.append(int(val) if val == int(val) else val)
                continue
            except ValueError:
                pass
        out.append(t.lower())
    return out


def natural_key(path):
    """Sort 2.jpg before 10.jpg, and 99.5 between 99 and 100."""
    return _tokens(os.path.basename(str(path)))


def natural_path_key(name):
    """
    Same, but on the whole path.

    Inside an archive the basename is not enough: a volume packaged as
    ch01/001.jpg, ch02/001.jpg ... has one "001.jpg" per chapter, and sorting
    on basenames alone makes every chapter's page 1 collide, so the chapters
    interleave and the book is shuffled. Sorting the full path keeps each
    chapter's pages together and in order.
    """
    return _tokens(str(name).replace("\\", "/"))


def list_images(folder):
    out = []
    for entry in os.listdir(folder):
        full = os.path.join(folder, entry)
        if os.path.isfile(full) and entry.lower().endswith(IMAGE_EXTS):
            if not entry.startswith("."):
                out.append(full)
    out.sort(key=natural_key)
    return out


def list_archives(folder):
    out = [os.path.join(folder, e) for e in os.listdir(folder)
           if e.lower().endswith(ARCHIVE_EXTS) and not e.startswith(".")
           and os.path.isfile(os.path.join(folder, e))]
    out.sort(key=natural_key)
    return out


def has_subfolder_with_images(folder):
    for entry in sorted(os.listdir(folder)):
        full = os.path.join(folder, entry)
        if os.path.isdir(full) and list_images(full):
            return True
    return False


class ArchiveSource:
    """A .cbz/.zip chapter. Extracts to a temp folder on enter, cleans up on exit."""

    def __init__(self, path):
        self.path = path
        self.tmp = None

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="stripslicer_")
        with zipfile.ZipFile(self.path) as z:
            names = [n for n in z.namelist()
                     if n.lower().endswith(IMAGE_EXTS)
                     and not n.endswith("/")
                     and not os.path.basename(n).startswith((".", "__"))]
            if not names:
                raise ValueError("no images inside %s" % os.path.basename(self.path))
            names.sort(key=natural_path_key)
            paths = []
            for i, n in enumerate(names):
                # flatten nested folders, keep order via an index prefix
                ext = os.path.splitext(n)[1].lower()
                dest = os.path.join(self.tmp, "%05d%s" % (i, ext))
                with z.open(n) as src, open(dest, "wb") as f:
                    shutil.copyfileobj(src, f)
                paths.append(dest)
        return paths

    def __exit__(self, *exc):
        if self.tmp and os.path.isdir(self.tmp):
            shutil.rmtree(self.tmp, ignore_errors=True)
        return False


class TrimmedStrip:
    """
    A view over a VirtualStrip with over-long blank bands shortened.

    Long uniform gaps (the black or white filler between panels) are collapsed
    to a fixed maximum height. Panel spacing is preserved, just capped, so the
    page count drops without the art ever touching. Caption bands are excluded
    from trimming because the mask it is given already treats them as no-cut.
    """

    def __init__(self, base, keep):
        self.base = base
        self.width = base.width
        self.keep = keep
        self.src_index = np.flatnonzero(keep)
        self.height = int(self.src_index.size)

    def crop(self, c0, c1):
        c0 = max(0, int(c0))
        c1 = min(self.height, int(c1))
        if c1 <= c0:
            return Image.new("RGB", (self.width, 1), (255, 255, 255))
        src0 = int(self.src_index[c0])
        src1 = int(self.src_index[c1 - 1]) + 1
        img = self.base.crop(src0, src1)
        arr = np.asarray(img)
        img.close()
        return Image.fromarray(arr[self.keep[src0:src1]])


def build_keep_mask(flat, max_blank):
    """
    Boolean mask of rows to retain. Any run of blank rows longer than
    max_blank keeps only max_blank rows, split evenly between its two ends
    so the gap stays centred on the same seam.
    """
    keep = np.ones(flat.size, dtype=bool)
    if max_blank <= 0:
        return keep
    padded = np.concatenate(([False], flat.astype(bool), [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    for a, b in zip(edges[0::2], edges[1::2]):
        if b - a > max_blank:
            head = a + max_blank // 2
            tail = b - (max_blank - max_blank // 2)
            keep[head:tail] = False
    return keep


class FolderSource:
    """Plain list of image paths; nothing to clean up."""

    def __init__(self, paths):
        self.paths = paths

    def __enter__(self):
        return self.paths

    def __exit__(self, *exc):
        return False


def archive_label(path):
    """
    A readable chapter name for a .cbz.

    Rippers produce filenames like "a025b461-Official_Chapter_1_c27720", which
    sorts badly and reads worse. ComicInfo.xml usually knows the real chapter
    number, so prefer that and fall back to the filename.
    """
    stem = os.path.splitext(os.path.basename(path))[0]
    info = read_comicinfo(path)
    num = info.get("number")
    if num:
        try:
            return "Chapter %03d" % int(float(num))
        except ValueError:
            return "Chapter %s" % num
    return stem


def find_jobs(input_dir, mode):
    """
    Return [(chapter_name, source), ...] where source is a context manager
    yielding an ordered list of image paths.

    mode:
      "auto"      - .cbz files are chapters; else subfolders; else the folder itself
      "archives"  - every .cbz/.zip in the folder is one chapter
      "chapters"  - each subfolder is one chapter (images stitched in order)
      "folder"    - the whole input folder is one chapter
      "each"      - every loose image file is its own independent job
    """
    input_dir = os.path.abspath(input_dir)
    base = os.path.basename(input_dir.rstrip(os.sep)) or "chapter"

    # A single .cbz can be passed directly instead of a folder.
    if os.path.isfile(input_dir) and input_dir.lower().endswith(ARCHIVE_EXTS):
        return [(archive_label(input_dir), ArchiveSource(input_dir))]

    archives = list_archives(input_dir)

    if mode == "auto":
        if archives:
            mode = "archives"
        elif has_subfolder_with_images(input_dir):
            mode = "chapters"
        else:
            mode = "folder"

    if mode == "archives":
        jobs = [(archive_label(p), ArchiveSource(p)) for p in archives]
        # also sweep subfolders for nested .cbz files
        for entry in sorted(os.listdir(input_dir), key=natural_key):
            full = os.path.join(input_dir, entry)
            if os.path.isdir(full):
                for p in list_archives(full):
                    jobs.append((archive_label(p), ArchiveSource(p)))
        return jobs

    if mode == "chapters":
        jobs = []
        for entry in sorted(os.listdir(input_dir), key=natural_key):
            full = os.path.join(input_dir, entry)
            if os.path.isdir(full):
                imgs = list_images(full)
                if imgs:
                    jobs.append((entry, FolderSource(imgs)))
        loose = list_images(input_dir)
        if loose:
            jobs.append((base, FolderSource(loose)))
        return jobs

    if mode == "folder":
        imgs = list_images(input_dir)
        return [(base, FolderSource(imgs))] if imgs else []

    if mode == "each":
        return [(os.path.splitext(os.path.basename(p))[0], FolderSource([p]))
                for p in list_images(input_dir)]

    raise ValueError("unknown mode: %s" % mode)


# ----------------------------------------------------------------------------
# virtual strip: treats N source images as one tall canvas without ever
# holding the whole thing in memory
# ----------------------------------------------------------------------------


SIDE_TRIM_SAMPLE = 24        # slices measured to find the chapter's bars
SIDE_TRIM_MIN = 0.02         # ignore a bar thinner than this fraction
SIDE_TRIM_MAX = 0.45         # refuse to cut away more than this in total


def _content_columns(path, thresh=40):
    """
    (left, right) fractions of the picture that carry actual drawing.

    Some webtoons are published with flat bars down both sides -- the art
    column sits in the middle and the rest is padding baked into the file.
    A column of that bar has almost no tonal spread from top to bottom,
    which is what this looks for.
    """
    with Image.open(path) as im:
        g = im.convert("L")
        if g.width > 900:                     # measuring does not need detail
            g = g.resize((900, max(1, int(g.height * 900.0 / g.width))),
                         Image.BOX)
        a = np.asarray(g)
    spread = a.max(axis=0).astype(np.int16) - a.min(axis=0).astype(np.int16)
    hot = np.where(spread > thresh)[0]
    if hot.size == 0:
        return 0.0, 1.0
    w = float(a.shape[1])
    return hot[0] / w, (hot[-1] + 1) / w


def measure_side_bars(paths, log=None):
    """
    One (left, right) crop for the WHOLE chapter, in fractions of the width.

    Measured once and applied to every slice, never per slice. A per-slice
    crop makes each slice scale differently on the way to the panel width,
    and the art then visibly grows and shrinks as you read -- the same
    mistake the manga margin trim already learned (a 17% swing).
    """
    picks = paths[:: max(1, len(paths) // SIDE_TRIM_SAMPLE)][:SIDE_TRIM_SAMPLE]
    ls, rs = [], []
    for p in picks:
        try:
            l, r = _content_columns(p)
        except Exception:
            continue
        ls.append(l)
        rs.append(r)
    if not ls:
        return 0.0, 1.0
    # The median, not the extreme: one slice whose art happens to stop short
    # must not crop the whole chapter in.
    l = float(np.median(ls))
    r = float(np.median(rs))
    if l < SIDE_TRIM_MIN and (1.0 - r) < SIDE_TRIM_MIN:
        return 0.0, 1.0                        # no bars worth cutting
    if (l + (1.0 - r)) > SIDE_TRIM_MAX or r - l < 0.5:
        if log:
            log("    side bars look like %.0f%% of the width — too much to be "
                "margin, so nothing was trimmed" % (100 * (l + 1.0 - r)))
        return 0.0, 1.0
    return l, r


class VirtualStrip:
    def __init__(self, paths, target_width, upscale=False, side_trim=False,
                 log=None):
        self.paths = list(paths)
        self.segments = []  # (path, scaled_w, scaled_h, y_offset)
        y = 0

        self.side = measure_side_bars(self.paths, log=log) if side_trim \
            else (0.0, 1.0)
        if log and self.side != (0.0, 1.0):
            log("    side bars trimmed: %.1f%% left, %.1f%% right — the art "
                "gets %.2fx more width"
                % (100 * self.side[0], 100 * (1 - self.side[1]),
                   1.0 / (self.side[1] - self.side[0])))

        widths = []
        for p in self.paths:
            with Image.open(p) as im:
                widths.append(self._crop_w(im.size[0]))
        if not widths:
            raise ValueError("no images")

        # Every slice must end up the same width or the strip will not line
        # up, so pick one width for the whole chapter. "upscale" only decides
        # whether we are allowed to exceed the source's native resolution --
        # slices narrower than the chosen width are still scaled up to match,
        # because a chapter that mixes 1080px and 1280px slices has to be
        # normalised one way or the other.
        native = max(widths)
        if target_width and target_width > 0:
            self.width = int(target_width) if upscale else min(int(target_width), native)
        else:
            self.width = native

        for p in self.paths:
            with Image.open(p) as im:
                w, h = im.size
            w = self._crop_w(w)
            if w == self.width:
                sw, sh = w, h
            else:
                sw = self.width
                sh = max(1, int(round(h * (self.width / float(w)))))
            self.segments.append([p, sw, sh, y])
            y += sh

        self.height = y

    def _crop_w(self, w):
        l, r = self.side
        return max(1, int(round(w * r)) - int(round(w * l)))

    def _load_segment(self, seg):
        path, sw, sh, _ = seg
        im = Image.open(path)
        im = im.convert("RGB")
        if self.side != (0.0, 1.0):
            l, r = self.side
            im = im.crop((int(round(im.width * l)), 0,
                          int(round(im.width * r)), im.height))
        if im.size != (sw, sh):
            im = im.resize((sw, sh), Image.LANCZOS)
        if sw != self.width:
            # Widen by extending each row's own edge colour outward, so a
            # black-background page gets black margins and a white one white.
            arr = np.asarray(im)
            im.close()
            left = (self.width - sw) // 2
            right = self.width - sw - left
            pads = []
            if left:
                pads.append(np.repeat(arr[:, :1], left, axis=1))
            pads.append(arr)
            if right:
                pads.append(np.repeat(arr[:, -1:], right, axis=1))
            im = Image.fromarray(np.concatenate(pads, axis=1))
        return im

    def crop(self, y0, y1):
        """Return a PIL image of rows [y0, y1) across the whole virtual strip."""
        y0 = max(0, int(y0))
        y1 = min(self.height, int(y1))
        out = Image.new("RGB", (self.width, y1 - y0), (255, 255, 255))
        for seg in self.segments:
            _, _, sh, off = seg
            a, b = off, off + sh
            if b <= y0 or a >= y1:
                continue
            im = self._load_segment(seg)
            top = max(y0, a) - a
            bot = min(y1, b) - a
            part = im.crop((0, top, self.width, bot))
            out.paste(part, (0, max(y0, a) - y0))
            part.close()
            im.close()
        return out

    def row_profile(self, sample_step=2):
        """
        Two per-row arrays describing the strip:

        spread : int16, tonal range of the row. Near 0 = uniform row
                 (a gutter, or a flat caption-band background).
        ink    : float32, fraction of the row that differs from its own
                 dominant colour. Distinguishes a row of caption text
                 (a little ink on a flat band) from a row of artwork
                 (ink everywhere).
        """
        spread = np.full(self.height, 255, dtype=np.int16)
        ink = np.ones(self.height, dtype=np.float32)
        for seg in self.segments:
            _, _, sh, off = seg
            im = self._load_segment(seg)
            arr = np.asarray(im.convert("L"), dtype=np.int16)
            im.close()
            if sample_step > 1:
                arr = arr[:, ::sample_step]
            # ignore the outermost 2% of columns so a stray border pixel
            # doesn't disqualify an otherwise clean gutter row
            m = max(1, int(arr.shape[1] * 0.02))
            core = arr[:, m:-m] if arr.shape[1] > 2 * m + 4 else arr
            lo = np.percentile(core, 2, axis=1)
            hi = np.percentile(core, 98, axis=1)
            spread[off:off + sh] = (hi - lo).astype(np.int16)
            med = np.median(core, axis=1, keepdims=True)
            ink[off:off + sh] = (np.abs(core - med) > 40).mean(axis=1).astype(np.float32)
        return spread, ink


# ----------------------------------------------------------------------------
# cut point selection
# ----------------------------------------------------------------------------


FLAT_THRESHOLD = 14   # rows with less tonal spread than this count as a gutter
TEXT_INK_MAX = 0.25   # a row with this little ink on a flat band is caption text


def _flat_mask(spread, ink, page_h):
    """
    Rows that are safe to cut through.

    A row qualifies if it is tonally uniform (a gutter, or the flat part of a
    caption band). Caption blocks are then punched back out: the black band
    between two lines of the same caption is uniform, but cutting there would
    split a sentence across two pages, so the whole block from its first to
    its last line of text is marked no-cut. Cuts can still land in the clean
    band above or below the caption.
    """
    flat = spread <= FLAT_THRESHOLD
    # text = has ink, but only a little, and sitting on a near-uniform band
    text = (~flat) & (ink > 0.002) & (ink <= TEXT_INK_MAX)

    idx = np.flatnonzero(text)
    if idx.size:
        # group text rows into caption blocks; lines of one caption are
        # separated by only a small band of blank rows
        gap = max(20, int(page_h * 0.06))
        breaks = np.flatnonzero(np.diff(idx) > gap)
        starts = np.concatenate(([idx[0]], idx[breaks + 1]))
        ends = np.concatenate((idx[breaks], [idx[-1]]))
        for a, b in zip(starts, ends):
            flat[a:b + 1] = False
    return flat


def choose_cuts(strip, page_h, smart=True, tol_pct=0.35, min_tail_pct=0.35,
                profile=None, max_h=None, log=print):
    """
    Return a list of (y0, y1) page boundaries.

    Cut points are chosen in three tiers:
      1. a clean gutter within +/- tolerance of the target page height
      2. a clean gutter in a wider window, preferring a shorter page over a
         longer one (a short page is always safe, a long one may overflow)
      3. no gutter anywhere (a panel taller than one page) -> cut at the
         least-detailed row available, so the slice goes through flat art
         rather than through a face or a speech bubble

    max_h, if given, is a hard ceiling no page may exceed. Formats with a
    fixed page size (.tbk) need this; every search window is clamped to it and
    a stubby last page is only folded back if the merged page still fits.
    Without it pages can run to about 1.2x page_h, which is the tuned default
    for formats that allow a natural page height.
    """
    total = strip.height
    page_h = max(50, int(page_h))
    if max_h:
        max_h = max(page_h, int(max_h))
    if total <= page_h:
        return [(0, total)]

    if not smart:
        flat = smooth = None
    elif profile is not None:
        flat, smooth = profile
    else:
        spread, ink = strip.row_profile()
        flat = _flat_mask(spread, ink, page_h)
        smooth = _smooth(ink, 15)

    tol = int(page_h * max(0.0, tol_pct))
    wide = int(page_h * 0.55)
    floor = 0.42  # never make a page shorter than this fraction of page_h

    cuts = [0]
    y = 0
    stats = {"gutter": 0, "wide": 0, "forced": 0}

    ceiling = (lambda: total - 1) if not max_h else (lambda: min(total - 1, y + max_h))

    while total - y > page_h:
        target = y + page_h
        cut = None
        top = ceiling()

        if smart and tol > 0:
            lo = max(y + int(page_h * floor), target - tol)
            hi = min(top, target + tol)
            if hi > lo + 2:
                cut = _best_gutter(flat[lo:hi], lo, target)
                if cut is not None:
                    stats["gutter"] += 1

        if smart and cut is None:
            lo = max(y + int(page_h * floor), target - wide)
            hi = min(top, target + int(page_h * 0.15))
            if hi > lo + 2:
                cut = _best_gutter(flat[lo:hi], lo, target)
                if cut is not None:
                    stats["wide"] += 1

        if smart and cut is None:
            # No gutter anywhere: a panel taller than one page. Cut at the
            # least-inked row in a generous window, so the slice goes through
            # the flattest available artwork rather than through a face.
            lo = max(y + int(page_h * floor), target - wide)
            hi = min(top, target + int(page_h * 0.22))
            if hi > lo + 2:
                cut = lo + int(np.argmin(smooth[lo:hi]))
                stats["forced"] += 1

        if cut is None:
            cut = min(target, top)

        cut = max(y + 1, min(int(cut), total))
        if max_h:
            cut = min(cut, y + max_h)
        cuts.append(cut)
        y = cut

    tail = total - y
    if tail < page_h * min_tail_pct and len(cuts) > 1:
        # fold a stubby last page into the previous one, unless that would
        # push the merged page past a hard ceiling
        if not max_h or total - cuts[-2] <= max_h:
            cuts.pop()
            y = cuts[-1]
    cuts.append(total)

    pages = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]
    if smart:
        n = stats["gutter"] + stats["wide"] + stats["forced"]
        log("    cuts: %d clean, %d nearby gutter, %d forced (of %d)"
            % (stats["gutter"], stats["wide"], stats["forced"], n))
    return pages


def _smooth(a, k):
    if k < 2:
        return a.astype(np.float32)
    kernel = np.ones(k, dtype=np.float32) / k
    return np.convolve(a.astype(np.float32), kernel, mode="same")


def _best_gutter(window, lo, target, min_run=6):
    """Centre of the best gutter run: long runs first, then nearest the target."""
    w = np.asarray(window)
    if w.size == 0 or not w.any():
        return None
    # run-length encode the True (flat) stretches
    padded = np.concatenate(([False], w.astype(bool), [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    starts, ends = edges[0::2], edges[1::2]

    best, best_score = None, None
    for a, b in zip(starts, ends):
        length = int(b - a)
        if length < min_run:
            continue
        centre = lo + int(a) + length // 2
        score = (min(length, 40), -abs(centre - target))
        if best_score is None or score > best_score:
            best, best_score = centre, score
    return best


# ----------------------------------------------------------------------------
# output writers
# ----------------------------------------------------------------------------


def fit_page(img, page_w, page_h, mode="none"):
    """
    mode:
      "none"  - leave the page at its natural height (recommended for smart cut)
      "pad"   - pad to exactly page_h so every page is identical. The padding
                copies the page's own top and bottom edge rows, so a page that
                starts on a black band gets black padding, not a white bar.
      "fixed" - scale to exactly page_w x page_h (may distort slightly)
    """
    if mode == "none":
        return img
    if mode == "fixed":
        return img.resize((page_w, page_h), Image.LANCZOS)
    if img.height >= page_h:
        return img

    arr = np.asarray(img.convert("RGB"))
    extra = page_h - arr.shape[0]
    top = extra // 2
    bottom = extra - top
    parts = []
    if top:
        parts.append(np.repeat(arr[:1], top, axis=0))
    parts.append(arr)
    if bottom:
        parts.append(np.repeat(arr[-1:], bottom, axis=0))
    return Image.fromarray(np.concatenate(parts, axis=0))


def _commit(tmp, final):
    """Move a finished file into place, replacing any older one."""
    if os.path.exists(final):
        os.remove(final)
    os.replace(tmp, final)


def _save_one(img, path, quality, grey=False):
    """
    One page to disk.

    `grey` writes a single-channel JPEG instead of a three-channel one: on a
    grey e-ink panel the colour channels are a third of the file and none of
    the picture. Off by default — that is what every existing output was
    written with, and a silent format change is not an improvement.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jpg", ".jpeg"):
        (img.convert("L") if grey else img.convert("RGB")).save(
            path, "JPEG", quality=quality, optimize=True,
            progressive=True, subsampling=0)
    elif ext == ".png":
        (img.convert("L") if grey else img).save(path, "PNG", optimize=True)
    elif ext == ".webp":
        (img.convert("L") if grey else img).save(path, "WEBP",
                                                 quality=quality, method=4)
    else:
        img.save(path)


# ----------------------------------------------------------------------------
# .tbk — the Sticky device format
#
# The device has no JPEG decoder and no zip inflater. A .tbk holds raw
# framebuffer pages at a fixed size, so the firmware seeks to
# dataOffset + N * pageBytes and blits. Everything that affects how it looks
# — scaling, dithering, padding — is decided here, on the PC.
# ----------------------------------------------------------------------------


TBK_W, TBK_H = 480, 800   # the only page size a .tbk may have
TBK_MAGIC = b"TBK1"
TBK_HEADER = 64
TBK_TITLE = 40


def _tbk_title(s):
    """UTF-8, NUL-padded to 40 bytes, never cut mid-character."""
    b = s.encode("utf-8")[:TBK_TITLE]
    while b:
        try:
            b.decode("utf-8")
            break
        except UnicodeDecodeError:
            b = b[:-1]
    return b.ljust(TBK_TITLE, b"\0")


_TBK_PALETTE = None


def _grey_palette():
    """A 4-entry greyscale palette, black first, so quantize() hands back
    indices that are already the 2bpp values the spec asks for."""
    global _TBK_PALETTE
    if _TBK_PALETTE is None:
        pal = Image.new("P", (1, 1))
        levels = [0, 85, 170, 255]
        pal.putpalette(sum(([v, v, v] for v in levels), []) + [0, 0, 0] * (256 - 4))
        _TBK_PALETTE = pal
    return _TBK_PALETTE


def _atkinson(g, levels):
    """
    Atkinson error diffusion — only 6/8 of the error is passed on, which keeps
    line art and lettering crisper than Floyd-Steinberg but clips the extremes,
    so gradients and dense hatching go flat. Worth having, not the default.
    Pure Python and roughly 200x slower than the Pillow path.
    """
    a = g.astype(np.float32).copy()
    h, w = a.shape
    step = 255.0 / (levels - 1)
    out = np.zeros_like(a)
    for y in range(h):
        for x in range(w):
            old = a[y, x]
            new = round(old / step) * step
            out[y, x] = new
            err = (old - new) / 8.0
            if x + 1 < w:
                a[y, x + 1] += err
            if x + 2 < w:
                a[y, x + 2] += err
            if y + 1 < h:
                if x > 0:
                    a[y + 1, x - 1] += err
                a[y + 1, x] += err
                if x + 1 < w:
                    a[y + 1, x + 1] += err
            if y + 2 < h:
                a[y + 2, x] += err
    return np.clip(out, 0, 255).astype(np.uint8)


def _serpentine(g, levels):
    """
    Floyd-Steinberg with the scan direction reversed on every other row.

    Raster order pushes the error the same way down the whole page, and in a
    flat grey that bias organises the dots into faint diagonal worms and
    horizontal banding. Alternating the direction cancels it; the kernel and
    the weights are exactly Floyd-Steinberg's.

    Measured on four real interior pages: tone error unchanged (5.5 against
    5.4), directional bias down 29x (0.004 against 0.115).

    WHY THIS IS STILL A PYTHON LOOP, and what was done about it. Error
    diffusion is serial by construction: pixel x cannot be quantised until
    the error from x-1 has landed on it. Serpentine is worse than plain
    Floyd-Steinberg in this respect -- the usual wavefront trick (all pixels
    on 2y+x are independent) needs one scan direction, and alternating rows
    break the ordering, so there is no diagonal to vectorise along either.
    What IS bulk work is the error pushed DOWN: the next row is written but
    never read back until this row is finished, so those three additions a
    pixel come out of the inner loop and happen once a row in numpy.

    Bit-exactness is not incidental here, it is the reason the shifts are
    added in the order they are: 1/16, then 5/16, then 3/16, which is the
    order the scalar loop reached each target in under BOTH scan directions.
    Float addition is not associative, so any other order would move pixels.
    The accumulator is float64 because the list version accumulated in
    Python floats, which are doubles. `rendertest.py` asserts the output is
    byte-identical to the loop this replaced.
    """
    a = g.astype(np.float32)
    h, w = a.shape
    step = 255.0 / (levels - 1)
    out = np.zeros((h, w), dtype=np.uint8)
    cur = a[0].tolist()
    for y in range(h):
        nxt = a[y + 1].astype(np.float64) if y + 1 < h else None
        # `row` is a LIST, not out[y]. Storing a pixel into an ndarray costs
        # several times what a list store does, and this runs 384,000 times
        # a page -- the same reason `cur` was a list already. The row is
        # handed to numpy once, at the end.
        row = [0] * w
        d = 1 if y % 2 == 0 else -1
        rng = range(w) if d == 1 else range(w - 1, -1, -1)
        err = [0.0] * w
        for x in rng:
            old = cur[x]
            new = round(old / step) * step
            if new < 0.0:
                new = 0.0
            elif new > 255.0:
                new = 255.0
            row[x] = int(new)
            e = old - new
            err[x] = e
            nx = x + d
            if 0 <= nx < w:
                cur[nx] += e * 0.4375
        out[y] = row
        if nxt is None:
            break
        ea = np.asarray(err, dtype=np.float64)
        if d == 1:
            nxt[1:] += ea[:-1] * 0.0625
            nxt += ea * 0.3125
            nxt[:-1] += ea[1:] * 0.1875
        else:
            nxt[:-1] += ea[1:] * 0.0625
            nxt += ea * 0.3125
            nxt[1:] += ea[:-1] * 0.1875
        cur = nxt.tolist()
    return out


def sharpen_lines(img, amount=1.0):
    """
    Unsharp after the downscale, before the dither.

    At 1 bit a line is either there or it is not, and resampling a 1067px scan
    to 480 softens strokes just enough for the dither to break them. Measured
    on four real pages: line survival 86% -> 90%, at the cost of about three
    points of tone error. Off by default; it changes every page it touches.
    """
    if amount <= 0:
        return img
    from PIL import ImageFilter
    return img.filter(ImageFilter.UnsharpMask(
        radius=1.2, percent=int(round(amount * 110)), threshold=2))


def protect_ink(values, source, levels):
    """
    Put the solid ink back after the dither.

    Error diffusion spends black on reproducing grey, and takes it from the
    edges of a black line to do so. This forces the pixels the SOURCE says were
    solid ink back to black, and solid paper back to white; everything between
    is left to the dither, so tone is not otherwise touched.

    Line survival 86% -> 97%, the crispest of anything measured, at roughly
    double the tone error. A trade, not a free win.
    """
    a = np.asarray(source)
    top = levels - 1
    values[a < 90] = 0
    values[a > 240] = top
    return values


def quantise_page(img, bpp, dither="fs", sharpen=0.0, ink_protect=False):
    """
    Return a uint8 array of pixel *values*: 0/1 for 1bpp, 0..3 for 2bpp,
    with 0 = black and the top value = white, matching the .tbk spec.
    """
    g = img.convert("L")
    if sharpen:
        g = sharpen_lines(g, sharpen)
    levels = 2 if bpp == 1 else 4
    if dither == "atkinson":
        a = _atkinson(np.asarray(g), levels)
        v = (a.astype(np.uint16) * (levels - 1) // 255).astype(np.uint8)
    elif dither == "serpentine":
        a = _serpentine(np.asarray(g), levels)
        v = (a.astype(np.uint16) * (levels - 1) // 255).astype(np.uint8)
    elif dither == "none":
        a = np.asarray(g).astype(np.uint16)
        v = ((a * (levels - 1) + 127) // 255).astype(np.uint8)
    elif bpp == 1:
        # Floyd-Steinberg, via Pillow's C implementation
        v = np.asarray(g.convert("1", dither=Image.Dither.FLOYDSTEINBERG),
                       dtype=np.uint8)
    else:
        q = g.convert("RGB").quantize(palette=_grey_palette(),
                                      dither=Image.Dither.FLOYDSTEINBERG)
        v = np.asarray(q, dtype=np.uint8)
    if ink_protect:
        # Against the SHARPENED page, so the two settings agree about where
        # the ink is rather than one undoing the other.
        v = protect_ink(v.copy(), g, levels)
    return v


def pack_page(vals, bpp):
    """Pack pixel values into the device's framebuffer layout."""
    if bpp == 1:
        # MSB first, 1 = white, 0 = black
        return np.packbits(vals.astype(bool), axis=1, bitorder="big").tobytes()
    # 4 pixels per byte, high bits first, 0 = black .. 3 = white
    h, w = vals.shape
    if w % 4:
        vals = np.pad(vals, ((0, 0), (0, 4 - w % 4)), constant_values=3)
    q = vals.reshape(h, -1, 4).astype(np.uint8)
    return (q[:, :, 0] << 6 | q[:, :, 1] << 4 | q[:, :, 2] << 2 | q[:, :, 3]).tobytes()


def fit_tbk(img, page_w, page_h, flat_pad=False):
    """
    Force a page to exactly page_w x page_h.

    Too tall (only possible when the cutter was allowed to reach past the
    ceiling for a clean gutter) -> scale down, keeping aspect.
    Too short -> pad. Padding copies the page's own edge rows, so a page that
    starts on a black band does not gain white bars.

    flat_pad changes only WHAT the padding is made of, never how much there
    is. Repeating the edge row copies its detail too, so a row crossing a
    tree line or a crowd is smeared down the page in vertical streaks -- the
    thing that reads as the picture having been dragged. With flat_pad the
    band is the MEDIAN tone of that edge row instead: same colour, so a black
    page still gets a black band, but no stripes.
    """
    if img.height > page_h or img.width > page_w:
        s = min(page_w / float(img.width), page_h / float(img.height))
        img = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))),
                         Image.LANCZOS)
    a = np.asarray(img.convert("L"))
    if a.shape[1] != page_w:
        extra = page_w - a.shape[1]
        left, right = extra // 2, extra - extra // 2
        parts = []
        if left:
            parts.append(np.repeat(a[:, :1], left, axis=1))
        parts.append(a)
        if right:
            parts.append(np.repeat(a[:, -1:], right, axis=1))
        a = np.concatenate(parts, axis=1)
    if a.shape[0] != page_h:
        extra = page_h - a.shape[0]
        top, bottom = extra // 2, extra - extra // 2
        edge_top = (np.full((1, a.shape[1]), int(np.median(a[0])), dtype=a.dtype)
                    if flat_pad else a[:1])
        edge_bot = (np.full((1, a.shape[1]), int(np.median(a[-1])), dtype=a.dtype)
                    if flat_pad else a[-1:])
        parts = []
        if top:
            parts.append(np.repeat(edge_top, top, axis=0))
        parts.append(a)
        if bottom:
            parts.append(np.repeat(edge_bot, bottom, axis=0))
        a = np.concatenate(parts, axis=0)
    return Image.fromarray(a)


# --- picture adjustments -----------------------------------------------------
#
# A photo that looks fine on a monitor often reads as mud on the panel: there
# are two levels, and whatever the dither cannot resolve collapses into one of
# them. These are the fewest controls that actually rescue one.
#
# Order is deliberate. Geometry first, so the crop box you dragged is a box in
# the picture you were looking at. Auto-levels before the manual sliders, so
# those are a nudge on top rather than a fight with it. Gamma after contrast,
# because gamma is what brings back the midtones contrast just crushed. And
# sharpening dead last, AFTER the downscale -- sharpening a 4000px photo and
# then throwing away 94% of its pixels does almost nothing.

ADJUST_DEFAULT = {
    "rotate": 0,        # quarter turns clockwise: 0, 90, 180, 270
    "tilt": 0.0,        # fine straightening, degrees, frame kept
    "crop": None,       # (l, t, r, b) as fractions of the rotated picture
    "auto": False,      # stretch the histogram to full range first
    "brightness": 1.0,
    "contrast": 1.0,
    "gamma": 1.0,       # >1 lifts midtones -- the rescue for a dark photo
    "sharpen": 0.0,     # unsharp amount, applied after the resize
}


def clean_adjust(adj):
    """Take only known keys, and only sane values. Settings files are edited
    by hand and carried between versions."""
    a = dict(ADJUST_DEFAULT)
    for k, v in (adj or {}).items():
        if k in a:
            a[k] = v
    try:
        a["rotate"] = int(a["rotate"]) % 360 // 90 * 90
        a["tilt"] = max(-45.0, min(45.0, float(a["tilt"])))
        a["brightness"] = max(0.1, min(4.0, float(a["brightness"])))
        a["contrast"] = max(0.1, min(4.0, float(a["contrast"])))
        a["gamma"] = max(0.2, min(5.0, float(a["gamma"])))
        a["sharpen"] = max(0.0, min(3.0, float(a["sharpen"])))
        a["auto"] = bool(a["auto"])
    except (TypeError, ValueError):
        return dict(ADJUST_DEFAULT)
    if a["crop"]:
        try:
            l, t, r, b = (max(0.0, min(1.0, float(x))) for x in a["crop"])
        except (TypeError, ValueError):
            l = t = r = b = 0.0
        a["crop"] = (l, t, r, b) if (r - l) > 0.01 and (b - t) > 0.01 else None
    return a


def is_plain(adj):
    """True when the adjustment does nothing at all. The untouched path then
    runs exactly the code it ran before any of this existed, so a wallpaper
    you never edited is byte-identical to the one you made last week."""
    a = clean_adjust(adj)
    return (a["rotate"] == 0 and abs(a["tilt"]) < 0.01 and a["crop"] is None
            and not a["auto"] and abs(a["brightness"] - 1) < 1e-6
            and abs(a["contrast"] - 1) < 1e-6 and abs(a["gamma"] - 1) < 1e-6
            and a["sharpen"] <= 0)


def adjust_geometry(im, adj):
    """Quarter turns, fine straightening, then crop."""
    a = clean_adjust(adj)
    g = im
    if a["rotate"]:
        g = g.rotate(-a["rotate"], expand=True)     # negative = clockwise
    if abs(a["tilt"]) >= 0.01:
        # expand=False on purpose: straightening a horizon should not grow the
        # frame and hand back four white corners. Crop hides the wedges.
        g = g.rotate(a["tilt"], resample=Image.BICUBIC, expand=False,
                     fillcolor=255)
    if a["crop"]:
        l, t, r, b = a["crop"]
        w, h = g.size
        x0, y0 = int(round(l * w)), int(round(t * h))
        x1, y1 = int(round(r * w)), int(round(b * h))
        g = g.crop((x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)))
    return g


def adjust_tone(g, adj):
    """Levels and tone, on the full-size greyscale before the resize, so the
    resample averages corrected pixels rather than correcting averaged ones."""
    from PIL import ImageEnhance, ImageOps
    a = clean_adjust(adj)
    if g.mode != "L":
        g = g.convert("L")
    if a["auto"]:
        g = ImageOps.autocontrast(g, cutoff=0.5)
    if abs(a["brightness"] - 1) > 1e-6:
        g = ImageEnhance.Brightness(g).enhance(a["brightness"])
    if abs(a["contrast"] - 1) > 1e-6:
        g = ImageEnhance.Contrast(g).enhance(a["contrast"])
    if abs(a["gamma"] - 1) > 1e-6:
        inv = 1.0 / a["gamma"]
        lut = [min(255, int(round(255.0 * ((v / 255.0) ** inv))))
               for v in range(256)]
        g = g.point(lut)
    return g


def adjust_sharpen(g, adj):
    """After the resize, never before."""
    from PIL import ImageFilter
    a = clean_adjust(adj)
    if a["sharpen"] > 0:
        g = g.filter(ImageFilter.UnsharpMask(
            radius=1.5, percent=int(round(a["sharpen"] * 100)), threshold=2))
    return g


def adjust_summary(adj):
    """One line for the GUI, so an edit is never invisible."""
    a = clean_adjust(adj)
    bits = []
    if a["rotate"]:
        bits.append("%d\u00b0" % a["rotate"])
    if abs(a["tilt"]) >= 0.01:
        bits.append("tilt %+.1f\u00b0" % a["tilt"])
    if a["crop"]:
        l, t, r, b = a["crop"]
        bits.append("crop %d%%" % int(round((r - l) * (b - t) * 100)))
    if a["auto"]:
        bits.append("auto-levels")
    for name, key in (("bright", "brightness"), ("contrast", "contrast"),
                      ("gamma", "gamma")):
        if abs(a[key] - 1) > 1e-6:
            bits.append("%s %.2f" % (name, a[key]))
    if a["sharpen"] > 0:
        bits.append("sharpen %.1f" % a["sharpen"])
    return ", ".join(bits) if bits else "none"


# --- cover pages -------------------------------------------------------------
#
# A cover is simply page 1 of the book. That needs nothing from the firmware:
# the reader opens on it, a turn moves past it, and the file stays exactly the
# shape make_tbk.py produces. Storing it as metadata instead would have meant
# a firmware patch before anything could show it.


COVER_BYTES = 480 * 800 // 8        # 48,000 — always 1 bpp, whatever the pages are
COVER_DATA_OFFSET = 64 + COVER_BYTES  # 48,064


def cover_block(im, adjust=None):
    """
    Pack a cover exactly as the .tbk cover spec asks for.

    Greyscale, aspect-fit into 480x800 with Lanczos, centred on a *white*
    canvas (not cropped to fill — a cover with its title sliced off is worse
    than one with margins), Floyd-Steinberg to 1 bpp, no contrast stretch.
    Same bit layout as a page: MSB first, 1 = white, 60 bytes a row.

    `adjust` is the editor's output. Untouched, this runs the spec's own path
    unchanged; the contrast stretch the spec forbids stays something you have
    to ask for by hand.
    """
    W, H = 480, 800
    plain = is_plain(adjust)
    g = im.convert("L")
    if not plain:
        g = adjust_tone(adjust_geometry(g, adjust), adjust)
    s = min(W / float(g.width), H / float(g.height))
    nw, nh = max(1, int(round(g.width * s))), max(1, int(round(g.height * s)))
    canvas = Image.new("L", (W, H), 255)
    canvas.paste(g.resize((nw, nh), Image.LANCZOS), ((W - nw) // 2, (H - nh) // 2))
    if not plain:
        canvas = adjust_sharpen(canvas, adjust)
    bw = np.asarray(canvas.convert("1"), dtype=bool)
    data = np.packbits(bw, axis=1, bitorder="big").tobytes()
    if len(data) != COVER_BYTES:
        raise ValueError("cover packed to %d bytes, expected %d"
                         % (len(data), COVER_BYTES))
    return data


COVER_URL_TIMEOUT = 20
COVER_URL_MAX = 25 * 1024 * 1024      # a cover is a picture, not a download


def is_url(text):
    return str(text).strip().lower().startswith(("http://", "https://"))


def download_image(url, log=print):
    """
    Fetch a cover from a link.

    Read in chunks against a ceiling rather than in one gulp: a mistyped link
    can point at anything, and a converter should not sit there pulling a
    gigabyte. Anything Pillow cannot open is reported as such — a URL that
    returns an HTML page instead of an image is the common case.
    """
    req = urllib.request.Request(url, headers={
        # some hosts refuse the default urllib agent outright
        "User-Agent": "Mozilla/5.0 (compatible; StripSlicer/1.0)",
        "Accept": "image/*,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=COVER_URL_TIMEOUT) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip()
        buf = io.BytesIO()
        while True:
            chunk = r.read(64 * 1024)
            if not chunk:
                break
            buf.write(chunk)
            if buf.tell() > COVER_URL_MAX:
                raise ValueError("larger than %d MB — is that link really an image?"
                                 % (COVER_URL_MAX // (1024 * 1024)))
    buf.seek(0)
    try:
        im = Image.open(buf)
        im.load()
    except Exception:
        raise ValueError("that link returned %s, not an image"
                         % (ctype or "something Pillow cannot read"))
    log("Cover: downloaded %s (%s, %d x %d)"
        % (url.rsplit("/", 1)[-1][:40] or url, ctype or "unknown type",
           im.width, im.height))
    return im.convert("L")


def load_cover(path, page_w, page_h, page_no=1, log=print):
    """
    Read a cover from a picture, a .cbz, or a folder of images.

    A library is mostly .cbz, so requiring a loose image file to set a cover
    would mean unzipping one by hand. Point at an archive and the page is taken
    from inside it — page 1 by default, which for a manga volume is the cover.
    """
    try:
        if is_url(path):
            return download_image(path.strip(), log=log)
        if os.path.isdir(path):
            names = list_images(path)
            if not names:
                raise ValueError("no images in that folder")
            n = min(max(1, int(page_no)), len(names)) - 1
            with Image.open(names[n]) as c:
                im = c.convert("L").copy()
            log("Cover: %s, page %d of %d"
                % (os.path.basename(path.rstrip("/\\")), n + 1, len(names)))
        elif path.lower().endswith(ARCHIVE_EXTS):
            with zipfile.ZipFile(path) as z:
                names = [e for e in z.namelist()
                         if e.lower().endswith(IMAGE_EXTS) and not e.endswith("/")
                         and not os.path.basename(e).startswith((".", "__"))]
                if not names:
                    raise ValueError("no images in that archive")
                names.sort(key=natural_path_key)
                n = min(max(1, int(page_no)), len(names)) - 1
                with Image.open(io.BytesIO(z.read(names[n]))) as c:
                    im = c.convert("L").copy()
            log("Cover: %s, page %d of %d (%s)"
                % (os.path.basename(path), n + 1, len(names),
                   os.path.basename(names[n])))
        else:
            with Image.open(path) as c:
                im = c.convert("L").copy()
            log("Cover: %s" % os.path.basename(path))
    except Exception as e:
        log("Cover: could not read %s (%s) — falling back to page 1 of the book"
            % (os.path.basename(path), e))
        return None
    im.load()
    return im


class TbkWriter:
    """
    Streaming .tbk writer. pageCount is not known until the end, so it is
    written as zero and patched in place on close.
    """

    def __init__(self, path, title, width=480, height=800, bpp=2,
                 rtl=False, dither="fs", cover=None, auto_cover=True,
                 sidecar=True, log=None, sharpen=0.0, ink_protect=False,
                 flat_pad=False):
        if bpp not in (1, 2):
            raise ValueError("bpp must be 1 or 2")
        self.path = path
        self.flat_pad = bool(flat_pad)
        # Both copies, on purpose. The sidecar wins wherever the firmware
        # reads one and can be swapped without rewriting the book; the
        # embedded block travels with the file when it is moved or renamed,
        # and is the only one an older build can see.
        self.sidecar = bool(sidecar)
        self.log = log
        self.width = int(width)
        self.height = int(height)
        self.bpp = int(bpp)
        self.dither = dither
        self.sharpen = sharpen
        self.ink_protect = ink_protect
        self.page_bytes = self.width * self.height * self.bpp // 8
        # A cover sits between the header and page 0. flags bit 1 and
        # dataOffset must agree: the firmware drops the flag if bit 1 is set
        # but dataOffset is too small, because believing an impossible claim
        # would read page 0 out of the middle of the cover.
        # A cover is written unless it is switched off: either the supplied
        # image, or page 1 of the book. Page 1 is not known when the header is
        # written, so the slot is reserved now and filled at close — the same
        # seek-back that already patches pageCount.
        self.cover = cover
        self.auto_cover = auto_cover and cover is None
        self.want_cover = cover is not None or self.auto_cover
        self._first_page = None
        self.cover_used = None
        self.data_offset = COVER_DATA_OFFSET if self.want_cover else TBK_HEADER
        self.count = 0
        self.closed = False
        # Written to a scratch name and renamed only once the file is whole,
        # so an interrupted run never leaves something that looks finished.
        self.tmp = path + ".part"
        self.f = open(self.tmp, "wb")
        head = bytearray(TBK_HEADER)
        head[0:4] = TBK_MAGIC
        head[4:6] = self.width.to_bytes(2, "little")
        head[6:8] = self.height.to_bytes(2, "little")
        head[8] = self.bpp
        head[9] = (1 if rtl else 0) | (2 if self.want_cover else 0)
        head[10:12] = (0).to_bytes(2, "little")
        head[12:16] = (0).to_bytes(4, "little")          # pageCount, patched later
        head[16:20] = self.page_bytes.to_bytes(4, "little")
        head[20:24] = self.data_offset.to_bytes(4, "little")
        head[24:24 + TBK_TITLE] = _tbk_title(title)
        self.f.write(bytes(head))
        if self.want_cover:
            # reserved now, backfilled at close
            self.f.write(cover if cover else b"\x00" * COVER_BYTES)

    def add_page(self, img):
        page = fit_tbk(img, self.width, self.height, flat_pad=self.flat_pad)
        if self.auto_cover and self.cover is None:
            a = np.asarray(page)
            if self._first_page is None:
                self._first_page = page.copy()          # fallback if all blank
            if int(a.max()) - int(a.min()) >= 12:       # skip a blank opening page
                self.cover = cover_block(page)
        data = pack_page(quantise_page(page, self.bpp, self.dither,
                                       sharpen=self.sharpen,
                                       ink_protect=self.ink_protect), self.bpp)
        if len(data) != self.page_bytes:
            raise ValueError("page packed to %d bytes, expected %d"
                             % (len(data), self.page_bytes))
        self.f.write(data)
        self.count += 1

    def close(self):
        if self.closed:
            return
        self.closed = True
        block = None
        if self.want_cover:
            block = self.cover
            if block is None and self._first_page is not None:
                block = cover_block(self._first_page)   # every page was blank
            if block:
                self.f.seek(TBK_HEADER)
                self.f.write(block)
        # What this book's cover actually turned out to be, so a series can
        # share the first one instead of every chapter carrying its own.
        self.cover_used = block
        self.f.seek(12)
        self.f.write(self.count.to_bytes(4, "little"))
        self.f.close()
        _commit(self.tmp, self.path)
        # After the book is committed, so a sidecar can never turn up beside a
        # book that failed to finish and claim to be its cover.
        if block and self.sidecar:
            write_cover_sidecar(self.path, block, log=self.log)


class StreamingPDF:
    """
    Minimal PDF writer that appends one page at a time.

    Each page is JPEG-compressed and embedded raw (DCTDecode), so only the
    page being written is ever in memory. Pillow's PDF export needs every
    page held open at once, which is fine for a 30-page chapter and not fine
    for a 400-page volume.

    Page boxes are sized at 100 dpi, matching what Pillow produced before, so
    existing output is unchanged in size on screen.
    """

    DPI = 100.0

    def __init__(self, path, quality=90):
        self.path = path
        self.quality = quality
        self.f = open(path, "wb")
        self.offsets = {}
        self.page_ids = []
        self.bookmarks = []      # (title, page object id)
        self.next_id = 1
        self.closed = False
        self.f.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        self.pages_id = self._reserve()

    # -- object plumbing --

    def _reserve(self):
        n = self.next_id
        self.next_id += 1
        return n

    def _begin(self, obj_id):
        self.offsets[obj_id] = self.f.tell()
        self.f.write(b"%d 0 obj\n" % obj_id)

    def _obj(self, body):
        oid = self._reserve()
        self._begin(oid)
        self.f.write(body)
        self.f.write(b"\nendobj\n")
        return oid

    @staticmethod
    def _text(s):
        """PDF string, UTF-16BE hex so any title survives."""
        return b"<FEFF" + s.encode("utf-16-be").hex().upper().encode("ascii") + b">"

    @staticmethod
    def _num(v):
        return ("%.2f" % v).encode("ascii")

    # -- writing --

    def bookmark(self, title):
        """Mark the next page added as the start of a named section."""
        self._pending_bookmark = title

    def add_page(self, img):
        rgb = img.convert("RGB")
        buf = io.BytesIO()
        # baseline, not progressive: DCTDecode is happiest with baseline JPEG
        rgb.save(buf, "JPEG", quality=self.quality, optimize=True,
                 progressive=False, subsampling=0)
        if rgb is not img:
            rgb.close()
        data = buf.getvalue()
        w, h = img.size
        pw, ph = w * 72.0 / self.DPI, h * 72.0 / self.DPI

        img_id = self._obj(
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            b"/Length %d >>\nstream\n" % (w, h, len(data))
            + data + b"\nendstream")

        content = b"q " + self._num(pw) + b" 0 0 " + self._num(ph) + b" 0 0 cm /Im Do Q"
        cont_id = self._obj(b"<< /Length %d >>\nstream\n" % len(content)
                            + content + b"\nendstream")

        page_id = self._obj(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 " % self.pages_id
            + self._num(pw) + b" " + self._num(ph)
            + b"] /Resources << /XObject << /Im %d 0 R >> >> /Contents %d 0 R >>"
            % (img_id, cont_id))
        self.page_ids.append(page_id)

        pending = getattr(self, "_pending_bookmark", None)
        if pending:
            self.bookmarks.append((pending, page_id))
            self._pending_bookmark = None

    def close(self):
        if self.closed:
            return
        self.closed = True

        kids = b" ".join(b"%d 0 R" % p for p in self.page_ids)
        self._begin(self.pages_id)
        self.f.write(b"<< /Type /Pages /Count %d /Kids [%s] >>\nendobj\n"
                     % (len(self.page_ids), kids))

        outlines_id = None
        if self.bookmarks:
            outlines_id = self._reserve()
            item_ids = [self._reserve() for _ in self.bookmarks]
            last = len(item_ids) - 1
            for i, (title, page_id) in enumerate(self.bookmarks):
                self._begin(item_ids[i])
                body = (b"<< /Title " + self._text(title)
                        + b" /Parent %d 0 R /Dest [%d 0 R /Fit]" % (outlines_id, page_id))
                if i > 0:
                    body += b" /Prev %d 0 R" % item_ids[i - 1]
                if i < last:
                    body += b" /Next %d 0 R" % item_ids[i + 1]
                self.f.write(body + b" >>\nendobj\n")
            self._begin(outlines_id)
            self.f.write(b"<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>\nendobj\n"
                         % (item_ids[0], item_ids[last], len(item_ids)))

        cat = b"<< /Type /Catalog /Pages %d 0 R" % self.pages_id
        if outlines_id:
            cat += b" /Outlines %d 0 R /PageMode /UseOutlines" % outlines_id
        cat_id = self._obj(cat + b" >>")

        xref_off = self.f.tell()
        n = self.next_id
        self.f.write(b"xref\n0 %d\n0000000000 65535 f \n" % n)
        for i in range(1, n):
            self.f.write(b"%010d 00000 n \n" % self.offsets.get(i, 0))
        self.f.write(b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                     % (n, cat_id, xref_off))
        self.f.close()


# ----------------------------------------------------------------------------
# volume planning
# ----------------------------------------------------------------------------


# "Chapter", "Ch.", "Episode", "Ep", "#" — whatever precedes the number that
# actually means the chapter.
_CH_MARK_RE = re.compile(
    r"(?:\b(?:chapters?|chaps?|ch|episodes?|epis|eps?)\b\s*\.?\s*|#\s*)"
    r"(\d+(?:\.\d+)?)", re.I)
_CH_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def chapter_number(name):
    """
    The chapter's number, decimals included: 'Chapter 100.5' -> 100.5.

    Two things this has to get right, both learned from real libraries:

    * a .5 is a real chapter number, not a chapter 5. Taking the last run of
      digits turned 100.5 into 5, which put it out of order, which failed the
      "are these numbered sensibly" check, which silently dropped the whole
      series back to positional numbering — and made volume RANGES match
      nothing at all.
    * "Chapter 100v2" is a re-release of 100, not chapter 2. A number that
      follows a chapter marker beats a number that merely comes last.

    Returns a float when it has a fraction, an int otherwise, so ordinary
    chapters keep formatting as ordinary chapters.
    """
    marks = _CH_MARK_RE.findall(name)
    text = marks[-1] if marks else None
    if text is None:
        nums = _CH_NUM_RE.findall(name)
        if not nums:
            return None
        text = nums[-1]
    try:
        val = float(text)
    except ValueError:
        return None
    return int(val) if val == int(val) else val


def format_chapter_number(number, width=3):
    """`7` -> '007', `100.5` -> '100.5'. A fraction is never zero-padded into
    something unreadable."""
    if isinstance(number, float) and number != int(number):
        whole = int(number)
        frac = ("%s" % round(number - whole, 3)).lstrip("0")
        return "%s%s" % (str(whole).zfill(width), frac)
    return str(int(number)).zfill(width)


def pad_name(name, width):
    """Zero-pad digit runs so plain alphabetical sorting matches reading order."""
    return re.sub(r"\d+", lambda m: m.group(0).zfill(width), name)


def safe_name(name):
    """Strip characters Windows will not accept in a file or folder name."""
    return re.sub(r'[\\/:*?"<>|]', "", name).strip().rstrip(".") or "untitled"


# The Sticky's book list copies a filename into char file[40] with
# strncpy(..., 39) and then reopens the book by that name. A longer name is
# silently truncated, so the book appears in the list and then fails to open.
# 39 characters total, ".tbk" included.
# Filenames used to be capped at 39 characters, from an older firmware's
# char file[40]. The documented rule is now the whole absolute path in 127
# bytes (see card_path_check), so a name is only sanitised here, not cut —
# cutting one produced "What Happens Inside the Volume 1.tbk" for a path that
# was 52 bytes and perfectly legal.
TBK_NAME_MAX = 110

# bookui::MAX_BOOKS — the reader's list is a fixed array of eight.
TBK_MAX_BOOKS = 8


def device_book_name(label, series):
    """
    Drop the series from a device FILENAME when the folder already carries it.

    A library file is called "The Elusive Samurai Volume 1.cbz" so it means
    something on its own. On the card it lives in a folder of that name, and
    the device caps filenames at 39 characters — "What Happens Inside the
    Dungeon Volume 1.tbk" is 44 and gets shortened to "What Happens Inside
    the Volume 1.tbk", which is worse than useless. The header title keeps the
    full name, because a flat book list has no folder to lean on.
    """
    if not series:
        return label
    s = safe_name(series).strip()
    l = str(label).strip()
    if s and len(l) > len(s) and l[:len(s)].lower() == s.lower():
        rest = l[len(s):].lstrip(" -\u2013\u2014_")
        if rest:
            return rest
    return label


def tbk_filename(label, ext=".tbk", limit=TBK_NAME_MAX):
    """
    Shorten a volume label so the device can reopen it.

    The trailing "Volume N" is what tells two files apart, so it is kept whole
    and the series name gives way — on a word boundary where one is near
    enough. The full label still goes in the header title, which is what the
    reader actually shows.
    """
    label = safe_name(label)
    room = limit - len(ext)
    if len(label) <= room:
        return label + ext
    m = re.search(r"\s+(Volume\s+\d+)$", label)
    tail = " " + m.group(1) if m else ""
    head = label[:m.start()] if m else label
    keep = room - len(tail)
    if keep < 8:                       # tail alone is near the limit: hard cut
        return (label[:room]).strip() + ext
    cut = head[:keep].rstrip()
    space = cut.rfind(" ")
    if space >= keep - 12 and space > 0:
        cut = cut[:space]              # prefer a whole word
    return (cut.rstrip() + tail) + ext


def assign_chapter_numbers(names, log=print):
    """
    Give every chapter a number, whether or not its name has one.

    Plenty of long-strips arrive as 'Prologue', 'Side Story', 'Season 2 start'
    or just a bare title. When the names do not carry a clean, unique,
    already-in-order set of numbers, position in reading order is used instead
    — so volumes and chapter folders still come out numbered and sorted.

    Returns (numbers, from_names).
    """
    nums = [chapter_number(n) for n in names]
    known = [n for n in nums if n is not None]
    if (len(known) == len(names) and len(set(known)) == len(known)
            and known == sorted(known)):
        return nums, True
    if known:
        log("    note: chapter names are not consistently numbered — "
            "numbering by reading order instead")
    return list(range(1, len(names) + 1)), False


def chapter_label(name, number, width, from_names):
    """
    Folder name for a chapter inside a volume.

    When the number came from the name, 'Chapter 007' says everything. When it
    did not, the name is the only real information there is, so it leads and
    the number is only there to keep the order: '003 Prologue'.
    """
    n = format_chapter_number(number, width)
    if from_names:
        return "Chapter %s" % n
    return safe_name("%s %s" % (n, name))


def ranges_can_apply(names):
    """
    Whether volume ranges can mean anything for these chapter names.

    Ranges are read against chapter numbers. When the names cannot be numbered
    cleanly the app falls back to numbering by reading position — at which
    point "90-100" matches nothing and every chapter lands in one leftover
    volume. That used to happen silently. Returns (ok, why, offending names).
    """
    nums = [chapter_number(n) for n in names]
    missing = [n for n, x in zip(names, nums) if x is None]
    if missing:
        return False, "no number in the name", missing[:6]
    seen, dupes = {}, []
    for n, x in zip(names, nums):
        if x in seen:
            dupes.append("%s and %s (both %s)" % (seen[x], n, x))
        seen[x] = n
    if dupes:
        return False, "two chapters with the same number", dupes[:6]
    out = [names[i] for i in range(1, len(nums)) if nums[i] < nums[i - 1]]
    if out:
        return False, "chapters are not in ascending order", out[:6]
    return True, "", []


def parse_ranges(text):
    """
    '1-12, 13-25, 26-' -> [(1, 12), (13, 25), (26, None)]
    A bare number is a one-chapter volume. None as the end means open-ended.

    Shorthand: TWO OR MORE bare numbers with no dash anywhere are volume
    STARTS -- '1, 6, 13' -> [(1, 5), (6, 12), (13, None)]. Typing forty
    ranges for a 200-chapter series is busywork; typing the forty first
    chapters is not. Each volume runs to just before the next start, so
    extras (5.5) still follow their parent chapter exactly as in range
    mode. A SINGLE bare number keeps its old meaning, a one-chapter
    volume, and a dash anywhere keeps full range mode.
    """
    parts = [p.strip() for p in re.split(r"[,;\n]", text or "") if p.strip()]
    if len(parts) >= 2 and all(p.isdigit() for p in parts):
        starts = [int(p) for p in parts]
        bad = [(a, b) for a, b in zip(starts, starts[1:]) if b <= a]
        if bad:
            raise ValueError("volume starts must increase, but %d comes "
                             "after %d" % (bad[0][1], bad[0][0]))
        return ([(a, b - 1) for a, b in zip(starts, starts[1:])]
                + [(starts[-1], None)])
    out = []
    for part in parts:
        m = re.match(r"^(\d+)\s*(?:-|–|to)\s*(\d*)$", part)
        if m:
            out.append((int(m.group(1)), int(m.group(2)) if m.group(2) else None))
        elif part.isdigit():
            out.append((int(part), int(part)))
        else:
            raise ValueError("cannot read volume range %r" % part)
    if not out:
        raise ValueError("no volume ranges given")
    return out


def plan_volumes(names, mode, per_volume=10, ranges_text="", numbers=None, log=print):
    """
    Work out which volume each chapter belongs to.

    Returns (order, volumes) where order[i] is an index into `names` and
    volumes[i] is the 1-based volume that chapter goes in. `numbers` is the
    chapter number list from assign_chapter_numbers; range endpoints are read
    against it, so ranges work on position when the names carry no numbers.
    """
    n = len(names)
    if numbers is None:
        numbers = list(range(1, n + 1))

    if mode == "count":
        per = max(1, int(per_volume))
        return list(range(n)), [i // per + 1 for i in range(n)]

    if mode == "ranges":
        ranges = parse_ranges(ranges_text)
        assigned = []
        orphans = []
        for i in range(n):
            num = numbers[i]
            vol = None
            for k, (a, b) in enumerate(ranges):
                # An endpoint means "through chapter b and its extras", so
                # 90-100 takes 100.5. A .5 is an omake sitting after 100, not
                # a chapter of its own, and stranding it in a volume by itself
                # is nobody's intent when they type 90-100, 101-.
                if num >= a and (b is None or num < b + 1):
                    vol = k + 1
                    break
            if vol is None:
                orphans.append(i)
            else:
                assigned.append((vol, i))
        if orphans:
            extra = len(ranges) + 1
            log("    note: %d chapter(s) fall outside every range -> volume %d"
                % (len(orphans), extra))
            assigned.extend((extra, i) for i in orphans)
        assigned.sort(key=lambda t: (t[0], t[1]))
        # a range that matches nothing must not leave a hole in the numbering,
        # so renumber what is left 1, 2, 3 ... in reading order
        dense, seen = [], {}
        for v, _ in assigned:
            if v not in seen:
                seen[v] = len(seen) + 1
            dense.append(seen[v])
        return [i for _, i in assigned], dense

    raise ValueError("unknown volume mode: %s" % mode)


# ----------------------------------------------------------------------------
# output sinks
#
# Both sinks take the same calls, so process_chapter does not care whether it
# is writing one file per chapter or filling a volume. Pages are handed over
# one at a time and never accumulate.
# ----------------------------------------------------------------------------


class ChapterSink:
    """One output file (or folder) per chapter — the original behaviour."""

    def __init__(self, out_dir, fmt, img_ext="jpg", quality=90, log=print,
                 tbk=None, cover=None, auto_cover=True, cover_adjust=None,
                 series="", card_root=None, cover_scope="volume", grey=False):
        self.out_dir = out_dir
        self.grey = grey
        self.series = series
        self.card_root = card_root
        self.cover_scope = cover_scope
        self.shared_cover = None
        self.fmt = fmt
        self.img_ext = img_ext
        self.quality = quality
        self.log = log
        self.tbk = tbk or {}
        self.cover = cover
        # cover_adjust applies only to a cover you chose. A cover taken
        # automatically from page 1 is already a rendered page — running the
        # editor's tone curve over it a second time would double-correct it.
        self.cover_block = (cover_block(cover, adjust=cover_adjust)
                            if (cover is not None and fmt == "tbk") else None)
        self.auto_cover = auto_cover
        os.makedirs(out_dir, exist_ok=True)

    def set_volume(self, volume):
        pass

    def already_done(self, name, volume=None):
        """True when this chapter's output is already sitting there, finished."""
        ext = {"images": "", "cbz": ".cbz", "pdf": ".pdf", "tbk": ".tbk"}[self.fmt]
        dest = os.path.join(
            self.out_dir,
            tbk_filename(device_book_name(name, self.series))
            if self.fmt == "tbk" else name + ext)
        if self.fmt == "images":
            return os.path.isdir(dest) and bool(os.listdir(dest))
        return os.path.isfile(dest)

    def begin_chapter(self, name, volume=None, label=None):
        self.name = name
        self.count = 0
        if self.fmt == "images":
            self.dest = os.path.join(self.out_dir, name)
            os.makedirs(self.dest, exist_ok=True)
        elif self.fmt == "cbz":
            self.dest = os.path.join(self.out_dir, name + ".cbz")
            self.tmp = self.dest + ".part"
            self.zip = zipfile.ZipFile(self.tmp, "w", zipfile.ZIP_STORED)
        elif self.fmt == "pdf":
            self.dest = os.path.join(self.out_dir, name + ".pdf")
            self.tmp = self.dest + ".part"
            self.pdf = StreamingPDF(self.tmp, self.quality)
        elif self.fmt == "tbk":
            self.dest = os.path.join(
                self.out_dir, tbk_filename(device_book_name(name, self.series)))
            warn_card_path(self.dest, self.card_root, self.log)
            # One cover for the whole series: the first chapter's cover is
            # reused byte for byte, so a webtoon's chapters share one face on
            # the shelf instead of each showing its own opening panel.
            share = (self.cover_scope == "series"
                     and self.shared_cover is not None)
            self.pdf = TbkWriter(self.dest, name,
                                 cover=self.shared_cover if share
                                 else self.cover_block,
                                 auto_cover=False if share else self.auto_cover,
                                 log=self.log, **self.tbk)
        else:
            raise ValueError("unknown format: %s" % self.fmt)

    def add_page(self, img):
        self.count += 1
        entry = "%03d.%s" % (self.count, self.img_ext)
        if self.fmt == "images":
            _save_one(img, os.path.join(self.dest, entry), self.quality,
                      self.grey)
        elif self.fmt == "cbz":
            _zip_page(self.zip, img, entry, self.out_dir, self.img_ext,
                      self.quality, self.grey)
        else:
            self.pdf.add_page(img)

    def end_chapter(self):
        if self.fmt == "cbz":
            self.zip.close()
            _commit(self.tmp, self.dest)
        elif self.fmt == "pdf":
            self.pdf.close()
            _commit(self.tmp, self.dest)
        elif self.fmt == "tbk":
            self.pdf.close()          # renames itself
            if (self.cover_scope == "series" and self.shared_cover is None
                    and self.pdf.cover_used):
                self.shared_cover = self.pdf.cover_used
        self.log("    -> %d pages  %s" % (self.count, self.dest))
        return self.count

    def close(self):
        pass


class VolumeSink:
    """
    Several chapters per output file.

    Named "<Series> Volume N.cbz", holding folders "Chapter N" with numbered
    pages inside:

        My Series Volume 1.cbz
            Chapter 001/001.jpg, 002.jpg, ...
            Chapter 002/001.jpg, ...

    cbz    - one archive per volume; readers show the folders as chapters
    images - My Series Volume 1/Chapter 001/001.jpg
    pdf    - one PDF per volume with a real outline entry per chapter

    Volume and chapter numbers are zero-padded only as far as the largest
    number needs, so a 9-volume series really does read "Volume 1".
    """

    def __init__(self, out_dir, series, fmt, img_ext="jpg", quality=90,
                 volume_width=1, log=print, tbk=None, cover=None,
                 auto_cover=True, cover_adjust=None, card_root=None,
                 cover_scope="volume", cover_dir="", grey=False):
        self.out_dir = out_dir
        self.grey = grey
        self.card_root = card_root
        # "volume": each volume gets its own cover — its first page, or an
        # image from cover_dir matched by volume number. "series": one cover
        # for everything, which is what a webtoon wants, since its "volumes"
        # are all the same book.
        self.cover_scope = cover_scope
        self.cover_dir = cover_dir
        self.cover_adjust = cover_adjust
        self.shared_cover = None
        self.series = safe_name(series or "Volume")
        self.fmt = fmt
        self.img_ext = img_ext
        self.quality = quality
        self.volume_width = volume_width
        self.log = log
        self.tbk = tbk or {}
        self.cover = cover
        # cover_adjust applies only to a cover you chose. A cover taken
        # automatically from page 1 is already a rendered page — running the
        # editor's tone curve over it a second time would double-correct it.
        self.cover_block = (cover_block(cover, adjust=cover_adjust)
                            if (cover is not None and fmt == "tbk") else None)
        self.auto_cover = auto_cover
        self.volume = None
        self.handle = None
        self.vol_pages = 0
        self.vol_chapters = 0
        os.makedirs(out_dir, exist_ok=True)

    def _label(self, volume):
        """Filename and folder name: the series is the directory above."""
        return "Volume %s" % str(volume).zfill(self.volume_width)

    def _title(self, volume):
        """What the reader shows. Keeps the series, because a flat list has
        nothing else to separate two series' Volume 1."""
        return "%s %s" % (self.series, self._label(volume))


    def _open_volume(self, volume):
        self.volume = volume
        self.vol_pages = 0
        self.vol_chapters = 0
        label = self._label(volume)
        if self.fmt == "images":
            self.dest = os.path.join(self.out_dir, label)
            os.makedirs(self.dest, exist_ok=True)
            self.handle = None
        elif self.fmt == "cbz":
            self.dest = os.path.join(self.out_dir, label + ".cbz")
            self.tmp = self.dest + ".part"
            self.handle = zipfile.ZipFile(self.tmp, "w", zipfile.ZIP_STORED)
        elif self.fmt == "pdf":
            self.dest = os.path.join(self.out_dir, label + ".pdf")
            self.tmp = self.dest + ".part"
            self.handle = StreamingPDF(self.tmp, self.quality)
        elif self.fmt == "tbk":
            # The title the reader shows is the full label; the filename is
            # only an identifier, and the device caps it at 39 characters.
            fn = tbk_filename(label)
            if fn[:-4] != safe_name(label):
                self.log("    filename shortened to fit the device: %s" % fn)
            self.dest = os.path.join(self.out_dir, fn)
            warn_card_path(self.dest, self.card_root, self.log)
            block, auto = self._cover_for(volume)
            self.handle = TbkWriter(self.dest, self._title(volume),
                                    cover=block,
                                    auto_cover=auto, log=self.log,
                                    **self.tbk)
        else:
            raise ValueError("unknown format: %s" % self.fmt)
        self.log("  [%s]" % self._title(volume))
        if self.cover is not None and self.fmt != "tbk":
            self._emit_cover()

    def _cover_for(self, volume):
        """
        (cover block, auto_cover) for one volume.

        A webtoon is one story cut into parts, so its parts share the series
        cover — made once from the first book and reused, which also means the
        picture is identical everywhere rather than merely similar. A manga
        volume is its own book, so it gets its own: the numbered image from a
        covers folder if there is one, otherwise its own first page.
        """
        if self.cover_scope == "series" and self.shared_cover is not None:
            return self.shared_cover, False
        if self.cover_scope == "volume" and self.cover_dir:
            found = find_volume_cover(self.cover_dir, volume)
            if found:
                im = load_cover(found, TBK_W, TBK_H, 1, log=self.log)
                if im is not None:
                    try:
                        self.log("    cover  <- %s" % os.path.basename(found))
                        return cover_block(im, adjust=self.cover_adjust), False
                    finally:
                        im.close()
            else:
                self.log("    no cover image numbered %s in the covers folder "
                         "— using page 1" % volume)
        return self.cover_block, self.auto_cover

    def _emit_cover(self):
        """Page 1 of the volume, before any chapter. In a folder-shaped format
        it sits at the root as "000 Cover", which sorts ahead of Chapter 001."""
        self.vol_pages += 1
        entry = "000 Cover.%s" % self.img_ext
        if self.fmt == "images":
            _save_one(self.cover, os.path.join(self.dest, entry), self.quality,
                      self.grey)
        elif self.fmt == "cbz":
            _zip_page(self.handle, self.cover, entry, self.out_dir,
                      self.img_ext, self.quality, self.grey)
        else:
            self.handle.add_page(self.cover)

    def _close_volume(self):
        if self.volume is None:
            return
        if self.fmt in ("cbz", "pdf", "tbk"):
            self.handle.close()
            if self.fmt in ("cbz", "pdf"):
                _commit(self.tmp, self.dest)
            elif (self.cover_scope == "series" and self.shared_cover is None
                  and getattr(self.handle, "cover_used", None)):
                # First volume decided what the series looks like; the rest
                # copy those exact bytes.
                self.shared_cover = self.handle.cover_used
        self.log("  [%s] %d chapters, %d pages  %s"
                 % (self._title(self.volume), self.vol_chapters, self.vol_pages,
                    self.dest))
        self.volume = None
        self.handle = None

    def already_done(self, name, volume=None):
        """A volume file only exists once it is complete, so its presence is
        the whole answer for every chapter in it."""
        ext = {"images": "", "cbz": ".cbz", "pdf": ".pdf", "tbk": ".tbk"}[self.fmt]
        label = self._label(volume)
        dest = os.path.join(self.out_dir, (tbk_filename(label) if self.fmt == "tbk"
                                           else label + ext))
        if self.fmt == "images":
            return os.path.isdir(dest) and bool(os.listdir(dest))
        return os.path.isfile(dest)

    def set_volume(self, volume):
        """Roll over to a new volume file. Called before the chapter is read,
        so the log reads volume header first, then its chapters."""
        if volume != self.volume:
            self._close_volume()
            self._open_volume(volume)

    def begin_chapter(self, name, volume=None, label=None):
        self.set_volume(volume)
        self.folder = label or safe_name(name)
        self.count = 0
        self.vol_chapters += 1
        if self.fmt == "images":
            self.chapter_dir = os.path.join(self.dest, self.folder)
            os.makedirs(self.chapter_dir, exist_ok=True)
        elif self.fmt == "pdf":
            self.handle.bookmark(self.folder)

    def add_page(self, img):
        self.count += 1
        self.vol_pages += 1
        entry = "%03d.%s" % (self.count, self.img_ext)
        if self.fmt == "images":
            _save_one(img, os.path.join(self.chapter_dir, entry), self.quality,
                      self.grey)
        elif self.fmt == "cbz":
            _zip_page(self.handle, img, "%s/%s" % (self.folder, entry),
                      self.out_dir, self.img_ext, self.quality, self.grey)
        else:
            self.handle.add_page(img)

    def end_chapter(self):
        self.log("    -> %d pages" % self.count)
        return self.count

    def close(self):
        self._close_volume()


def _zip_page(z, img, entry, scratch_dir, img_ext, quality, grey=False):
    """Encode one page to a scratch file and drop it straight into the archive."""
    tmp = os.path.join(scratch_dir, "~tmp_page.%s" % img_ext)
    _save_one(img, tmp, quality, grey)
    z.write(tmp, entry)
    os.remove(tmp)


# ----------------------------------------------------------------------------
# the actual job
# ----------------------------------------------------------------------------


# ----------------------------------------------------------------------------
# page mode — conventional manga, one source image per page
#
# The opposite of the strip pipeline. A page-per-image scan is already
# page-shaped, so stitching it and re-cutting on gutters would take pages that
# are already right and cut them in half. Here each image is fitted as it is;
# the only surgery is cropping scanner margins and splitting spreads.
# ----------------------------------------------------------------------------


def read_comicinfo(path):
    """
    Series and chapter number out of a .cbz's ComicInfo.xml.

    Most rippers write one, and it carries the real series title — far better
    than a filename like "a025b461-Official_Chapter_1_c27720". Missing or
    malformed metadata is simply ignored; it is a convenience, not a contract.
    """
    if not zipfile.is_zipfile(path):
        return {}
    try:
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist()
                         if os.path.basename(n).lower() == "comicinfo.xml"), None)
            if not name:
                return {}
            root = ElementTree.fromstring(z.read(name))
    except Exception:
        return {}
    out = {}
    for tag in ("Series", "Title", "Number", "Volume"):
        el = root.find(tag)
        if el is None:
            el = next((e for e in root.iter()
                       if e.tag.rsplit("}", 1)[-1] == tag), None)
        if el is not None and (el.text or "").strip():
            out[tag.lower()] = el.text.strip()
    return out


def trim_margins(im, threshold=235, pad=8):
    """
    Crop the blank scanner border.

    Scans carry generous margins, and removing them puts 10-15% more
    resolution into the art — which lands on small dialogue, the hardest thing
    to read on a 3.97" panel. A page that is entirely blank is left alone
    rather than cropped to nothing.
    """
    g = im.convert("L")
    box = g.point(lambda v: 0 if v > threshold else 255).getbbox()
    if not box:
        return im
    l, t, r, b = box
    return im.crop((max(0, l - pad), max(0, t - pad),
                    min(im.width, r + pad), min(im.height, b + pad)))


ART_WIDE = 1.15      # wider than this and a picture is landscape, not square


def fit_gain(im, page_w=TBK_W, page_h=TBK_H):
    """How much of the panel this picture covers once it is fitted whole."""
    s = min(page_w / float(im.width), page_h / float(im.height))
    return (im.width * s) * (im.height * s) / float(page_w * page_h)


def trim_border(im, tol=6, pad=2, min_side=0.15):
    """
    Crop the flat border baked into a picture, whatever colour it is.

    `trim_margins` above answers a different question: it assumes a scanner
    border, so it only ever finds a LIGHT one. An epub illustration is just as
    often a plate bled to black, or a drawing centred on a coloured field, and
    the border it ships with is dead space on a 480x800 panel — an image with a
    12% margin all round is showing 60% of the picture area it could.

    The border colour is taken from the outermost ring rather than assumed, and
    anything more than `tol` away from it counts as picture. Returns the image
    unchanged when there is no border worth taking, when the picture is flat
    all through, or when the crop would leave a sliver — a solid rule or a
    gradient must not be reduced to nothing.
    """
    g = im.convert("L")
    a = np.asarray(g, dtype=np.int16)
    if a.size == 0 or min(a.shape) < 4:
        return im
    ring = np.concatenate([a[0, :], a[-1, :], a[:, 0], a[:, -1]])
    base = int(np.median(ring))
    mask = np.abs(a - base) > tol
    if not mask.any():
        return im                       # the whole picture is that one colour
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    t, b = int(rows[0]), int(rows[-1]) + 1
    l, r = int(cols[0]), int(cols[-1]) + 1
    l, t = max(0, l - pad), max(0, t - pad)
    r, b = min(a.shape[1], r + pad), min(a.shape[0], b + pad)
    if (r - l) < im.width * min_side or (b - t) < im.height * min_side:
        return im                       # would leave a sliver; leave it alone
    if (r - l) >= im.width - 2 and (b - t) >= im.height - 2:
        return im                       # nothing to take
    return im.crop((l, t, r, b))


def uniform_crop_box(paths, threshold=235, pad=8, log=print):
    """
    One crop box for a whole chapter, as fractions of the page.

    Trimming each page to its own content is tempting — it wins the most
    resolution — but every page then lands at a different scale, so characters
    change size from page to page as you read. Measuring once and cropping
    every page the same way keeps the scale fixed and still throws away the
    margin that all pages share. Spreads are ignored while measuring; the box
    is applied to their halves afterwards.
    """
    l = t = 1.0
    r = b = 0.0
    seen = 0
    for p in paths:
        with Image.open(p) as im:
            g = im.convert("L")
            if g.width > g.height:
                continue
            box = g.point(lambda v: 0 if v > threshold else 255).getbbox()
            if not box:
                continue
            w, h = float(g.width), float(g.height)
            l = min(l, box[0] / w); t = min(t, box[1] / h)
            r = max(r, box[2] / w); b = max(b, box[3] / h)
            seen += 1
    if not seen or r <= l or b <= t:
        return None
    return (max(0.0, l - pad / 1000.0), max(0.0, t - pad / 1000.0),
            min(1.0, r + pad / 1000.0), min(1.0, b + pad / 1000.0))


def apply_crop_box(im, box):
    if not box:
        return im
    l, t, r, b = box
    return im.crop((int(l * im.width), int(t * im.height),
                    max(1, int(r * im.width)), max(1, int(b * im.height))))


def is_spread(im):
    """A page wider than it is tall is a double-page spread."""
    return im.width > im.height


SPREAD_OVERLAP = 0.06        # each half reaches this far past the centre


# The GUI's dropdown labels, paired with the value each one means.
#
# These used to be resolved by switching on the label's FIRST LETTER, which
# two spread labels already shared ("keep whole, then split" and "keep whole,
# scaled to fit") and which quietly reinterprets the setting the moment anyone
# rewords a label. Pairing them explicitly means a reworded label is either
# still listed here or fails loudly.
TRIM_CHOICES = [
    ("uniform — same crop on every page", "uniform"),
    ("per page — crop each to its own content", "page"),
    ("off — keep the scanner border", "off"),
]
SPREAD_CHOICES = [
    ("split into two pages", "split"),
    ("whole spread, then each half", "split-keep"),
    ("keep whole, scaled to fit", "whole"),
    ("don't detect spreads", "off"),
]
# Labels that older settings files may still hold.
LEGACY_LABELS = {
    "keep whole, then split": "whole spread, then each half",
    "uniform (one crop box for the whole chapter)": "uniform — same crop on every page",
    "split into two pages": "split into two pages",
    # The epub artwork box said "text plates" while the picture tables said
    # "line art". Same option, two spellings, and a settings file written
    # before they were merged still holds the old one -- without this line
    # it would resolve to the fs default and quietly stop thresholding.
    "hard threshold — for text plates": "hard threshold — for line art",
}


WALL_FORMAT_CHOICES = [
    (".tbi wallpaper — 1-bit, dithered here", "tbi"),
    (".bmp sleep art — grey, dithered on the device", "bmp"),
]


def wall_format_value(label):
    return choice_value(WALL_FORMAT_CHOICES, label, "tbi")


WALL_DITHER_CHOICES = [
    ("photo dither (Floyd–Steinberg)", "fs"),
    ("photo dither, serpentine", "serpentine"),
    ("hard threshold — for line art", "none"),
]


def wall_dither_value(label):
    """Resolved from the table. `startswith("hard")` decided this until a
    second photo option arrived and made prefix-matching a bug waiting."""
    return label_or_value(WALL_DITHER_CHOICES, label, "fs")


# Epub artwork had neither a table nor serpentine: it was resolved with
# `startswith("hard")` and then collapsed with `"none" if ... else "fs"`, so
# a third option could not have reached the renderer even if the box offered
# it. `make_tbi` -> `dither_1bit` has always understood all three. Same
# labels as the wallpaper table on purpose -- one vocabulary for pictures.
ART_DITHER_CHOICES = list(WALL_DITHER_CHOICES)


def art_dither_value(label):
    """
    The epub artwork dither, resolved from the table -- never by prefix.

    Accepts a LABEL (from the box) or a raw VALUE (from --art-dither, from
    DEFAULTS, or from a settings file). Both reach here, and a plain
    `choice_value` would quietly turn the raw "none" into "fs", because
    "none" is a value and not a label -- silently un-doing the threshold
    option for every command-line run.
    """
    return label_or_value(ART_DITHER_CHOICES, label, "fs")


DITHER_CHOICES = [
    ("Floyd–Steinberg", "fs"),
    ("Floyd–Steinberg, serpentine", "serpentine"),
    ("Atkinson (slow)", "atkinson"),
    ("None", "none"),
]


def dither_value(label):
    """
    The dither a label means.

    Resolved from the table, never from the first letter — two labels now
    start with "Floyd", and first-letter switching is the bug the choice
    tables were introduced to kill.
    """
    return label_or_value(DITHER_CHOICES, label, "fs")


def label_or_value(choices, text, default):
    """
    What a setting means, given EITHER its label or its raw value.

    Every combobox-backed option goes through here. Raw values matter
    because the same setting arrives as a label from the box and as a value
    from the command line, from DEFAULTS and from a settings file; a
    label-only lookup turns a raw "serpentine" into "fs", or a raw "2" into
    "off", without a word. That has now been the bug twice in one session,
    once for epub dithering and once for page splitting -- which is why
    there is one resolver and not one per control.
    """
    t = str(text).strip()
    for _label, value in choices:
        if t == value:
            return value
    return choice_value(choices, t, default)


def choice_value(choices, label, default):
    """The value a label means, tolerating a label from an older version."""
    label = LEGACY_LABELS.get(str(label).strip(), str(label).strip())
    for text, value in choices:
        if text == label:
            return value
    return default


def split_spread(im, rtl, overlap=SPREAD_OVERLAP):
    """
    Halve a spread into two pages in reading order.

    Manga reads right to left, so the right half comes first. Getting this
    backwards silently reverses every spread in the volume, which is why it
    follows the same rtl flag the reader uses for its tap zones.

    The halves OVERLAP a little. A spread cut at the exact centre cuts
    whatever is standing on the gutter — a face, a raised blade — down the
    middle of both halves, and neither page then shows it whole. Reaching a
    few percent past the middle costs a strip of repeated art at the seam and
    means anything on the gutter survives intact on at least one page.
    """
    mid = im.width // 2
    over = int(round(im.width * max(0.0, min(0.25, overlap))) / 2) * 2
    left = im.crop((0, 0, min(im.width, mid + over), im.height))
    right = im.crop((max(0, mid - over), 0, im.width, im.height))
    return [right, left] if rtl else [left, right]


def split_page(im, parts, rtl, overlap=SPREAD_OVERLAP):
    """
    Cut ONE page into readable parts, in reading order.

    A 480x800 panel showing a whole B5 scan puts the lettering below what
    most people can read. Splitting the page and showing each part full-size
    is the trade: more page turns, but text you do not have to squint at.

    parts:
      "2" - top, bottom
      "3" - top, middle, bottom
      "4" - four quarters. Manga reads right to left, so with rtl the top
            ROW still comes first but the RIGHT of each row leads.

    Every part reaches `overlap` past its edge, for the same reason spread
    halves do: a speech bubble sitting exactly on the cut would otherwise be
    sliced in two and readable in neither part.
    """
    w, h = im.size
    ov_y = int(round(h * max(0.0, min(0.25, overlap))))
    ov_x = int(round(w * max(0.0, min(0.25, overlap))))

    def band(a, b):
        return im.crop((0, max(0, a - ov_y), w, min(h, b + ov_y)))

    if parts == "2":
        return [band(0, h // 2), band(h // 2, h)]
    if parts == "3":
        t = h // 3
        return [band(0, t), band(t, 2 * t), band(2 * t, h)]
    if parts == "4":
        mx, my = w // 2, h // 2
        def quad(x0, y0, x1, y1):
            return im.crop((max(0, x0 - ov_x), max(0, y0 - ov_y),
                            min(w, x1 + ov_x), min(h, y1 + ov_y)))
        top_l, top_r = quad(0, 0, mx, my), quad(mx, 0, w, my)
        bot_l, bot_r = quad(0, my, mx, h), quad(mx, my, w, h)
        return ([top_r, top_l, bot_r, bot_l] if rtl
                else [top_l, top_r, bot_l, bot_r])
    return []


PAGE_SPLIT_CHOICES = [
    ("no — one page as it comes", "off"),
    ("top and bottom", "2"),
    ("top, middle, bottom", "3"),
    ("four quarters", "4"),
]


def page_split_value(label):
    """Label or raw value; see `label_or_value` for why both."""
    return label_or_value(PAGE_SPLIT_CHOICES, label, "off")


def spread_overview(im, page_w, page_h, rotate=False):
    """
    The whole spread on one page.

    Letterboxed upright it is small: a 2133x1600 spread onto 480x800 lands as
    480x360 art, 45% of the panel, which is half the size of the half-pages it
    is meant to preview. Rotated a quarter turn it lands as 480x640 — 1.78x
    the area — for the price of turning the device, which is the natural way
    to hold it for a landscape picture anyway.
    """
    if rotate and im.width > im.height:
        # Anticlockwise, which puts the picture's top at the LEFT edge, so it
        # comes upright when the device is turned CLOCKWISE — the direction a
        # right hand turns a slab without regripping. Only ever applied to a
        # landscape page; turning a portrait one would make it smaller.
        return fit_letterbox(im.rotate(90, expand=True), page_w, page_h)
    return fit_letterbox(im, page_w, page_h)


def fit_letterbox(im, page_w, page_h):
    """
    Scale a page to fit inside the frame and pad it out to exactly page size.

    Padding follows the page's own border, so a white scan gets white bars and
    a page bled to black gets black ones. It snaps to pure black or white
    rather than the measured median: a mid-grey band is not a level the panel
    holds flat, so the dither would turn it into a field of noise beside the
    art.
    """
    s = min(page_w / float(im.width), page_h / float(im.height))
    nw = max(1, int(round(im.width * s)))
    nh = max(1, int(round(im.height * s)))
    a = np.asarray(im.convert("L").resize((nw, nh), Image.LANCZOS))
    edge = np.concatenate([a[:2].ravel(), a[-2:].ravel(),
                           a[:, :2].ravel(), a[:, -2:].ravel()])
    fill = 0 if np.median(edge) < 128 else 255
    canvas = np.full((page_h, page_w), fill, np.uint8)
    y, x = (page_h - nh) // 2, (page_w - nw) // 2
    canvas[y:y + nh, x:x + nw] = a
    return Image.fromarray(canvas)


def page_images(paths, opts, log=print):
    """Yield finished pages from a chapter of page-per-image scans."""
    trim = opts.get("trim_margins", "uniform")
    if trim is True:
        trim = "uniform"
    elif trim is False:
        trim = "off"
    spreads = opts.get("spreads", "split")
    rtl = opts.get("rtl", False)
    overlap = float(opts.get("spread_overlap", SPREAD_OVERLAP))
    turn = bool(opts.get("spread_rotate", False))
    # Splitting applies to ORDINARY pages only. A detected spread is already
    # handled above by the Spreads setting, and running both would cut the
    # same sheet twice.
    psplit = page_split_value(opts.get("page_split", "off"))
    pw, ph = int(opts["width"]), int(opts["height"])
    box = None
    if trim == "uniform":
        box = uniform_crop_box(paths, log=log)
        kept = 1.0 if not box else (box[2] - box[0]) * (box[3] - box[1])
        if kept > 0.995:
            box = None
            log("    no shared margin to trim — these pages bleed to the edge."
                " (--trim-margins page crops each page to its own content:"
                " more resolution, but the scale then shifts page to page.)")
        else:
            log("    trimmed the margin every page shares (%.0f%% of the sheet)"
                % (100 * (1 - kept)))
    n_spread = 0
    n_split = 0
    for p in paths:
        with Image.open(p) as src:
            im = src.convert("L")
        if trim == "page":
            im = trim_margins(im)
        elif trim == "uniform":
            im = apply_crop_box(im, box)
        if spreads != "off" and is_spread(im):
            n_spread += 1
            if spreads == "whole":
                yield spread_overview(im, pw, ph, turn)
            else:
                if spreads == "split-keep":
                    yield spread_overview(im, pw, ph, turn)
                for half in split_spread(im, rtl, overlap):
                    yield fit_letterbox(half, pw, ph)
                    half.close()
        elif psplit != "off":
            n_split += 1
            # The whole page first, then its parts -- the same shape as
            # "whole spread, then each half", so one page always previews
            # what the following pages zoom into.
            yield fit_letterbox(im, pw, ph)
            for part in split_page(im, psplit, rtl, overlap):
                yield fit_letterbox(part, pw, ph)
                part.close()
        else:
            yield fit_letterbox(im, pw, ph)
        im.close()
    if n_split:
        log("    %d page(s) shown whole, then in %s (parts overlap %.0f%%%s)"
            % (n_split,
               {"2": "two", "3": "three", "4": "four"}[psplit],
               overlap * 100,
               ", right side first" if rtl and psplit == "4" else ""))
    if n_spread:
        how = {"split": "split in two",
               "split-keep": "shown whole, then as two halves",
               "whole": "kept whole"}[spreads]
        extra = []
        if spreads in ("split", "split-keep") and overlap > 0:
            extra.append("halves overlap %.0f%% so gutter art survives"
                         % (overlap * 100))
        if spreads in ("whole", "split-keep") and turn:
            extra.append("whole page turned sideways")
        log("    %d spread%s %s%s"
            % (n_spread, "" if n_spread == 1 else "s", how,
               ("  (" + ", ".join(extra) + ")") if extra else ""))


# ----------------------------------------------------------------------------
# reading a .tbk or .tbi back
#
# The same parse the firmware does, so "will the device take this" can be
# answered without a device. Pages are decoded one at a time: a volume is
# hundreds of megabytes and there is no reason to hold more than the page
# being looked at.
# ----------------------------------------------------------------------------


class TbkFile:
    """An open .tbk (or .tbi) — header, checks, and pages on demand."""

    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        self.is_tbi = path.lower().endswith(".tbi")
        self.f = open(path, "rb")
        if self.is_tbi:
            h = self.f.read(TBI_HEADER)
            if h[0:4] != TBI_MAGIC:
                raise ValueError("not a TBI1 file")
            self.width = int.from_bytes(h[4:6], "little")
            self.height = int.from_bytes(h[6:8], "little")
            self.bpp, self.rtl, self.flags, self.reserved = 1, False, 0, 0
            self.count, self.page_bytes = 1, TBI_BYTES
            self.offset = TBI_HEADER
            self.title = os.path.basename(path)
            self.has_cover = self.cover_claimed = False
            return
        h = self.f.read(TBK_HEADER)
        if len(h) != TBK_HEADER or h[0:4] != TBK_MAGIC:
            raise ValueError("not a TBK1 file")
        self.width = int.from_bytes(h[4:6], "little")
        self.height = int.from_bytes(h[6:8], "little")
        self.bpp = h[8]
        self.flags = h[9]
        self.rtl = bool(self.flags & 1)
        self.reserved = int.from_bytes(h[10:12], "little")
        self.count = int.from_bytes(h[12:16], "little")
        self.page_bytes = int.from_bytes(h[16:20], "little")
        self.offset = int.from_bytes(h[20:24], "little")
        self.title = h[24:64].rstrip(b"\0").decode("utf-8", "replace")
        # the firmware's two tolerances, applied the same way
        if self.offset < TBK_HEADER:
            self.offset = TBK_HEADER
        self.cover_claimed = bool(self.flags & 2)
        self.has_cover = self.cover_claimed and self.offset >= COVER_DATA_OFFSET
        # A sidecar wins over whatever is inside the file, so what the device
        # will actually show is not answered by the header alone.
        self.sidecar = cover_sidecar_path(path)
        self.has_sidecar = os.path.isfile(self.sidecar)
        self.sidecar_size = (os.path.getsize(self.sidecar)
                             if self.has_sidecar else 0)
        self.sidecar_ok = self.sidecar_size == TBI_FILE_SIZE

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass

    def _unpack(self, raw, bpp, w, h):
        a = np.frombuffer(raw, np.uint8)
        if bpp == 1:
            bits = np.unpackbits(a.reshape(h, w // 8), axis=1, bitorder="big")
            return Image.fromarray((bits * 255).astype(np.uint8))
        b = a.reshape(h, w // 4)
        v = np.stack([(b >> 6) & 3, (b >> 4) & 3, (b >> 2) & 3, b & 3], -1).reshape(h, w)
        return Image.fromarray((v * 85).astype(np.uint8))

    def page(self, n):
        if not 0 <= n < self.count:
            raise IndexError(n)
        self.f.seek(self.offset + n * self.page_bytes)
        raw = self.f.read(self.page_bytes)
        if len(raw) != self.page_bytes:
            raise ValueError("page %d is short — the file is truncated" % (n + 1))
        return self._unpack(raw, self.bpp, self.width, self.height)

    def cover(self):
        if not self.has_cover:
            return None
        self.f.seek(TBK_HEADER)
        return self._unpack(self.f.read(COVER_BYTES), 1, TBK_W, TBK_H)

    def checks(self):
        """Exactly what decides whether the device will take this file."""
        name = os.path.basename(self.path)
        out = []
        if self.is_tbi:
            out.append(("file is exactly %d bytes" % TBI_FILE_SIZE,
                        self.size == TBI_FILE_SIZE))
            out.append(("480x800", (self.width, self.height) == (TBK_W, TBK_H)))
            nbytes = len(name.encode("utf-8"))
            out.append(("filename <= %d bytes (%d)" % (TBI_NAME_MAX, nbytes),
                        nbytes <= TBI_NAME_MAX))
            return out

        expect = self.offset + self.count * self.page_bytes
        out.append(("480x800", (self.width, self.height) == (TBK_W, TBK_H)))
        out.append(("bpp is 1 or 2", self.bpp in (1, 2)))
        out.append(("pageBytes == 48000 * bpp",
                    self.page_bytes == TBI_BYTES * self.bpp))
        out.append(("pageCount > 0", self.count > 0))
        out.append(("file size == dataOffset + pages", self.size == expect))
        out.append(("cover flag and dataOffset agree",
                    self.cover_claimed == self.has_cover))
        if self.has_sidecar:
            out.append(("sidecar %s is exactly %d bytes"
                        % (os.path.basename(self.sidecar), TBI_FILE_SIZE),
                        self.sidecar_ok))
        out.append(("title <= 40 bytes", len(self.title.encode("utf-8")) <= 40))
        # The real shelf rule: the whole absolute path in 127 bytes. Guessed
        # from the last two components, which is what a /books/<series>/<book>
        # layout comes to.
        parts = os.path.abspath(self.path).replace("\\", "/").split("/")
        guess = "/".join(parts[-2:]) if len(parts) > 1 else name
        fits, nbytes, shown = card_path_check(guess)
        out.append(("card path fits 127 bytes (%d as %s)" % (nbytes, shown),
                    fits))
        return out

    def summary(self):
        if self.is_tbi:
            return ["%s" % os.path.basename(self.path),
                    "wallpaper, %dx%d, 1 bpp" % (self.width, self.height),
                    "%d bytes" % self.size]
        return ["%s" % self.title,
                "%dx%d, %d bpp, %s" % (self.width, self.height, self.bpp,
                                       "right-to-left" if self.rtl else "left-to-right"),
                "%d pages x %d bytes, from offset %d"
                % (self.count, self.page_bytes, self.offset),
                "cover: %s" % self.cover_story(),
                "%.1f MB" % (self.size / 1e6)]

    def cover_story(self):
        """What the device will actually put on the loading screen, which is
        not the same question as what is in the header."""
        inside = ("480x800, 1 bpp" if self.has_cover else
                  "flag set but dataOffset is %d, so the firmware drops it"
                  % self.offset if self.cover_claimed else "none inside")
        if not self.has_sidecar:
            return inside
        if not self.sidecar_ok:
            return ("%s; a sidecar is there but is %d bytes, not %d, so it is "
                    "ignored" % (inside, self.sidecar_size, TBI_FILE_SIZE))
        return "sidecar %s wins (inside: %s)" % (
            os.path.basename(self.sidecar), inside)


# ----------------------------------------------------------------------------
# .tbi — wallpapers
#
# 8-byte header then the panel's own bits. The firmware leaves a wrong-sized
# file off the wallpaper list entirely rather than showing a name that can only
# fail when tapped, so getting the length exactly right is the whole contract.
# ----------------------------------------------------------------------------

TBI_MAGIC = b"TBI1"
TBI_HEADER = 8
TBI_BYTES = TBK_W * TBK_H // 8            # 48,000
TBI_FILE_SIZE = TBI_HEADER + TBI_BYTES    # 48,008
TBI_NAME_MAX = 39                         # char names[][40] in listTbi


def tbi_canvas(im, fit=False, adjust=None, stretch=False):
    """
    A picture as the 480x800 greyscale the panel will actually be handed.

    Split out of make_tbi so the editor can show exactly this, dithered, while
    you drag a slider — a contrast preview that is not dithered is a preview of
    the wrong thing, because two levels is where the tone actually goes.
    """
    plain = is_plain(adjust)
    g = im.convert("L")
    if not plain:
        g = adjust_tone(adjust_geometry(g, adjust), adjust)
    sw, sh = g.size
    scale = (min if fit else max)(TBK_W / float(sw), TBK_H / float(sh))
    nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
    g = g.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("L", (TBK_W, TBK_H), 255)
    canvas.paste(g, ((TBK_W - nw) // 2, (TBK_H - nh) // 2))
    if stretch:
        # The converter spec's own `stretch`: autocontrast at cutoff 1, after
        # the resize. Line art and flat character art want it; a photograph
        # does not, and a cover must not have it at all.
        from PIL import ImageOps
        canvas = ImageOps.autocontrast(canvas, cutoff=1)
    if not plain:
        canvas = adjust_sharpen(canvas, adjust)
    return canvas


def dither_1bit(canvas, dither="fs"):
    if dither == "none":
        return canvas.point(lambda v: 255 if v >= 128 else 0, mode="1")
    if dither == "serpentine":
        a = _serpentine(np.asarray(canvas.convert("L")), 2)
        return Image.fromarray(a).convert("1")
    return canvas.convert("1")             # Floyd-Steinberg


def make_tbi(im, fit=False, dither="fs", adjust=None, stretch=False):
    """
    Pack a picture as a .tbi wallpaper.

    Fill by default: a wallpaper wants the whole panel, and a letterboxed photo
    on 1-bit e-paper reads as a mistake. --fit keeps the whole picture for
    posters and line art where the edges carry something.
    """
    bw = dither_1bit(tbi_canvas(im, fit=fit, adjust=adjust, stretch=stretch),
                     dither)
    bits = np.packbits(np.asarray(bw, dtype=bool), axis=1, bitorder="big").tobytes()
    data = (TBI_MAGIC + TBK_W.to_bytes(2, "little") + TBK_H.to_bytes(2, "little")
            + bits)
    if len(data) != TBI_FILE_SIZE:
        raise ValueError("tbi came out %d bytes, expected %d"
                         % (len(data), TBI_FILE_SIZE))
    return data


COVER_SIDECAR_EXT = ".cover.tbi"


def cover_sidecar_path(book_path):
    """`strange-houses.tbk` -> `strange-houses.cover.tbi`, beside the book.

    The device finds it by stem, so this is not a name we are free to shorten
    the way book filenames are.
    """
    return os.path.splitext(book_path)[0] + COVER_SIDECAR_EXT


def cover_sidecar(block):
    """
    The sidecar is the embedded cover block with a wallpaper header on it.

    Identical pixels by construction — the same 48,000 bytes are written in
    both places, so the two copies of a cover can never drift apart and there
    is no second dithering path to keep in step.
    """
    if len(block) != COVER_BYTES:
        raise ValueError("cover block is %d bytes, expected %d"
                         % (len(block), COVER_BYTES))
    data = (TBI_MAGIC + TBK_W.to_bytes(2, "little") + TBK_H.to_bytes(2, "little")
            + block)
    if len(data) != TBI_FILE_SIZE:
        raise ValueError("sidecar came out %d bytes, expected %d"
                         % (len(data), TBI_FILE_SIZE))
    return data


def write_cover_sidecar(book_path, block, log=None):
    """Write it beside the book, atomically. Returns the path, or None."""
    dest = cover_sidecar_path(book_path)
    try:
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(cover_sidecar(block))
        _commit(tmp, dest)
        return dest
    except Exception as e:
        if log:
            log("  cover sidecar failed for %s: %s"
                % (os.path.basename(book_path), e))
        return None


CARD_PATH_MAX = 127          # bytes, the WHOLE absolute path on the card
CARD_BOOKS = "/books"


def card_path(rel):
    """What a file's path will be on the card, given its path under the output."""
    return CARD_BOOKS + "/" + str(rel).replace(os.sep, "/").lstrip("/")


def warn_card_path(dest, card_root, log, extra=".cover.tbi"):
    """Say so when a finished file would be too long to appear on the card.

    Checked against the SIDECAR name too, which is six bytes longer than the
    book's: a book that lists but whose cover silently never loads is a
    confusing way to find out.
    """
    if not card_root:
        return True
    try:
        rel = os.path.relpath(dest, card_root)
    except ValueError:
        return True
    fits, n, shown = card_path_check(rel)
    if not fits:
        log("    WARNING: %d bytes of card path, over the %d-byte limit — the "
            "device will leave this book off the shelf.\n      %s"
            % (n, CARD_PATH_MAX, shown))
        return False
    side_fits, sn, _p = card_path_check(os.path.splitext(rel)[0] + extra)
    if not side_fits:
        log("    note: the book fits (%d bytes) but its cover sidecar would be "
            "%d — the cover inside the file will be used instead." % (n, sn))
    return True


def card_path_check(rel):
    """(fits, bytes, path). The firmware leaves a longer path off the shelf
    entirely rather than showing a book that cannot open, so a name that is
    two bytes over is invisible rather than broken — worth saying out loud."""
    p = card_path(rel)
    n = len(p.encode("utf-8"))
    return n <= CARD_PATH_MAX, n, p


EPUB_EXTS = (".epub",)
BOOK_EXTS = (".tbk",) + EPUB_EXTS


def epub_cover_image(path, log=print):
    """
    The cover picture out of an .epub, following the ways publishers mark one.

    In order: the OPF manifest item with properties="cover-image" (EPUB 3),
    then the EPUB 2 <meta name="cover" content="id"> pointing at a manifest
    id, then a filename that says cover, then the largest image in the file.
    Each fallback exists because real libraries contain books that only the
    next one down finds.
    """
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        images = [n for n in names if n.lower().endswith(IMAGE_EXTS)]
        if not images:
            raise ValueError("no images inside")

        def opened(entry):
            with Image.open(io.BytesIO(z.read(entry))) as im:
                return im.convert("L").copy(), entry

        opf = None
        try:
            root = ElementTree.fromstring(z.read("META-INF/container.xml"))
            for rf in root.iter():
                if rf.tag.endswith("rootfile") and rf.get("full-path"):
                    opf = rf.get("full-path")
                    break
        except Exception:
            opf = next((n for n in names if n.lower().endswith(".opf")), None)

        if opf and opf in names:
            try:
                base = os.path.dirname(opf)
                tree = ElementTree.fromstring(z.read(opf))
                items, meta_id = {}, None
                for el in tree.iter():
                    tag = el.tag.rsplit("}", 1)[-1]
                    if tag == "item" and el.get("id"):
                        items[el.get("id")] = (el.get("href") or "",
                                               el.get("properties") or "")
                    elif tag == "meta" and (el.get("name") or "").lower() == "cover":
                        meta_id = el.get("content")
                order = [i for i, (_h, pr) in items.items()
                         if "cover-image" in pr]
                if meta_id and meta_id in items:
                    order.append(meta_id)
                for key in order:
                    href = items[key][0]
                    if not href:
                        continue
                    cand = os.path.normpath(os.path.join(base, href)).replace("\\", "/")
                    if cand in names and cand.lower().endswith(IMAGE_EXTS):
                        return opened(cand)
            except Exception as e:
                log("    could not read the OPF (%s) — falling back" % e)

        named = [n for n in images if "cover" in os.path.basename(n).lower()]
        if named:
            return opened(sorted(named, key=natural_path_key)[0])
        biggest = max(images, key=lambda n: z.getinfo(n).file_size)
        return opened(biggest)


def epub_declared_cover(path):
    """
    The entry the OPF *calls* the cover, or None. Names only.

    `epub_cover_image` above answers a bigger question and decodes the picture
    to do it, which is far too much work for a log line. This reads the two
    places a publisher marks a cover and stops: EPUB 3's
    properties="cover-image" and EPUB 2's <meta name="cover">. No filename
    guessing and no largest-image fallback — a guess is not a declaration, and
    the caller only wants to know when the book has said something.
    """
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        opf = None
        try:
            root = ElementTree.fromstring(z.read("META-INF/container.xml"))
            for rf in root.iter():
                if rf.tag.endswith("rootfile") and rf.get("full-path"):
                    opf = rf.get("full-path")
                    break
        except Exception:
            opf = None
        if not opf or opf not in names:
            opf = next((n for n in names if n.lower().endswith(".opf")), None)
        if not opf:
            return None
        base = os.path.dirname(opf)
        tree = ElementTree.fromstring(z.read(opf))
        items, meta_id = {}, None
        for el in tree.iter():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "item" and el.get("id"):
                items[el.get("id")] = (el.get("href") or "",
                                       el.get("properties") or "")
            elif tag == "meta" and (el.get("name") or "").lower() == "cover":
                meta_id = el.get("content")
        order = [i for i, (_h, pr) in items.items() if "cover-image" in pr]
        if meta_id and meta_id in items:
            order.append(meta_id)
        for key in order:
            href = items[key][0]
            if not href:
                continue
            cand = os.path.normpath(os.path.join(base, href)).replace("\\", "/")
            if cand in names and cand.lower().endswith(IMAGE_EXTS):
                return cand
        return None


def book_cover_source(path, log=print):
    """A picture to make a cover from, for a book that already exists."""
    low = path.lower()
    if low.endswith(EPUB_EXTS):
        return epub_cover_image(path, log=log)
    tf = TbkFile(path)
    try:
        # An embedded cover is what the author of the file chose; page 0 is
        # the fallback, and is what the firmware would have used anyway.
        if tf.has_cover:
            return tf.cover(), "embedded cover"
        if tf.count < 1:
            raise ValueError("no pages")
        return tf.page(0), "page 1"
    finally:
        tf.close()


def find_books(folder):
    """Every .tbk and .epub under a folder, series subfolders included."""
    out = []
    for base, _dirs, files in os.walk(folder):
        for f in sorted(files, key=natural_key):
            if f.lower().endswith(BOOK_EXTS) and not f.startswith("."):
                out.append(os.path.join(base, f))
    return sorted(out, key=natural_path_key)


def run_cover_sidecars(folder, opts, log=print, progress=None,
                       should_stop=lambda: False, tick=no_tick):
    """
    Write a `.cover.tbi` beside every book already on the card.

    Nothing is rewritten: the books are only read. That is the point of the
    sidecar — a whole library can be re-covered without reconverting a page.
    """
    books = find_books(folder)
    if not books:
        log("No .tbk or .epub files under %s" % folder)
        return 0, 0
    adj = opts.get("cover_adjust") or {}
    log("Cover sidecars: %d book(s) under %s" % (len(books), folder))
    if not is_plain(adj):
        log("Adjustments: %s" % adjust_summary(adj))
    done = skipped = failed = 0
    for i, book in enumerate(books, 1):
        if should_stop():
            log("Stopped.")
            break
        dest = cover_sidecar_path(book)
        shown = os.path.relpath(book, folder)
        tick("reading the book", i, len(books), shown)
        if not opts.get("redo", False) and os.path.isfile(dest):
            if os.path.getsize(dest) == TBI_FILE_SIZE:
                log("  %s — sidecar already there" % shown)
                skipped += 1
                if progress:
                    progress(i, len(books))
                continue
            log("  %s — replacing a sidecar that is the wrong size" % shown)
        try:
            im, where = book_cover_source(book, log=log)
            block = cover_block(im, adjust=adj)
            if write_cover_sidecar(book, block, log=log):
                log("  %s  <- %s" % (os.path.basename(dest), where))
                if book.lower().endswith(EPUB_EXTS):
                    _ce, note, _n, _p = epub_picture_report(book, log=log)
                    if note:
                        log("      %s" % note)
                done += 1
            else:
                failed += 1
        except Exception as e:
            log("  ERROR on %s: %s" % (shown, e))
            failed += 1
        if progress:
            progress(i, len(books))
    log("\nDone. %d written, %d already there, %d failed." % (done, skipped, failed))
    if done:
        log("A sidecar wins over a cover inside the book, and is re-read when "
            "it changes — replace one and reopen the book to see it.")
    return done, len(books)


def fit_bytes(text, limit):
    """Cut a string to `limit` UTF-8 bytes, never through a character."""
    b = str(text).encode("utf-8")[:limit]
    while b:
        try:
            b.decode("utf-8")
            break
        except UnicodeDecodeError:
            b = b[:-1]
    return b.decode("utf-8")


def tbi_filename(stem, limit=TBI_NAME_MAX, ext=".tbi"):
    """
    A wallpaper name the picker will show whole.

    BYTES, not characters. The picker copies into a fixed 40-byte array and
    shows the name truncated to 39; a title in Japanese is three bytes a
    character, so "39 characters" would be 117 bytes and the device would cut
    it — possibly through a character. Counted this way a CJK name is capped
    at 13 characters, which is short but readable, rather than mangled.
    """
    name = safe_name(stem) + ext
    if len(name.encode("utf-8")) <= limit:
        return name
    return fit_bytes(safe_name(stem), limit - len(ext)).rstrip() + ext


def wallpaper_sources(input_path):
    """
    What to convert: a folder of pictures, one picture, or one or more links.

    Links are separated by whitespace or commas so a handful pasted together
    all convert in one go. Each entry is (label, path-or-url).
    """
    text = str(input_path).strip()
    if is_url(text):
        urls = [u for u in re.split(r"[\s,]+", text) if u]
        out = []
        for i, u in enumerate(urls, 1):
            stem = os.path.basename(urllib.parse.urlparse(u).path)
            stem = os.path.splitext(stem)[0] or "wallpaper %d" % i
            out.append((stem, u))
        return out
    if os.path.isdir(text):
        return [(os.path.splitext(os.path.basename(p))[0], p)
                for p in list_images(text)]
    return [(os.path.splitext(os.path.basename(text))[0], text)]


def adjust_key(src):
    """The key an edit is filed under. A path is normalised so the same file
    reached two ways is still the same edit; a link is its own key."""
    text = str(src).strip()
    if is_url(text):
        return text
    try:
        return os.path.normcase(os.path.abspath(text))
    except Exception:
        return text


def adjust_for(src, opts):
    """A picture's own edit if it has one, otherwise the global adjustment."""
    per = (opts.get("adjust_map") or {}).get(adjust_key(src))
    if per is not None:
        return per, True
    return opts.get("adjust") or {}, False


# ----------------------------------------------------------------------------
# grey sleep art — .bmp, dithered ON THE DEVICE
#
# `.tbi` is 1-bit and always will be: its header has no depth field and the
# picker takes only 48,008-byte files. Grey arrived by a different door. As of
# beta.41 the device reads plain uncompressed BMP from the card (`/sleep.bmp`,
# or a random one from `/.sleep/` or `/sleep/`), scales it onto white,
# Atkinson-dithers it to FOUR LEVELS, paints it with no footer at power-off,
# and keeps it internally as `/lockimg.g2` — TBG1 + 480 + 800 + 96,000 bytes.
#
# So the PC's job here is the opposite of everywhere else in this tool: frame
# and tone the picture, and then DO NOT DITHER IT. The device does that, and
# dithering a dithered picture is mud. We hand over the greyscale.
#
# `/lockimg.g2` is written by the firmware in LittleFS. A PC never produces
# one, and `docs/CONVERTER-SPEC.md` §8 is equally clear about the other files
# the device owns: `/.toybox/covers/`, `/.toybox/marks/`, and
# `/.crosspoint/*/cover.bmp`. Do not write any of them.
# ----------------------------------------------------------------------------

SLEEP_ART_NOTE = ("copy these into /sleep on the card (or rename one to "
                  "/sleep.bmp) — the device dithers them to four-level grey "
                  "for the lock screen")


def make_sleep_bmp(im, fit=False, adjust=None):
    """
    A picture framed for the panel and left in greyscale, as a BMP.

    480x800 exactly, which the spec calls preferred: at that size the device's
    box-average is a no-op and its own Atkinson dither is the only thing that
    touches the pixels. Saved 8-bit uncompressed — BI_RGB with a 256-entry
    grey palette, which is one of the depths the parser lists.
    """
    return tbi_canvas(im, fit=fit, adjust=adjust)


def sleep_preview(canvas):
    """
    What the device will actually paint from that BMP.

    Its own algorithm, not an approximation: Atkinson to four levels, the same
    `_atkinson` this tool already uses for 2-bit pages. A preview of the
    greyscale would be a preview of something nobody sees.
    """
    return Image.fromarray(_atkinson(np.asarray(canvas.convert("L")), 4))


# ----------------------------------------------------------------------------
# paper view — the page as the GLASS will show it, not as a monitor does
#
# A monitor is the cruel display for a dither, four ways at once: it shows the
# page over twice its physical size (235 dpi panel vs ~96 dpi screen), so the
# eye cannot integrate the dots; it puts pure black on glowing white at
# ~1000:1 where e-paper is soft ink on paper-grey at ~15:1; its pixels are
# razor-edged squares where e-ink microcapsules bleed slightly into their
# neighbours; and any naive shrink of a dither point-samples it, which the
# converter spec forbids for exactly this reason. So a preview that is honest
# about the pixels is dishonest about the picture — the device will look
# BETTER than the preview, which is the wrong direction to mislead in.
# ----------------------------------------------------------------------------

PANEL_DPI = 235
EINK_BLACK = 58     # e-paper "black": dark grey ink, not monitor black
EINK_WHITE = 213    # e-paper "white": paper grey, not backlight white
EINK_BLEED = 0.5    # microcapsule spread, in panel pixels


def paper_view(im, screen_dpi=96.0, zoom=1.0):
    """
    Simulate the panel: true physical size, averaged shrink, paper tones.

    Order matters. The bleed is applied at panel resolution (that is where the
    physics happens), the shrink AVERAGES (Image.BOX) because a dither carries
    its tone in pixel-level variation and sampling it makes noise, and the
    tone map to ink-on-paper comes last. `zoom` above 1 gives a magnified
    paper view that keeps the tones honest even when the size is not.
    """
    from PIL import ImageFilter
    g = im.convert("L")
    if EINK_BLEED > 0:
        g = g.filter(ImageFilter.GaussianBlur(EINK_BLEED))
    s = (screen_dpi / PANEL_DPI) * zoom
    nw = max(1, int(round(g.width * s)))
    nh = max(1, int(round(g.height * s)))
    g = g.resize((nw, nh), Image.BOX if s < 1.0 else Image.LANCZOS)
    a = np.asarray(g, dtype=np.float32) / 255.0
    a = EINK_BLACK + a * (EINK_WHITE - EINK_BLACK)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def open_picture(src, log=print):
    """A picture from a path or a link, as greyscale. The caller closes it."""
    if is_url(src):
        return download_image(src, log=log)
    with Image.open(src) as im:
        return im.convert("L").copy()


def tbi_white_runs(data):
    """
    How much of a wallpaper the device can skip.

    The hub draws a wallpaper by walking its bytes and skipping runs of 0xFF,
    so a picture's draw cost is roughly the bytes that are NOT solid white.
    Worth knowing before you commit to a dithered photograph: a dither puts a
    black dot in nearly every byte, and a picture that was 60% skippable as
    line art can be 3% once it is dithered.
    """
    a = np.frombuffer(data[TBI_HEADER:], np.uint8)
    return float((a == 0xFF).mean())


def tbi_image(data):
    """A finished .tbi back as a picture — what the panel would show."""
    bits = np.unpackbits(
        np.frombuffer(data[TBI_HEADER:], np.uint8).reshape(TBK_H, TBK_W // 8),
        axis=1, bitorder="big")
    return Image.fromarray((bits * 255).astype(np.uint8))


def run_wallpapers(input_path, out_dir, opts, log=print, progress=None,
                   should_stop=lambda: False, tick=no_tick):
    """Every picture in a folder, one file, or a link becomes a .tbi."""
    srcs = wallpaper_sources(input_path)
    if not srcs:
        log("No pictures found in %s" % input_path)
        return 0, 0
    os.makedirs(out_dir, exist_ok=True)
    fit = opts.get("wall_fit", False)
    dither = opts.get("wall_dither", "fs")
    grey = opts.get("wall_format", "tbi") == "bmp"
    if grey:
        log("Sleep art: %d picture(s), %s, greyscale BMP — NOT dithered here"
            % (len(srcs), "fitted whole" if fit else "cropped to fill"))
        log("The device Atkinson-dithers these to four-level grey itself; "
            "dithering them twice would be mud.")
    else:
        log("Wallpapers: %d picture(s), %s, %s dither"
            % (len(srcs), "fitted whole" if fit else "cropped to fill", dither))
    if not is_plain(opts.get("adjust")):
        log("Adjustments for every picture: %s" % adjust_summary(opts.get("adjust")))
    edited = sum(1 for _s, src in srcs
                 if adjust_key(src) in (opts.get("adjust_map") or {}))
    if edited:
        log("%d picture(s) have their own edit; those override the above." % edited)
    done = 0
    for i, (stem, src) in enumerate(srcs, 1):
        if should_stop():
            log("Stopped.")
            break
        name = tbi_filename(stem, ext=".bmp" if grey else ".tbi")
        dest = os.path.join(out_dir, name)
        tick("converting", i, len(srcs), stem)
        adj, own = adjust_for(src, opts)
        # Never skip an edited picture. The file on disk was made from whatever
        # the settings were last time, and there is no way to tell from it
        # whether that included this edit — keeping it would silently ignore
        # the change you just made in the editor.
        stale = own or not is_plain(adj)
        if not opts.get("redo", False) and os.path.isfile(dest) and not stale:
            log("  %s — already there" % name)
        else:
            try:
                im = (download_image(src, log=lambda m: None) if is_url(src)
                      else Image.open(src))
                try:
                    if grey:
                        canvas = make_sleep_bmp(im, fit=fit, adjust=adj)
                        data = None
                    else:
                        data = make_tbi(im, fit=fit, dither=dither, adjust=adj)
                finally:
                    im.close()
                tmp = dest + ".part"
                if grey:
                    # 8-bit uncompressed, which is BI_RGB with a grey palette —
                    # one of the depths the device's parser lists.
                    canvas.save(tmp, "BMP")
                else:
                    with open(tmp, "wb") as f:
                        f.write(data)
                _commit(tmp, dest)
                where = src if is_url(src) else os.path.basename(src)
                edit = ("   [%s]" % adjust_summary(adj)) if not is_plain(adj) else ""
                if grey:
                    log("  %s  <- %s%s   [greyscale, %d bytes — the device "
                        "dithers it]" % (name, where, edit,
                                         os.path.getsize(dest)))
                else:
                    white = tbi_white_runs(data)
                    log("  %s  <- %s%s   [%.0f%% skippable white — %s to draw]"
                        % (name, where, edit, 100 * white,
                           "fast" if white > 0.4 else
                           ("steady" if white > 0.12 else "slow")))
            except Exception as e:
                log("  ERROR on %s: %s" % (stem, e))
                continue
        done += 1
        if progress:
            progress(i, len(srcs))
    if grey:
        log("\nDone. %d picture(s). %s" % (done, SLEEP_ART_NOTE))
        log("A BMP works as a wallpaper too — the device dithers that one to "
            "1-bit. Grey is only ever the lock screen.")
    else:
        log("\nDone. %d wallpaper(s). Copy them to the card's root or "
            "/wallpapers." % done)
    return done, done


# ----------------------------------------------------------------------------
# epub — the spine, the cover, and the pictures
#
# The firmware's epub reader is text only: epubcore.cpp decodes character data
# inside <body>, and <img> appears nowhere in its layout path. Images are read
# in exactly one place, epubcover.cpp, and only to find the cover. So nothing
# done to the epub on a PC can make an illustration appear inline — the reader
# has no code that draws one.
#
# What CAN be done is put the pictures somewhere the device already knows how
# to draw: a .tbk, which is nothing but page images. The epub stays exactly as
# it is, so the text keeps reflowing at whatever font size you like, and the
# art becomes a small companion book you flip through.
# ----------------------------------------------------------------------------


_IMG_RE = re.compile(
    r"<(?:img|image)\b([^>]*?)/?>", re.I | re.S)
_SRC_RE = re.compile(
    r"(?:\bsrc|xlink:href|\bhref)\s*=\s*[\"']([^\"']+)[\"']", re.I)
def epub_spine(z):
    """The reading order, as hrefs inside the archive."""
    names = z.namelist()
    opf = None
    try:
        root = ElementTree.fromstring(z.read("META-INF/container.xml"))
        for rf in root.iter():
            if rf.tag.endswith("rootfile") and rf.get("full-path"):
                opf = rf.get("full-path")
                break
    except Exception:
        opf = None
    if not opf or opf not in names:
        opf = next((n for n in names if n.lower().endswith(".opf")), None)
    if not opf:
        return [], ""
    base = os.path.dirname(opf)
    try:
        tree = ElementTree.fromstring(z.read(opf))
    except Exception:
        return [], base
    items, order = {}, []
    for el in tree.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "item" and el.get("id"):
            items[el.get("id")] = el.get("href") or ""
        elif tag == "itemref" and el.get("idref"):
            order.append(el.get("idref"))
    out = []
    for idref in order:
        href = items.get(idref)
        if not href:
            continue
        full = os.path.normpath(os.path.join(base, href)).replace("\\", "/")
        if full in names:
            out.append(full)
    if not out:   # a spine we could not read: fall back to every document
        out = [n for n in names
               if n.lower().endswith((".xhtml", ".html", ".htm"))]
        out.sort(key=natural_path_key)
    return out, base


# ----------------------------------------------------------------------------
# epub artwork — pictures the reader draws, prepared here
#
# The reader gives every <img> in the body its own full page. Without help it
# prints the filename on that page; with a `toybox/<resolved entry>.tbi` entry
# in the zip it blits the picture we made. So the desktop does the scaling and
# the dithering, which is the whole point — the device has a streaming decoder
# and a band of RAM, and Floyd-Steinberg on flat line art done on-device comes
# out as a field of worms.
#
# NOTHING inside <body> is touched. The reading position is stored as a
# visible-codepoint offset, so inserting or removing a single character would
# move every bookmark after it. Adding zip entries moves nothing, and a reader
# that has never heard of Toybox ignores an entry the manifest never mentions —
# the book stays a valid EPUB.
# ----------------------------------------------------------------------------

TOYBOX_ART_PREFIX = "toybox/"


def jpeg_is_progressive(data):
    """
    Walk the JPEG markers: FFC0/FFC1 is baseline, FFC2 is progressive.

    Worth knowing because the device's decoder REFUSES a progressive JPEG and
    the firmware falls back to reading only the DC coefficients — one value per
    8x8 block, which is the picture at 1/8 scale, then enlarged to fill the
    panel. A 1404x2000 cover reaches the glass from a 175x250 decode: shapes
    survive, type does not. Commercial ebook covers are usually progressive,
    so this is the common case rather than the corner one.
    """
    if not data[:2] == b"\xff\xd8":
        return False
    i = 2
    n = len(data)
    while i < n - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m in (0xC0, 0xC1):
            return False
        if m == 0xC2:
            return True
        if m == 0xD8 or 0xD0 <= m <= 0xD7 or m == 0xFF:
            i += 2
            continue
        if i + 3 >= n:
            break
        i += 2 + ((data[i + 2] << 8) | data[i + 3])
    return False


def eighth_scale(size):
    """What the device's DC-only fallback actually decodes."""
    w, h = size
    return (max(1, (w + 7) // 8), max(1, (h + 7) // 8))


def epub_picture_report(path, log=print):
    """
    Which pictures in a book the device would see badly, and how badly.

    Returns (cover_entry, cover_note, n_images, n_progressive).
    """
    cover_entry = cover_note = None
    n_img = n_prog = 0
    try:
        with zipfile.ZipFile(path) as z:
            try:
                _im, cover_entry = epub_cover_image(path, log=lambda m: None)
                _im.close()
            except Exception:
                cover_entry = None
            if cover_entry:
                raw = z.read(cover_entry)
                if jpeg_is_progressive(raw):
                    try:
                        with Image.open(io.BytesIO(raw)) as c:
                            sz = c.size
                    except Exception:
                        sz = (0, 0)
                    dw, dh = eighth_scale(sz)
                    # The enlargement is against the size the cover is DRAWN
                    # at, which is the aspect-fit into 480x800 — not the full
                    # panel height. A 1404x2000 cover is drawn 480x684, so a
                    # 176x250 decode is stretched 2.7x, not 3.2x.
                    fit = (min(TBK_W / float(sz[0]), TBK_H / float(sz[1]))
                           if sz[0] and sz[1] else 0)
                    grow = (sz[0] * fit / dw) if (fit and dw) else 0
                    cover_note = ("cover is a PROGRESSIVE JPEG, %dx%d — on its "
                                  "own the device decodes %dx%d and stretches "
                                  "that %.1fx to draw it. The sidecar is what "
                                  "it will use instead."
                                  % (sz[0], sz[1], dw, dh, grow))
            for entry in epub_image_entries(z, log=lambda m: None):
                n_img += 1
                if entry == cover_entry:
                    continue
                try:
                    if jpeg_is_progressive(z.read(entry)):
                        n_prog += 1
                except Exception:
                    pass
    except Exception as e:
        log("      could not survey the pictures: %s" % e)
    return cover_entry, cover_note, n_img, n_prog


def art_entry_name(entry):
    """`OEBPS/Images/a.b.jpg` -> `toybox/OEBPS/Images/a.b.tbi`.

    Only the LAST extension is replaced, and the path is the resolved zip
    entry name — not the src attribute, which is relative to the document it
    was written in.
    """
    return TOYBOX_ART_PREFIX + os.path.splitext(entry)[0] + ".tbi"


def epub_image_entries(z, log=print):
    """
    Every image the reader will put on a page, as resolved entry names, in
    reading order and without repeats.
    """
    names = set(z.namelist())
    spine, _base = epub_spine(z)
    out, seen = [], set()
    for doc in spine:
        try:
            html = z.read(doc).decode("utf-8", "replace")
        except Exception:
            continue
        docdir = os.path.dirname(doc)
        for hit in _IMG_RE.finditer(html):
            src = _SRC_RE.search(hit.group(1))
            if not src:
                continue
            href = urllib.parse.unquote(src.group(1).split("#")[0])
            entry = os.path.normpath(os.path.join(docdir, href)).replace("\\", "/")
            if entry in names and entry not in seen:
                seen.add(entry)
                out.append(entry)
    return out


def add_epub_art(src, dest, opts, log=print, should_stop=lambda: False,
                 tick=no_tick):
    """
    Copy a book, adding one prepared picture per image.

    Returns (prepared, skipped, total). The copy is byte-for-byte at the
    content level: every original entry is written back with its own data and
    compression method, `mimetype` stays first and stored, and the only new
    entries are under `toybox/`.
    """
    stretch = bool(opts.get("art_stretch", False))
    dither = art_dither_value(opts.get("art_dither"))
    want_trim = bool(opts.get("art_trim", True))
    want_turn = bool(opts.get("art_turn", True))
    turned = 0
    tmp = dest + ".part"
    prepared = failed = 0
    trimmed = 0
    gained = []
    with zipfile.ZipFile(src) as zin:
        wanted = epub_image_entries(zin, log=log)
        # THE FIRST PICTURE IN READING ORDER IS THE COVER, AND A COVER IS NOT
        # TRIMMED. Everywhere else a flat border is dead space; on a cover it
        # is the design -- the band the title sits in, the frame the artist
        # drew. Trimming it crops into the art and rescales the whole thing,
        # so a book stops looking like its own cover.
        #
        # Positional rather than read off the OPF on purpose: this is about
        # the page the reader draws FIRST, and a book that opens on a title
        # plate or a publisher's mark wants the same treatment. The OPF's
        # declared cover is only used to say so in the log when the two
        # disagree, so a surprise is visible rather than silent.
        #
        # It is still FITTED, not cropped to fill. Filling the panel from a
        # 2:3 cover cuts 5% off each side, which was enough to take the end
        # off the title and the whole illustrator credit on the book this was
        # measured against. cover_block() refuses to crop the shelf sidecar
        # for the same reason.
        cover_entry = wanted[0] if wanted else None
        art = {}
        for i, entry in enumerate(wanted, 1):
            if should_stop():
                break
            tick("preparing artwork", i, len(wanted))
            try:
                with Image.open(io.BytesIO(zin.read(entry))) as im:
                    im.load()
                    pic = im
                    if want_trim and entry != cover_entry:
                        # The border is dead space once the picture is on the
                        # panel: take it before fitting, not after, so the
                        # scale is computed from the art rather than the frame.
                        cut = trim_border(im)
                        if cut is not im:
                            before = fit_gain(im)
                            after = fit_gain(cut)
                            trimmed += 1
                            gained.append(after / before if before else 1.0)
                            pic = cut
                    if want_turn and pic.width > pic.height * ART_WIDE:
                        # A landscape picture fitted upright into a portrait
                        # panel is tiny: a 2.2:1 plate covers 27% of the glass
                        # upright and 75% turned, measured in arttest.py.
                        # This is the one thing that CAN be done about a wide
                        # picture inline: the reader draws exactly one prepared
                        # image where the tag sits, so there is no second page
                        # to put a half on. Anticlockwise, matching the manga
                        # spread page, so both come upright the same way.
                        before = fit_gain(pic)
                        pic = pic.rotate(90, expand=True)
                        gained.append(fit_gain(pic) / before if before else 1.0)
                        turned += 1
                    # Fitted and centred on white, exactly as for a cover: an
                    # illustration gets the whole glass, and cropping one to
                    # fill would cut the edges off a plate.
                    art[art_entry_name(entry)] = make_tbi(
                        pic, fit=True, dither=dither, stretch=stretch)
                prepared += 1
            except Exception as e:
                failed += 1
                log("      cannot prepare %s (%s)" % (entry, e))
        infos = zin.infolist()
        if infos and infos[0].filename != "mimetype":
            log("      note: 'mimetype' is not this book's first entry — "
                "copying the order as found")
        with zipfile.ZipFile(tmp, "w") as zout:
            for info in infos:
                if info.filename.startswith(TOYBOX_ART_PREFIX):
                    continue          # ours from a previous run; rebuilt below
                data = zin.read(info.filename)
                out = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                out.external_attr = info.external_attr
                out.internal_attr = info.internal_attr
                out.create_system = info.create_system
                # mimetype must stay stored; everything else keeps its own
                # method so the book is unchanged in every way that shows.
                out.compress_type = (zipfile.ZIP_STORED
                                     if info.filename == "mimetype"
                                     else info.compress_type)
                zout.writestr(out, data)
            for name in sorted(art):
                # Stored: the pixels are already one bit and deflate saves a
                # few percent, while a stored entry lets the device seek
                # straight to them instead of inflating 48 KB to find them.
                zout.writestr(name, art[name], zipfile.ZIP_STORED)
    _commit(tmp, dest)
    if cover_entry:
        log("      cover (first page, kept whole and untrimmed)  <- %s"
            % cover_entry)
        if want_trim:
            # Only worth saying when the book's own idea of its cover is not
            # the page it opens on: it means the shelf sidecar and page one
            # are different pictures, which is a thing about the book rather
            # than a fault here, but it is confusing to meet by surprise.
            try:
                declared = epub_declared_cover(src)
            except Exception:
                declared = None
            if declared and declared != cover_entry:
                log("      note: the OPF calls %s the cover, but the book "
                    "opens on %s — the shelf uses the first, the first page "
                    "is the second" % (declared, cover_entry))
    if trimmed or turned:
        what = []
        if trimmed:
            what.append("trimmed a border off %d" % trimmed)
        if turned:
            what.append("turned %d wide picture(s) sideways" % turned)
        log("      %s of %d — %+.0f%% panel area on those"
            % (", ".join(what), prepared,
               100.0 * (sum(gained) / len(gained) - 1.0) if gained else 0.0))
    return prepared, failed, len(wanted)


def run_epubs(input_root, out_root, opts, log=print, progress=None,
              should_stop=lambda: False, tick=no_tick):
    """
    Step 2 for epubs: a Toybox-ready copy of a folder of books.

    Each book is copied across with a prepared picture added for every image
    it carries, and given a `.cover.tbi` sidecar. Nothing inside <body> is
    edited, so the book still opens anywhere else exactly as it did and every
    reading position it already had still points at the same word.
    """
    books = [p for p in find_books(input_root) if p.lower().endswith(EPUB_EXTS)]
    if not books:
        log("No .epub files under %s" % input_root)
        return 0, 0
    os.makedirs(out_root, exist_ok=True)
    log("Epubs: %d book(s) under %s" % (len(books), input_root))
    log("Text is never touched. Each picture gets a prepared toybox/ entry so "
        "the reader draws it instead of naming it.")
    done = with_art = 0
    for i, book in enumerate(books, 1):
        if should_stop():
            log("Stopped.")
            break
        stem = os.path.splitext(os.path.basename(book))[0]
        rel = os.path.dirname(os.path.relpath(book, input_root))
        dest_dir = os.path.join(out_root, rel) if rel != "." else out_root
        os.makedirs(dest_dir, exist_ok=True)
        # The shelf shows an EPUB's FILENAME, not its <dc:title>, so this name
        # is the book's name — never shortened, only sanitised.
        name = safe_name(stem) + ".epub"
        dest = os.path.join(dest_dir, name)
        rel = os.path.relpath(dest, out_root)
        fits, nbytes, shown_path = card_path_check(rel)
        if not fits:
            log("  SKIPPED %s — its card path is %d bytes, over the %d-byte "
                "limit, so the device would leave it off the shelf entirely.\n"
                "          %s\n"
                "          Shorten the filename or the folder by %d bytes."
                % (name, nbytes, CARD_PATH_MAX, shown_path,
                   nbytes - CARD_PATH_MAX))
            continue
        tick("preparing", i, len(books), stem)
        try:
            if opts.get("redo", False) or not os.path.isfile(dest):
                got, bad, total = add_epub_art(book, dest, opts, log=log,
                                               should_stop=should_stop, tick=tick)
                if total:
                    log("  %s  <- %d of %d picture(s) prepared%s"
                        % (name, got, total,
                           ", %d could not be read" % bad if bad else ""))
                    if got:
                        with_art += 1
                else:
                    log("  %s  (no pictures in this one)" % name)
            else:
                log("  %s — already there" % name)
                with_art += 1
        except Exception as e:
            log("  ERROR on %s: %s" % (stem, e))
            continue
        done += 1
        # cover sidecar
        side = cover_sidecar_path(dest)
        if opts.get("redo", False) or not os.path.isfile(side):
            try:
                im, where = book_cover_source(dest, log=log)
                if write_cover_sidecar(dest, cover_block(
                        im, adjust=opts.get("cover_adjust")), log=log):
                    log("      cover  <- %s" % where)
            except Exception as e:
                log("      no cover: %s" % e)
        _ce, note, n_img, n_prog = epub_picture_report(dest, log=log)
        if note:
            log("      %s" % note)
        if n_prog:
            log("      %d of %d illustration(s) are progressive too — all are "
                "prepared, so the device never has to decode one."
                % (n_prog, n_img))
        if progress:
            progress(i, len(books))
    log("\nDone. %d book(s) ready, %d carrying prepared artwork."
        % (done, with_art))
    log("Copy the folder to the card's /books. Each book still opens in any "
        "other reader exactly as it did.")
    return done, len(books)


# ----------------------------------------------------------------------------
# volume covers
#
# What is left of the old library section. The repackage step -- chapters
# regrouped into volumes without touching a pixel -- was removed when this
# became a converter and nothing else: it filed files, it did not make
# anything the Sticky reads.
# ----------------------------------------------------------------------------


def find_volume_cover(folder, volume):
    """
    A cover for volume N, from a folder of covers named by number.

    "1.jpg", "01.png", "Volume 3.jpg", "vol.03.webp" all match — the same
    number reader the chapters use, so a folder of covers does not need its
    own naming convention.
    """
    if not folder or not os.path.isdir(folder):
        return None
    for p in list_images(folder):
        n = chapter_number(os.path.splitext(os.path.basename(p))[0])
        try:
            if n is not None and int(n) == int(volume):
                return p
        except (TypeError, ValueError):
            continue
    return None


def _human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.0f %s" % (n, unit) if unit != "GB" else "%.1f GB" % n
        n /= 1024.0
    return "%d B" % n


def _number_story(names):
    """What the chapter numbering looks like, in one line."""
    nums = [chapter_number(n) for n in names]
    known = [x for x in nums if x is not None]
    if not known:
        return "no numbers in the names — they will be numbered by reading order"
    missing = len(nums) - len(known)
    halves = [x for x in known if isinstance(x, float) and x != int(x)]
    lo, hi = min(known), max(known)
    bits = ["%s to %s" % (format_chapter_number(lo, 1),
                          format_chapter_number(hi, 1))]
    whole = sorted({int(x) for x in known if x == int(x)})
    if whole:
        gaps = [w for w in range(int(whole[0]), int(whole[-1]) + 1)
                if w not in set(whole)]
        if gaps:
            shown = ", ".join(str(g) for g in gaps[:6])
            bits.append("%d missing (%s%s)" % (len(gaps), shown,
                                               " …" if len(gaps) > 6 else ""))
    if halves:
        bits.append("%d half chapter%s (%s%s)"
                    % (len(halves), "" if len(halves) == 1 else "s",
                       ", ".join(format_chapter_number(h, 1) for h in halves[:4]),
                       " …" if len(halves) > 4 else ""))
    if missing:
        bits.append("%d without a number" % missing)
    return ", ".join(bits)


def scan_source(path, group="auto", mode="strip", sample=10, log=None):
    """
    Read a folder's names and a few image headers, and say what is there.

    Returns a list of (label, text) lines and a list of warnings. Deliberately
    cheap: filenames, archive listings, and image headers only — a 78-series
    library should answer in a second, not a minute.
    """
    lines, warns = [], []
    path = (path or "").strip()
    if not path:
        return [("Nothing", "no folder chosen yet")], warns
    if is_url(path):
        urls = [u for u in re.split(r"[\s,]+", path) if u]
        return [("Links", "%d picture link(s)" % len(urls))], warns
    if not os.path.isdir(path):
        if os.path.isfile(path):
            return ([("File", os.path.basename(path)),
                     ("Size", _human_size(os.path.getsize(path)))], warns)
        return [("Nothing", "that folder does not exist")], warns

    lines.append(("Folder", os.path.basename(path.rstrip("/\\")) or path))

    if mode == "epub":
        books = [b for b in find_books(path) if b.lower().endswith(EPUB_EXTS)]
        lines.append(("Books", "%d .epub" % len(books)))
        if books:
            lines.append(("First", os.path.basename(books[0])))
            total = sum(os.path.getsize(b) for b in books)
            lines.append(("Size", _human_size(total)))
            long_paths = [b for b in books
                          if not card_path_check(os.path.relpath(b, path))[0]]
            if long_paths:
                warns.append("%d book(s) have a card path over %d bytes and "
                             "would be left off the shelf"
                             % (len(long_paths), CARD_PATH_MAX))
        else:
            warns.append("no .epub files here")
        return lines, warns

    try:
        jobs = find_jobs(path, group)
    except Exception as e:
        return lines + [("Problem", str(e))], ["could not read that folder"]
    names = [c for c, _s in jobs]
    if not names:
        warns.append("no .cbz files, chapter subfolders or images found here")
        return lines, warns

    archives = len(list_archives(path))
    kinds = []
    if archives:
        kinds.append("%d .cbz/.zip" % archives)
    subs = sum(1 for e in os.listdir(path)
               if os.path.isdir(os.path.join(path, e)) and list_images(os.path.join(path, e)))
    if subs:
        kinds.append("%d folder(s) of images" % subs)
    loose = len(list_images(path))
    if loose:
        kinds.append("%d loose image(s)" % loose)
    lines.append(("Chapters", "%d  (%s)" % (len(names), ", ".join(kinds) or "?")))
    lines.append(("First / last", "%s  …  %s" % (names[0], names[-1])))
    lines.append(("Numbering", _number_story(names)))

    ok, why, bad = ranges_can_apply(names)
    if not ok:
        warns.append("volume ranges will be refused — %s (%s)"
                     % (why, "; ".join(bad[:3])))

    # a few image headers: page size, and which pipeline these belong in
    pages = 0
    sizes = []
    try:
        for name, source in jobs[:3]:
            with source as paths:
                pages += len(paths)
                for p in paths[:sample]:
                    try:
                        with Image.open(p) as im:
                            sizes.append(im.size)
                    except Exception:
                        pass
    except Exception:
        pass
    if sizes:
        ws = sorted(w for w, _h in sizes)
        hs = sorted(h for _w, h in sizes)
        mw, mh = ws[len(ws) // 2], hs[len(hs) // 2]
        lines.append(("Typical page", "%d x %d px" % (mw, mh)))
        med = float(np.median([w / float(h) for w, h in sizes if h]))
        looks = "webtoon slices" if med < 0.50 else (
            "page scans" if med > 0.55 else "neither clearly")
        lines.append(("Look like", "%s (median aspect %.2f)" % (looks, med)))
        want = "strip" if med < 0.50 else ("page" if med > 0.55 else None)
        if want and want != mode:
            warns.append("these look like %s but the %s tab is selected"
                         % (looks, "Webtoon" if mode == "strip" else "Manga"))
        # Only meaningful for page scans: a "wide" webtoon slice is just a
        # short slice, not a double-page spread.
        spreads = (sum(1 for w, h in sizes if h and w / float(h) > 1.0)
                   if mode == "page" else 0)
        if spreads:
            lines.append(("Spreads", "%d of the %d pages sampled are double-page"
                          % (spreads, len(sizes))))
    if pages:
        lines.append(("Pages", "%d in the first %d chapter(s)"
                      % (pages, min(3, len(jobs)))))
    try:
        total = 0
        for r, _d, fs in os.walk(path):
            for f in fs:
                try:
                    total += os.path.getsize(os.path.join(r, f))
                except OSError:
                    pass
        lines.append(("Size", _human_size(total)))
    except Exception:
        pass
    return lines, warns


def guess_source_mode(input_dir, group="auto", sample=12):
    """
    Look at the shape of the source images and say which pipeline they want.

    Webtoon slices are tall ribbons; manga pages sit near 0.65-0.70 wide over
    tall. Measured across a webtoon and two manga chapters the two populations
    do not overlap — 86% of webtoon slices are below 0.45, against 2% of manga
    pages — so the median is a safe discriminator. Returns (mode, median) or
    (None, None) when there is nothing to look at.
    """
    try:
        jobs = find_jobs(input_dir, group)
        if not jobs:
            return None, None
        _, source = jobs[0]
        with source as paths:
            ratios = []
            for p in paths[:sample]:
                with Image.open(p) as im:      # header only, no decode
                    if im.height:
                        ratios.append(im.width / float(im.height))
    except Exception:
        return None, None
    if not ratios:
        return None, None
    med = float(np.median(ratios))
    if med < 0.50:
        return "strip", med
    if med > 0.55:
        return "page", med
    return None, med


def process_page_chapter(chapter, paths, sink, opts, volume=None, label=None,
                         log=print, should_stop=lambda: False, tick=no_tick):
    log("%s  (%d page%s)" % (chapter, len(paths), "" if len(paths) == 1 else "s"))
    tick("reading %d page%s" % (len(paths), "" if len(paths) == 1 else "s"),
         chapter=chapter)
    sink.begin_chapter(chapter, volume, label)
    n = 0
    for page in page_images(paths, opts, log=log):
        if should_stop():
            page.close()
            break
        n += 1
        tick("writing pages", n, len(paths), chapter)
        sink.add_page(page)
        page.close()
    tick("finishing the file", chapter=chapter)
    return sink.end_chapter()


def process_chapter(chapter, paths, sink, opts, volume=None, label=None,
                    log=print, should_stop=lambda: False, tick=no_tick):
    log("%s  (%d source image%s)" % (chapter, len(paths), "" if len(paths) == 1 else "s"))
    tbk = opts["format"] == "tbk"
    tick("reading %d image%s" % (len(paths), "" if len(paths) == 1 else "s"),
         chapter=chapter)

    # .tbk pages are a fixed size, so the strip must be exactly the page width —
    # a narrower source has to be scaled up rather than left short.
    strip = VirtualStrip(paths, opts["width"],
                         upscale=True if tbk else opts["upscale"],
                         side_trim=bool(opts.get("side_trim", False)), log=log)
    log("    strip: %d x %d px" % (strip.width, strip.height))

    if tbk:
        # Two ways to aim.
        #
        # The original: sit at 75% of the panel so the gutter search has room
        # on BOTH sides of its target. Clean cuts, but the page then arrives
        # ~200 rows short and `fit_tbk` fills those rows by repeating the last
        # row of art -- a visible vertical smear down a third of the glass.
        #
        # "Fill the panel": aim AT the ceiling and let the search look only
        # backwards. The window is the same size, it just points one way, so
        # cuts still land in gutters -- and the page arrives full height, so
        # there is almost nothing left to pad. Measured on the sample
        # chapters: repeated rows fall from a third of the page to a few
        # percent, and the art lands about a third larger.
        cap = int(opts["height"])
        if opts.get("tbk_fill"):
            page_h = cap
            max_h = cap
        else:
            page_h = max(50, int(cap * opts.get("tbk_target", 0.75)))
            max_h = max(cap, int(cap * opts.get("tbk_reach", 1.0)))
    else:
        page_h = opts["height"]
        if strip.width and opts["width"] and strip.width < opts["width"]:
            # The source is narrower than the page asked for and upscaling is
            # off, so the strip stayed at its own width. Keep the page's SHAPE
            # rather than its pixel height: a 720px-wide strip cut at 1448px is
            # far taller than the panel it is for, and the reader letterboxes
            # it into 58% of the screen. Cutting at the same proportion fills
            # the glass instead, at a fraction of the file size upscaling to
            # the panel width would have cost.
            page_h = max(50, int(round(page_h * strip.width / float(opts["width"]))))
            log("    source is %dpx wide, not %d: cutting at %dpx so the page "
                "keeps the screen's shape" % (strip.width, opts["width"], page_h))
        max_h = None
    profile = None
    if opts["smart"] or opts["trim"]:
        # The long quiet stretch: one pass over the whole strip. On a
        # 100,000px chapter this is tens of seconds with nothing to say.
        tick("scanning %d px for gutters" % strip.height, chapter=chapter)
        spread, ink = strip.row_profile()
        flat = _flat_mask(spread, ink, page_h)

        if opts["trim"]:
            keep = build_keep_mask(flat, int(opts["max_blank"]))
            removed = int(keep.size - keep.sum())
            if removed:
                strip = TrimmedStrip(strip, keep)
                flat = flat[keep]
                ink = ink[keep]
                log("    trimmed %d px of blank space (%.0f%%, ~%.0f pages saved)"
                    % (removed, removed * 100.0 / keep.size, removed / float(page_h)))

        profile = (flat, _smooth(ink, 15))

    pages = choose_cuts(strip, page_h, smart=opts["smart"],
                        tol_pct=opts["tolerance"], profile=profile,
                        max_h=max_h, log=log)

    sink.begin_chapter(chapter, volume, label)
    for i, (a, b) in enumerate(pages, 1):
        if should_stop():
            break
        tick("writing pages", i, len(pages), chapter)
        img = strip.crop(a, b)
        if tbk:
            # the writer forces the exact page size itself
            sink.add_page(img)
            img.close()
            continue
        page = fit_page(img, strip.width, opts["height"], opts["fit"])
        sink.add_page(page)
        page.close()
        if page is not img:
            img.close()
    tick("finishing the file", chapter=chapter)
    return sink.end_chapter()


# ----------------------------------------------------------------------------
# Test: a few real pages, rendered exactly as they would be written
#
# Every setting on these tabs is a guess until you have seen a page. A full run
# is minutes to hours; this is a handful of RANDOM pages through the SAME code
# the run uses, so what you are looking at is the output, not an impression of
# it. Random on purpose — page 1 of chapter 1 is the page every setting was
# already tuned against, and the one least likely to surprise you.
# ----------------------------------------------------------------------------

SAMPLE_STRIP_SLICES = 3      # source images per sampled webtoon chapter


def render_as_written(img, opts):
    """
    The page as the device will hold it, brought back to something showable.

    For .tbk that means actually quantising and unpacking again — the dither is
    the entire question a test is asked to answer, and a greyscale preview
    would hide it. For every other format the page IS the greyscale.
    """
    if opts.get("format") != "tbk":
        return img
    # fit_tbk first, exactly as TbkWriter.add_page does. A webtoon page comes
    # out of the cutter at its natural height and only becomes a full panel on
    # the way into the file; skipping this would preview a page the device
    # never sees.
    img = fit_tbk(img, int(opts.get("width", TBK_W)),
                  int(opts.get("height", TBK_H)))
    bpp = int(opts.get("bpp", 2))
    v = quantise_page(img, bpp, opts.get("dither", "fs"),
                      sharpen=opts.get("page_sharpen", 0.0),
                      ink_protect=opts.get("ink_protect", False))
    top = (1 << bpp) - 1
    return Image.fromarray((np.asarray(v, dtype=np.uint16) * 255 // top)
                           .astype(np.uint8), mode="L")


class _Collector:
    """A sink that keeps the pages instead of writing them."""

    def __init__(self, want, opts):
        self.want = want
        self.opts = opts
        self.pages = []

    def full(self):
        return len(self.pages) >= self.want

    def set_volume(self, volume):
        pass

    def already_done(self, name, volume=None):
        return False

    def begin_chapter(self, name, volume=None, label=None):
        self.chapter = name

    def add_page(self, img):
        if not self.full():
            self.pages.append((self.chapter, render_as_written(img, self.opts)))

    def end_chapter(self):
        return len(self.pages)

    def close(self):
        pass


def sample_pages(kind, src, opts, count=6, seed=None, log=lambda *_a: None):
    """
    A few finished pages, picked at random. Returns (pages, note).

    `pages` is a list of (label, image); `note` says what was sampled or why
    nothing could be. Deliberately reads as little as possible: one or two
    chapters, a few source images each.
    """
    import random
    rng = random.Random(seed)
    opts = dict(opts)
    src = (src or "").strip()

    if kind == "epub":
        books = [b for b in find_books(src) if b.lower().endswith(EPUB_EXTS)]
        if not books:
            return [], "No .epub files here."
        book = rng.choice(books)
        out = []
        with zipfile.ZipFile(book) as z:
            entries = epub_image_entries(z, log=log)
            rng.shuffle(entries)
            for entry in entries[:count]:
                try:
                    with Image.open(io.BytesIO(z.read(entry))) as im:
                        im.load()
                        pic = im
                        if opts.get("art_trim", True):
                            pic = trim_border(im)
                        if (opts.get("art_turn", True)
                                and pic.width > pic.height * ART_WIDE):
                            pic = pic.rotate(90, expand=True)
                        data = make_tbi(pic, fit=True,
                                        dither=art_dither_value(
                                            opts.get("art_dither")),
                                        stretch=opts.get("art_stretch", False))
                        out.append((os.path.basename(entry), tbi_image(data)))
                except Exception as e:
                    log("    cannot prepare %s (%s)" % (entry, e))
        return out, ("%s — %d of %d picture(s)"
                     % (os.path.basename(book), len(out), len(entries)))

    if kind == "wallpaper":
        sources = wallpaper_sources(src)
        if not sources:
            return [], "No pictures here."
        grey = opts.get("wall_format", "tbi") == "bmp"
        rng.shuffle(sources)
        out = []
        for label, path in sources[:count]:
            try:
                im = open_picture(path, log=log)
                adj = (opts.get("adjust_map") or {}).get(path,
                                                         opts.get("adjust"))
                if grey:
                    # The device's own Atkinson-to-four-levels, not the
                    # greyscale we hand it. Showing the greyscale would be
                    # showing a picture nobody ever sees.
                    canvas = make_sleep_bmp(im, fit=opts.get("wall_fit", False),
                                            adjust=adj)
                    out.append(("%s  ·  as the device will dither it" % label,
                                sleep_preview(canvas)))
                else:
                    data = make_tbi(im, fit=opts.get("wall_fit", False),
                                    dither=opts.get("wall_dither", "fs"),
                                    adjust=adj)
                    out.append(("%s  ·  %.0f%% white bytes"
                                % (label, 100 * tbi_white_runs(data)),
                                tbi_image(data)))
                im.close()
            except Exception as e:
                log("    cannot render %s (%s)" % (label, e))
        return out, ("%d picture(s), four-level grey" % len(out) if grey
                     else "%d picture(s)" % len(out))

    # strip / page
    try:
        jobs = find_jobs(src, opts.get("group", "auto"))
    except Exception as e:
        return [], "Could not read that folder: %s" % e
    if not jobs:
        return [], "No chapters here."
    order = list(range(len(jobs)))
    rng.shuffle(order)
    sink = _Collector(count, opts)
    used = []
    mode = opts.get("mode", "strip")
    for slot in order:
        if sink.full():
            break
        chapter, source = jobs[slot]
        try:
            with source as paths:
                if not paths:
                    continue
                if mode == "page":
                    # Page scans are independent, so take pages at random from
                    # anywhere in the chapter.
                    pick = sorted(rng.sample(range(len(paths)),
                                             min(count, len(paths))))
                    process_page_chapter(chapter, [paths[i] for i in pick],
                                         sink, opts, log=log,
                                         should_stop=sink.full)
                else:
                    # A strip has to be stitched before it can be cut, and
                    # stitching a whole chapter is the slow part. A few
                    # consecutive slices from a random point give real cuts at
                    # a fraction of the cost.
                    start = rng.randrange(max(1, len(paths)
                                              - SAMPLE_STRIP_SLICES + 1))
                    process_chapter(chapter,
                                    paths[start:start + SAMPLE_STRIP_SLICES],
                                    sink, opts, log=log, should_stop=sink.full)
                used.append(chapter)
        except Exception as e:
            log("    could not sample %s (%s)" % (chapter, e))
    note = "%d page(s) from %s" % (len(sink.pages), ", ".join(used[:3]) or "?")
    if mode != "page" and sink.pages:
        note += " — %d slices per chapter, so the cuts are real but the " \
                "chapter's own page count is not" % SAMPLE_STRIP_SLICES
    return sink.pages, note


def run_batch(input_dir, out_dir, opts, log=print, progress=None,
              should_stop=lambda: False, tick=no_tick):
    jobs = find_jobs(input_dir, opts["group"])
    if not jobs:
        log("No images found in %s" % input_dir)
        return 0, 0
    # Paths are measured from the output folder, because that folder is what
    # gets copied to the card's /books.
    card_root = out_dir if opts["format"] == "tbk" else None

    names = [c for c, _ in jobs]
    vol_mode = opts.get("volumes", "off")
    if vol_mode == "ranges":
        ok, why, bad = ranges_can_apply(names)
        if not ok:
            log("Volume ranges need chapter numbers, and these names cannot "
                "give them — %s:" % why)
            for b in bad:
                log("    %s" % b)
            log("Nothing was converted. Use 'every N chapters' instead, or "
                "rename the chapters so their numbers read in order.")
            return 0, 0

    labels = [None] * len(jobs)
    cover = None
    auto_cover = not opts.get("no_cover", False)
    # A webtoon is one story: every part carries the series cover. A manga
    # volume is a book of its own and gets its own cover.
    cover_scope = opts.get("cover_scope", "volume")
    if cover_scope not in ("series", "volume"):
        cover_scope = "volume"
    cover_dir = (opts.get("cover_dir") or "").strip()
    if (opts.get("cover") or "").strip():
        cover = load_cover(opts["cover"].strip(), opts["width"], opts["height"],
                           page_no=opts.get("cover_page", 1), log=log)
        adj = opts.get("cover_adjust")
        if cover is not None and not is_plain(adj):
            log("Cover adjustments: %s" % adjust_summary(adj))
    if opts["format"] == "tbk" and cover is None and auto_cover:
        if cover_scope == "series":
            log("Cover: one for the whole series, taken from the first book")
        elif cover_dir and os.path.isdir(cover_dir):
            log("Cover: from %s, matched to each volume by number"
                % os.path.basename(cover_dir.rstrip("/\\")))
        else:
            log("Cover: page 1 of each book")
    elif opts["format"] == "tbk" and cover is not None and cover_scope == "series":
        log("Cover: that picture, on every part of the series")
    tbk_kw = None
    if opts["format"] == "tbk":
        tbk_kw = dict(width=opts["width"], height=opts["height"],
                      bpp=opts.get("bpp", 2), rtl=opts.get("rtl", False),
                      dither=opts.get("dither", "fs"),
                      flat_pad=opts.get("flat_pad", False),
                      sidecar=opts.get("cover_sidecar", True),
                      sharpen=opts.get("page_sharpen", 0.0),
                      ink_protect=opts.get("ink_protect", False))
        log("TBK: %d x %d, %d-bit, %s dither, %s"
            % (opts["width"], opts["height"], tbk_kw["bpp"], tbk_kw["dither"],
               "right-to-left" if tbk_kw["rtl"] else "left-to-right"))
        if tbk_kw["sharpen"] or tbk_kw["ink_protect"]:
            log("     %s"
                % ", ".join([x for x in (
                    "lines sharpened x%.2f" % tbk_kw["sharpen"]
                    if tbk_kw["sharpen"] else "",
                    "solid ink kept solid" if tbk_kw["ink_protect"] else "")
                    if x]))

    if vol_mode == "off":
        order = list(range(len(jobs)))
        volumes = [None] * len(jobs)
        series = opts.get("series") or os.path.basename(
            os.path.abspath(input_dir).rstrip(os.sep))
        if series:
            out_dir = os.path.join(out_dir, safe_name(series))
        sink = ChapterSink(out_dir, opts["format"], img_ext=opts["img_ext"],
                           quality=opts["quality"], log=log, tbk=tbk_kw,
                           cover=cover, auto_cover=auto_cover,
                           cover_adjust=opts.get("cover_adjust"),
                           series=series, card_root=card_root,
                           cover_scope=cover_scope, grey=opts.get("grey", False))
        log("Found %d chapter(s).\n" % len(jobs))
    else:
        numbers, from_names = assign_chapter_numbers(names, log=log)
        order, volumes = plan_volumes(names, vol_mode,
                                      per_volume=opts.get("per_volume", 10),
                                      ranges_text=opts.get("volume_ranges", ""),
                                      numbers=numbers, log=log)
        c_width = max(3, len(str(max(numbers))))
        labels = [chapter_label(names[i], numbers[i], c_width, from_names)
                  for i in range(len(names))]
        v_width = len(str(max(volumes))) if volumes else 1
        series = opts.get("series") or os.path.basename(
            os.path.abspath(input_dir).rstrip(os.sep)) or "Volume"
        # <output>/<Series>/Volume 1.tbk — the series is a folder, which is how
        # the reader groups a library, and it takes the series name out of the
        # filename so the device's 39-character limit stops being a constraint.
        out_dir = os.path.join(out_dir, safe_name(series))
        sink = VolumeSink(out_dir, series, opts["format"], img_ext=opts["img_ext"],
                          quality=opts["quality"], volume_width=v_width, log=log,
                          tbk=tbk_kw, cover=cover, auto_cover=auto_cover,
                          cover_adjust=opts.get("cover_adjust"),
                          card_root=card_root, cover_scope=cover_scope,
                          cover_dir=cover_dir, grey=opts.get("grey", False))
        n_vols = len(set(volumes))
        log("Found %d chapter(s) -> %d volume(s) of \"%s\".\n"
            % (len(jobs), n_vols, series))
        if opts["format"] == "tbk" and n_vols > TBK_MAX_BOOKS:
            log("    warning: the Sticky's book list shows only %d titles, and this"
                % TBK_MAX_BOOKS)
            log("    is %d volumes. Raise chapters-per-volume, or keep one series"
                % n_vols)
            log("    on the card at a time.\n")

    total_pages = 0
    done = 0
    skipped = 0
    try:
        for step, slot in enumerate(order, 1):
            if should_stop():
                log("Stopped.")
                break
            chapter, source = jobs[slot]
            if not opts.get("redo", False) and sink.already_done(chapter, volumes[step - 1]):
                skipped += 1
                if progress:
                    progress(step, len(order))
                continue
            sink.set_volume(volumes[step - 1])
            try:
                run = (process_page_chapter if opts.get("mode") == "page"
                       else process_chapter)
                with source as paths:
                    total_pages += run(chapter, paths, sink, opts,
                                       volume=volumes[step - 1],
                                       label=labels[slot],
                                       log=log, should_stop=should_stop,
                                       tick=tick)
                done += 1
            except Exception as e:
                log("    ERROR on %s: %s" % (chapter, e))
                log(traceback.format_exc(limit=2))
            if progress:
                progress(step, len(order))
    finally:
        sink.close()

    if skipped:
        log("\nSkipped %d already converted. Tick \"Redo everything\" to rebuild."
            % skipped)
    log("Done. %d chapter(s), %d pages." % (done, total_pages))
    return done, total_pages


DEFAULTS = {
    "width": TBK_W,
    "height": TBK_H,
    "smart": True,
    "tolerance": 0.35,
    "fit": "none",
    "format": "images",
    "img_ext": "jpg",
    "quality": 90,
    "group": "auto",
    "upscale": False,
    "trim": False,
    "max_blank": 60,
    "volumes": "off",        # off | count | ranges
    "per_volume": 10,
    "volume_ranges": "",
    "series": "",
    "bpp": 2,               # .tbk only
    "dither": "fs",         # fs | serpentine | atkinson | none
    "page_sharpen": 0.0,    # unsharp after the resize, before the dither
    "ink_protect": False,   # force solid ink black after dithering
    "rtl": False,
    "tbk_target": 0.75,     # aim here, as a fraction of the page height
    "tbk_reach": 1.0,       # how far past it the cutter may look, x page height
    "tbk_fill": False,      # aim AT the panel height and search backwards
    "flat_pad": False,      # pad with a flat tone, not a smeared edge row
    "side_trim": False,     # crop the chapter's flat left/right bars
    "mode": "strip",        # strip = webtoon, page = conventional manga
    "trim_margins": "uniform",  # page mode: uniform | page | off
    "spreads": "split",     # page mode: split | split-keep | whole | off
    "spread_overlap": SPREAD_OVERLAP,   # how far each half reaches past centre
    "spread_rotate": False,             # turn the whole-spread page sideways
    "cover": "",            # tbk cover image; blank = page 1 of the book
    "no_cover": False,      # write no cover at all
    "cover_page": 1,        # which page, when the cover source is a cbz/folder
    "grey": False,          # write single-channel (greyscale) jpg/png/webp
    "cover_scope": "volume",  # volume = one per book; series = one for all
    "cover_dir": "",        # folder of covers named by volume number
    "redo": False,          # rebuild output that is already there
    "wall_format": "tbi",   # tbi = 1-bit, prepared here; bmp = grey sleep art
    "wall_fit": False,      # wallpaper: fit whole picture instead of filling
    "wall_dither": "fs",    # wallpaper: fs | none
    "adjust": {},           # editor: applies to every picture without its own
    "adjust_map": {},       # editor: per-picture edits, keyed by path or link
    "cover_adjust": {},     # editor: the chosen cover image only
    "cover_sidecar": True,  # also write <stem>.cover.tbi beside each .tbk
    "art_trim": True,       # epub artwork: crop the flat border before fitting
    "art_turn": True,       # epub artwork: turn a wide picture sideways
    "art_stretch": False,   # epub artwork: autocontrast 1% — for line art
    "art_dither": "fs",     # epub artwork: fs | none (threshold, for text plates)
    "page_split": "off",    # single page -> whole + parts: off | 2 | 3 | 4
}


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------


SETTINGS_NAME = "toybox_slicer.settings.json"
# The name this tool used before it became TOYBOX Slicer. Read when the
# new one is absent, so a rename never costs anybody their settings.
SETTINGS_OLD = "strip_slicer.settings.json"


def settings_path(name=None):
    name = name or SETTINGS_NAME
    here = os.path.dirname(os.path.abspath(__file__))
    if os.access(here, os.W_OK):
        return os.path.join(here, name)
    return os.path.join(os.path.expanduser("~"), name)


def load_settings():
    """
    The new file, or failing that the one Strip Slicer wrote.

    Read-and-adopt rather than rename: the old file is left alone, so going
    back to an older copy of the app finds its settings where it left them.
    The first save writes the new name and the old one stops being consulted.
    """
    for name in (SETTINGS_NAME, SETTINGS_OLD):
        try:
            with open(settings_path(name), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return {}


def save_settings(state, log=None):
    """Returns the error, if any — a silent failure here looks exactly like
    'the app forgot my settings', which is a miserable thing to debug."""
    try:
        with open(settings_path(), "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        return None
    except Exception as e:
        if log:
            log("Could not save settings to %s (%s)" % (settings_path(), e))
        return e


def open_image_editor(root, entries, index=0, adj_store=None, global_store=None,
                      fit_var=None, fixed_fit=None, dither_var=None,
                      fixed_dither=None, allow_crop=True, allow_scope=True,
                      grey_fn=None,
                      title="Adjust picture", on_done=None, log=print):
    """
    The editor: source on the left with a crop box, on the right the picture as
    the panel will actually render it, redrawn while you drag.

    A preview that is not dithered is a preview of the wrong thing — contrast
    and gamma are exactly the settings whose effect you cannot judge until you
    see where two levels put them.

    entries      [(label, key, loader)] — loader() returns a PIL Image
    adj_store    {key: adj}, written in place; None = no per-picture edits
    global_store {"adj": {...}} — the every-picture adjustment
    fit_var / dither_var
                 the tab's own tk vars, so framing and dithering are one
                 setting here and out there rather than two that disagree
    """
    import tkinter as tk
    from tkinter import ttk, messagebox
    try:
        from PIL import ImageTk
    except Exception:
        messagebox.showerror(APP_NAME,
                             "The editor needs Pillow's ImageTk, which is not "
                             "installed.\n\n    py -m pip install --upgrade pillow\n\n"
                             "Everything else keeps working without it.")
        return None
    if not entries:
        messagebox.showerror(APP_NAME, "Nothing to edit — point the input at a "
                                       "picture, a folder of them, or a link.")
        return None

    CANVAS_W, CANVAS_H = 380, 470
    PREV_W, PREV_H = 264, 440                 # 55% of 480x800, aspect exact
    ASPECT = TBK_W / float(TBK_H)             # 0.6 — the crop box is locked here

    win = tk.Toplevel(root)
    win.title("%s — %s" % (APP_NAME, title))
    win.transient(root)
    st = {
        "i": max(0, min(len(entries) - 1, index)),
        "img": None,        # full-size source, greyscale
        "work": None,       # downscaled copy, for preview speed
        "shown": None,      # the rotated/tilted picture as drawn on the canvas
        "box": (0, 0, 1, 1),   # where it sits on the canvas: ox, oy, w, h
        "cache": {},
        "photo": None, "prev": None,
        "pending": None,
        "drag": None,
        "scope": "one" if adj_store is not None else "all",
        "loading": False,
    }
    vals = {
        "rotate": tk.IntVar(value=0),
        "tilt": tk.StringVar(value="0.0"),
        "auto": tk.BooleanVar(value=False),
        "brightness": tk.StringVar(value="1.00"),
        "contrast": tk.StringVar(value="1.00"),
        "gamma": tk.StringVar(value="1.00"),
        "sharpen": tk.StringVar(value="0.00"),
        "crop": [None],
        "lock": tk.BooleanVar(value=True),
    }
    v_scope = tk.StringVar(value=st["scope"])

    def num(name, default=1.0):
        try:
            return float(vals[name].get())
        except (TypeError, ValueError):
            return default

    def current():
        a = {"rotate": vals["rotate"].get(), "tilt": num("tilt", 0.0),
             "auto": bool(vals["auto"].get()), "brightness": num("brightness"),
             "contrast": num("contrast"), "gamma": num("gamma"),
             "sharpen": num("sharpen", 0.0),
             "crop": vals["crop"][0] if st["scope"] == "one" else None}
        return clean_adjust(a)

    def load_into(a):
        a = clean_adjust(a)
        vals["rotate"].set(a["rotate"])
        vals["tilt"].set("%.1f" % a["tilt"])
        vals["auto"].set(a["auto"])
        for k in ("brightness", "contrast", "gamma", "sharpen"):
            vals[k].set("%.2f" % a[k])
        vals["crop"][0] = a["crop"]

    def fit_now():
        if fixed_fit is not None:
            return bool(fixed_fit)
        return bool(fit_var) and str(fit_var.get()).startswith("fit")

    def dither_now():
        if fixed_dither is not None:
            return fixed_dither
        if dither_var is None:
            return "fs"
        return wall_dither_value(str(dither_var.get()))

    # ---- source picture -----------------------------------------------------

    def load_entry():
        label, key, loader = entries[st["i"]]
        if key in st["cache"]:
            st["img"], st["work"] = st["cache"][key]
            return True
        lbl_name.config(text="loading %s…" % label)
        win.update_idletasks()
        try:
            im = loader()
            if im is None:
                raise ValueError("nothing came back")
            g = im.convert("L")
            g.load()
        except Exception as e:
            lbl_name.config(text="cannot read %s — %s" % (label, e))
            st["img"] = st["work"] = None
            return False
        work = g.copy()
        # A 6000px phone photo through the whole pipeline on every slider tick
        # is a second a frame. 1100px is far more than 480x800 can show.
        work.thumbnail((1100, 1100), Image.LANCZOS)
        st["cache"][key] = (g, work)
        st["img"], st["work"] = g, work
        return True

    def refresh_all():
        if not load_entry():
            return
        label, key, _ = entries[st["i"]]
        stored = (adj_store or {}).get(key)
        if st["scope"] == "one":
            load_into(stored if stored is not None
                      else (global_store or {}).get("adj") or {})
        else:
            load_into((global_store or {}).get("adj") or {})
        draw_source()
        render()
        sync_labels()

    def sync_labels():
        label, key, _ = entries[st["i"]]
        n = len(entries)
        lbl_name.config(text="%s%s" % (label, "   (%d of %d)" % (st["i"] + 1, n)
                                       if n > 1 else ""))
        edited = sorted((adj_store or {}).keys())
        lbl_state.config(text="This picture: %s        Every picture: %s"
                         % (adjust_summary((adj_store or {}).get(key)),
                            adjust_summary((global_store or {}).get("adj"))))
        lbl_count.config(text="%d picture(s) edited individually" % len(edited)
                         if edited else "")

    def draw_source():
        if st["work"] is None:
            return
        a = current()
        a["crop"] = None                      # the box is drawn, not applied
        shown = adjust_geometry(st["work"], a)
        st["shown"] = shown
        s = min(CANVAS_W / float(shown.width), CANVAS_H / float(shown.height))
        dw, dh = max(1, int(shown.width * s)), max(1, int(shown.height * s))
        ox, oy = (CANVAS_W - dw) // 2, (CANVAS_H - dh) // 2
        st["box"] = (ox, oy, dw, dh)
        st["photo"] = ImageTk.PhotoImage(shown.resize((dw, dh), Image.LANCZOS))
        canvas.delete("all")
        canvas.create_image(ox, oy, anchor="nw", image=st["photo"])
        draw_box()

    def draw_box():
        canvas.delete("crop")
        c = vals["crop"][0]
        if not c or st["scope"] != "one" or not allow_crop:
            return
        ox, oy, dw, dh = st["box"]
        l, t, r, b = c
        x0, y0 = ox + l * dw, oy + t * dh
        x1, y1 = ox + r * dw, oy + b * dh
        # Shade the four strips outside the box rather than the box itself, so
        # what stays is shown at full brightness.
        for rect in ((ox, oy, ox + dw, y0), (ox, y1, ox + dw, oy + dh),
                     (ox, y0, x0, y1), (x1, y0, ox + dw, y1)):
            canvas.create_rectangle(*rect, fill="#000000", stipple="gray50",
                                    outline="", tags="crop")
        canvas.create_rectangle(x0, y0, x1, y1, outline="#ffcc00", width=2,
                                tags="crop")

    # ---- crop dragging ------------------------------------------------------

    def to_frac(x, y):
        ox, oy, dw, dh = st["box"]
        return (max(0.0, min(1.0, (x - ox) / float(dw))),
                max(0.0, min(1.0, (y - oy) / float(dh))))

    def on_press(e):
        if st["scope"] != "one" or not allow_crop or st["shown"] is None:
            return
        c = vals["crop"][0]
        ox, oy, dw, dh = st["box"]
        if c:
            l, t, r, b = c
            x0, y0, x1, y1 = ox + l * dw, oy + t * dh, ox + r * dw, oy + b * dh
            if x0 + 6 < e.x < x1 - 6 and y0 + 6 < e.y < y1 - 6:
                st["drag"] = ("move", e.x, e.y, c)
                return
        st["drag"] = ("new", e.x, e.y, None)

    def on_drag(e):
        if not st["drag"]:
            return
        kind, ax, ay, c0 = st["drag"]
        ox, oy, dw, dh = st["box"]
        if kind == "new":
            x, y = e.x, e.y
            if vals["lock"].get():
                # Lock to the panel's own 480x800. The displayed picture is a
                # uniform scale of the source, so locking in canvas pixels is
                # the same as locking in source pixels.
                w, h = abs(x - ax), abs(y - ay)
                if w < 4 and h < 4:
                    return
                if w / max(1.0, float(h)) > ASPECT:
                    w = h * ASPECT
                else:
                    h = w / ASPECT
                x = ax + (w if x >= ax else -w)
                y = ay + (h if y >= ay else -h)
            l, t = to_frac(min(ax, x), min(ay, y))
            r, b = to_frac(max(ax, x), max(ay, y))
        else:
            l0, t0, r0, b0 = c0
            fx, fy = (e.x - ax) / float(dw), (e.y - ay) / float(dh)
            fx = max(-l0, min(1.0 - r0, fx))
            fy = max(-t0, min(1.0 - b0, fy))
            l, t, r, b = l0 + fx, t0 + fy, r0 + fx, b0 + fy
        if (r - l) > 0.01 and (b - t) > 0.01:
            vals["crop"][0] = (l, t, r, b)
            draw_box()

    def on_release(_e):
        if st["drag"]:
            st["drag"] = None
            schedule()

    # ---- preview ------------------------------------------------------------

    def schedule(*_a):
        if st["pending"] is not None:
            try:
                win.after_cancel(st["pending"])
            except Exception:
                pass
        st["pending"] = win.after(70, render)

    def render():
        st["pending"] = None
        if st["work"] is None:
            return
        a = current()
        grey = bool(grey_fn and grey_fn())
        try:
            tone = tbi_canvas(st["work"], fit=fit_now(), adjust=a)
            if grey:
                # Sleep art: the DEVICE dithers, to four-level Atkinson grey.
                # Previewing 1-bit Floyd-Steinberg here would be previewing a
                # file nobody writes — so show the device's own algorithm.
                bw = sleep_preview(tone)
            else:
                bw = dither_1bit(tone, dither_now())
        except Exception as e:
            lbl_state.config(text="preview failed: %s" % e)
            return
        st["full"] = bw
        # The dither control belongs to the 1-bit route; in grey mode the
        # device owns the dither and a live-looking box would be a lie.
        try:
            cb_d.config(state="disabled" if grey else "readonly")
        except Exception:
            pass
        # Averaged down, so what you see is the tone the dither produces at
        # reading distance. The 1:1 button is there for the pattern itself.
        show = bw.convert("L").resize((PREV_W, PREV_H), Image.LANCZOS)
        st["prev"] = ImageTk.PhotoImage(show)
        prev.config(image=st["prev"])
        # Ink coverage alone is a poor guide: Floyd-Steinberg preserves mean
        # brightness, so contrast can be doubled and the figure barely moves.
        # What contrast actually costs you is the ends — measured here, before
        # the dither, because after it every pixel is already black or white.
        arr = np.asarray(tone, dtype=np.uint8)
        black = 100.0 * float((arr <= 4).mean())
        white = 100.0 * float((arr >= 251).mean())
        if grey:
            lbl_ink.config(text="four-level grey — the DEVICE dithers this   "
                                "·   %.1f%% crushed to black, %.1f%% blown "
                                "to white" % (black, white))
        else:
            ink = 100.0 * (1.0 - float(np.asarray(bw, dtype=bool).mean()))
            lbl_ink.config(text="%.0f%% inked   ·   %.1f%% crushed to black, "
                                "%.1f%% blown to white" % (ink, black, white))
        sync_labels()

    def full_size():
        if st.get("full") is None:
            return
        w = tk.Toplevel(win)
        w.title("1:1 — %s" % entries[st["i"]][0])
        keep = ImageTk.PhotoImage(st["full"].convert("L"))
        lab = ttk.Label(w, image=keep)
        lab.image = keep
        lab.pack()
        ttk.Label(w, foreground="#666", font=("", 8), padding=6,
                  text="Actual pixels, as the panel gets them. This is where "
                       "you judge the dither pattern; the small preview is "
                       "where you judge tone.").pack()

    # ---- store --------------------------------------------------------------

    def commit(_e=None):
        """Save what is on screen into whichever scope is selected."""
        label, key, _ = entries[st["i"]]
        a = current()
        if st["scope"] == "one" and adj_store is not None:
            if is_plain(a):
                adj_store.pop(key, None)
            else:
                adj_store[key] = a
        elif global_store is not None:
            a = dict(a)
            a["crop"] = None            # a crop box means nothing across pictures
            global_store["adj"] = {} if is_plain(a) else a
        sync_labels()

    def step(d):
        commit()
        st["i"] = (st["i"] + d) % len(entries)
        refresh_all()

    def reset_all():
        load_into({})
        draw_source()
        schedule()

    def drop_this():
        label, key, _ = entries[st["i"]]
        if adj_store is not None:
            adj_store.pop(key, None)
        refresh_all()

    def on_scope(*_a):
        st["scope"] = v_scope.get()
        for w in (chk_lock, btn_crop):
            try:
                w.config(state="normal" if st["scope"] == "one" else "disabled")
            except Exception:
                pass
        refresh_all()

    def finish():
        commit()
        if on_done:
            on_done()
        win.destroy()

    # ---- layout -------------------------------------------------------------

    top = ttk.Frame(win, padding=(10, 8, 10, 0))
    top.pack(fill="x")
    lbl_name = ttk.Label(top, text="", font=("", 10, "bold"))
    lbl_name.pack(side="left")
    if len(entries) > 1:
        ttk.Button(top, text="▶", width=3, command=lambda: step(1)).pack(side="right")
        ttk.Button(top, text="◀", width=3, command=lambda: step(-1)).pack(side="right", padx=(0, 3))
        ttk.Label(top, foreground="#666", font=("", 8),
                  text="stepping saves this picture's edit  ").pack(side="right")

    mid = ttk.Frame(win, padding=(10, 8, 10, 0))
    mid.pack(fill="both", expand=True)

    left = ttk.LabelFrame(mid, text=" Source — drag a crop box ", padding=6)
    left.pack(side="left")
    canvas = tk.Canvas(left, width=CANVAS_W, height=CANVAS_H, background="#2b2b2b",
                       highlightthickness=0)
    canvas.pack()
    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)

    right = ttk.LabelFrame(mid, text=" On the Sticky ", padding=6)
    right.pack(side="left", padx=(10, 0))
    prev = ttk.Label(right)
    prev.pack()
    lbl_ink = ttk.Label(right, foreground="#666", font=("", 8), text="")
    lbl_ink.pack(pady=(4, 0))
    ttk.Button(right, text="See it 1:1", width=12, command=full_size).pack(pady=(4, 0))

    ctl = ttk.Frame(win, padding=(10, 8, 10, 0))
    ctl.pack(fill="x")

    def slider(parent, key, lo, hi, text, hint, row):
        ttk.Label(parent, text=text, width=11).grid(row=row, column=0, sticky="w",
                                                    pady=2)
        val = ttk.Label(parent, textvariable=vals[key], width=5, foreground="#333")
        val.grid(row=row, column=2, sticky="w", padx=(6, 0))

        def moved(v):
            vals[key].set("%.2f" % float(v))
            schedule()
        sc = ttk.Scale(parent, from_=lo, to=hi, orient="horizontal", length=210,
                       command=moved)
        sc.set(float(vals[key].get()))
        sc.grid(row=row, column=1, sticky="w")
        ttk.Label(parent, foreground="#666", font=("", 8), text=hint
                  ).grid(row=row, column=3, sticky="w", padx=(10, 0))
        return sc

    rrow = ttk.Frame(ctl)
    rrow.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 4))
    ttk.Label(rrow, text="Rotate", width=11).pack(side="left")

    def turn(d):
        vals["rotate"].set((vals["rotate"].get() + d) % 360)
        vals["crop"][0] = None          # the box belonged to the old orientation
        draw_source()
        schedule()

    ttk.Button(rrow, text="⟲", width=3, command=lambda: turn(-90)).pack(side="left")
    ttk.Button(rrow, text="⟳", width=3, command=lambda: turn(90)).pack(side="left", padx=3)
    ttk.Label(rrow, textvariable=vals["rotate"], width=4).pack(side="left")

    def tilted(v):
        vals["tilt"].set("%.1f" % float(v))
        draw_source()
        schedule()

    ttk.Label(rrow, text="  Straighten").pack(side="left")
    sc_tilt = ttk.Scale(rrow, from_=-10, to=10, orient="horizontal", length=150,
                        command=tilted)
    sc_tilt.set(0.0)
    sc_tilt.pack(side="left", padx=6)
    ttk.Label(rrow, textvariable=vals["tilt"], width=5).pack(side="left")
    ttk.Label(rrow, foreground="#666", font=("", 8),
              text="  frame kept — crop in to hide the corners").pack(side="left")

    arow = ttk.Frame(ctl)
    arow.grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 2))
    ttk.Label(arow, text="Levels", width=11).pack(side="left")
    ttk.Checkbutton(arow, text="Auto-levels", variable=vals["auto"],
                    command=schedule).pack(side="left")
    ttk.Label(arow, foreground="#666", font=("", 8),
              text="  stretches the histogram to full black-to-white first — "
                   "usually the right starting point").pack(side="left")

    grid = ttk.Frame(ctl)
    grid.grid(row=2, column=0, columnspan=4, sticky="w")
    slider(grid, "brightness", 0.4, 2.0, "Brightness",
           "lifts everything, whites included", 0)
    slider(grid, "contrast", 0.4, 2.5, "Contrast",
           "widens the gap; too much and shadows go solid", 1)
    slider(grid, "gamma", 0.4, 2.5, "Gamma",
           "midtones only — the one that rescues a dark photo", 2)
    slider(grid, "sharpen", 0.0, 2.0, "Sharpen",
           "applied after the downscale, where it counts", 3)

    crow = ttk.Frame(ctl)
    crow.grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))
    chk_lock = ttk.Checkbutton(crow, text="Lock the crop box to 480x800",
                               variable=vals["lock"])
    chk_lock.pack(side="left")
    btn_crop = ttk.Button(crow, text="Clear crop", width=12,
                          command=lambda: (vals["crop"].__setitem__(0, None),
                                           draw_box(), schedule()))
    btn_crop.pack(side="left", padx=8)
    ttk.Button(crow, text="Reset all", width=10, command=reset_all).pack(side="left")
    if adj_store is not None:
        ttk.Button(crow, text="Forget this picture's edit", width=24,
                   command=drop_this).pack(side="left", padx=8)

    if allow_scope and adj_store is not None and global_store is not None:
        srow = ttk.Frame(ctl)
        srow.grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(srow, text="Apply to", width=11).pack(side="left")
        ttk.Radiobutton(srow, text="this picture", value="one", variable=v_scope
                        ).pack(side="left")
        ttk.Radiobutton(srow, text="every picture", value="all", variable=v_scope
                        ).pack(side="left", padx=(10, 0))
        ttk.Label(srow, foreground="#666", font=("", 8),
                  text="  every picture = tone only, no crop; a picture with its "
                       "own edit ignores it").pack(side="left")
        v_scope.trace_add("write", on_scope)

    lbl_state = ttk.Label(win, foreground="#444", font=("", 8), padding=(10, 6, 10, 0))
    lbl_state.pack(anchor="w")
    lbl_count = ttk.Label(win, foreground="#666", font=("", 8), padding=(10, 0, 10, 0))
    lbl_count.pack(anchor="w")

    brow = ttk.Frame(win, padding=10)
    brow.pack(fill="x")
    ttk.Button(brow, text="Done", width=12, command=finish).pack(side="right")
    ttk.Button(brow, text="Cancel", width=10,
               command=win.destroy).pack(side="right", padx=6)

    if fit_var is not None:
        ttk.Label(brow, text="Framing").pack(side="left")
        cb_f = ttk.Combobox(brow, textvariable=fit_var, state="readonly", width=32,
                            values=["fill the panel — crop the overflow",
                                    "fit the whole picture — bars at the edges"])
        cb_f.pack(side="left", padx=(6, 12))
        fit_var.trace_add("write", schedule)
    cb_d = None
    if dither_var is not None:
        ttk.Label(brow, text="Dithering").pack(side="left")
        cb_d = ttk.Combobox(brow, textvariable=dither_var, state="readonly",
                            width=30,
                            values=[t for t, _v in WALL_DITHER_CHOICES])
        cb_d.pack(side="left", padx=6)
        dither_var.trace_add("write", schedule)

    on_scope()
    win.protocol("WM_DELETE_WINDOW", finish)
    # The handle exists so the editor can be driven without a display: every
    # control's behaviour is a closure in here, and a GUI whose logic can only
    # be reached by clicking it is a GUI that never gets tested.
    return {"win": win, "canvas": canvas, "vals": vals, "state": st,
            "dither_box": cb_d,
            "scope": v_scope, "render": render, "commit": commit, "step": step,
            "reset": reset_all, "forget": drop_this, "load": load_into,
            "turn": turn, "press": on_press, "drag": on_drag,
            "release": on_release, "finish": finish}


def launch_gui():
    import threading
    import queue
    import time
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Tk()
    root.title(APP_NAME)
    root.geometry("820x680")
    root.minsize(720, 560)

    state = load_settings()
    remembered = {}

    # ------------------------------------------------------------------
    # Each tab owns its own settings, folders included.
    #
    # Converting and making a wallpaper read from different folders, and
    # those used to overwrite each other every time the tab changed, which is
    # the whole reason for this split. Variables are namespaced per tab in the
    # settings file ("cv.in"), and a file written by an older version — which
    # had one flat "in" — seeds every tab from it.
    # ------------------------------------------------------------------

    migrated = set()

    def mkvars(prefix, spec):
        out = {}
        for name, default in spec.items():
            key = "%s.%s" % (prefix, name)
            if key in state:
                saved = state[key]
            else:
                saved = state.get(name)
                if saved is not None:
                    migrated.add(key)
            if isinstance(saved, str):
                saved = LEGACY_LABELS.get(saved, saved)
            if isinstance(default, bool):
                var = tk.BooleanVar(value=default)
            elif isinstance(default, int):
                var = tk.IntVar(value=default)
            else:
                var = tk.StringVar(value=default)
            if saved is not None:
                try:
                    var.set(saved)
                except Exception:
                    pass
            out[name] = var
            remembered[key] = var
        return out

    # ------------------------------------------------------------------
    # One Convert flow.
    #
    # There used to be four converting tabs (Webtoon, Manga, Kobo, Epub),
    # each carrying its own copy of the same settings. But the app already
    # KNOWS most of what those tabs asked: it detects webtoon slices vs page
    # scans by measuring, and detects epubs by extension. And the device is
    # no longer a question at all -- this tool is for the Sticky. So there is
    # one Convert tab, one settings namespace ("cv."), and one question:
    # where is it. Everything tuned lives behind Advanced.
    # ------------------------------------------------------------------

    SRC_AUTO = "auto — let the scan decide"
    SRC_CHOICES = [(SRC_AUTO, "auto"), ("webtoon — long strip", "strip"),
                   ("manga — page scans", "page"), ("epub books", "epub")]

    CV = {
        "in": "", "out": "",
        "src": "auto — let the scan decide",
        # The panel's own size and format. Kept as variables because the
        # engine and the run preview read them, not because anything sets
        # them any more -- this tool writes 480x800 .tbk and nothing else.
        "w": str(TBK_W), "h": str(TBK_H),
        "fmt": "tbk", "ext": "jpg", "q": 90,
        # rendering (Sticky)
        "bpp": "2-bit (4 levels)", "dither": "Floyd–Steinberg",
        "sharp_lines": False, "ink_keep": False,
        "cover": "", "cover_page": 1, "cover_dir": "", "sidecar": True,
        # cutting (webtoon)
        "smart": True, "tol": 35, "fit": "none", "upscale": False,
        "trim": False, "blank": 60,
        "side_trim": False, "tbk_fill": False, "flat_pad": False,
        # pages (manga)
        "mtrim": "uniform — same crop on every page",
        "page_split": "no — one page as it comes",
        "spread": "split into two pages", "sp_over": int(SPREAD_OVERLAP * 100),
        "sp_turn": False, "rtl": False,
        # epub artwork
        "art_stretch": False, "art_trim": True, "art_turn": True,
        "art_dither": "photo dither (Floyd–Steinberg)",
        "vol_on": False, "vol_mode": "count", "per_vol": 10, "ranges": "",
        "series": "", "redo": False, "group": "auto",
    }
    WP = {"in": "", "out": "", "url": "", "redo": False,
          "wfmt": ".tbi wallpaper — 1-bit, dithered here",
          "wfit": "fill the panel — crop the overflow",
          "wdither": "photo dither (Floyd–Steinberg)"}
    IN = {"file": "", "recover_dir": ""}

    # Carry settings over from the tab-per-kind era, once. Cutting lived on
    # the Webtoon tab, pages on Manga, epub artwork on Epub (or, before that,
    # on Library under "lb."). Folders come from whichever converting tab had
    # one, favouring Manga — the middle of KS's library -> convert -> card
    # flow. A remembered series name is deliberately NOT carried: the input
    # folder names the series, and a stale name was a real shipped bug.
    if not any(k.startswith("cv.") for k in state):
        def carry(dst, *srcs):
            for k in srcs:
                if k in state:
                    state["cv." + dst] = state[k]
                    return
        for k in ("smart", "tol", "fit", "upscale", "trim", "blank"):
            carry(k, "wt." + k)
        for k in ("mtrim", "spread", "sp_over", "sp_turn", "rtl"):
            carry(k, "mg." + k)
        for k in ("fmt", "ext", "q", "bpp", "dither", "sharp_lines",
                  "ink_keep", "cover", "cover_page", "sidecar", "group",
                  "vol_on", "vol_mode", "per_vol", "ranges"):
            carry(k, "mg." + k, "wt." + k)
        carry("cover_dir", "mg.cover_dir")
        for k in ("art_stretch", "art_trim", "art_turn", "art_dither"):
            carry(k, "ep." + k, "lb." + k)
        for k in ("in", "out"):
            carry(k, "mg." + k, "wt." + k, "kb." + k, "ep." + k)
    # A settings file from a version with a device picker can carry a size or
    # a format this build cannot write. The panel decides both now, so pin
    # them rather than letting a stale .cbz out of a box nobody can see.
    state["cv.fmt"] = "tbk"
    state["cv.w"], state["cv.h"] = str(TBK_W), str(TBK_H)
    state.pop("cv.device", None)

    cv = mkvars("cv", CV)
    wp = mkvars("wp", WP)
    ins = mkvars("ins", IN)
    ask_first = tk.BooleanVar(value=bool(state.get("ask_first", True)))
    remembered["ask_first"] = ask_first
    test_paper = tk.BooleanVar(value=bool(state.get("test_paper", True)))
    remembered["test_paper"] = test_paper

    def follow_series(prefix, v):
        """
        The series name follows the input folder.

        It is only a name for the output, and the folder already carries the
        right one. A value inherited from an older settings file is dropped
        outright: that is exactly how "A Pervert's Daily Life" ended up on a
        Black Clover run, and a name that silently outlives the folder it came
        from is worse than no name.
        """
        if "%s.series" % prefix in migrated:
            v["series"].set("")
        auto = {"last": os.path.basename((v["in"].get() or "").rstrip("/\\"))}
        if v["series"].get().strip() in ("", auto["last"]):
            v["series"].set(auto["last"])

        def on_in(*_a):
            new_name = os.path.basename((v["in"].get() or "").rstrip("/\\"))
            if v["series"].get().strip() in ("", auto["last"]):
                v["series"].set(new_name)
            auto["last"] = new_name

        v["in"].trace_add("write", on_in)

    follow_series("cv", cv)

    # ---- what the Convert tab is pointed at --------------------------------

    detected = {"kind": None, "note": ""}

    def cv_device():
        """
        (kind, w, h). There is one device now.

        This tool is for the Sticky, so the panel is not a question the tab
        asks any more — 480x800 .tbk, decided here rather than in twenty
        places. The engine still writes .cbz, .pdf and images for the CLI;
        the GUI just no longer offers a reader that would want them.
        """
        return "sticky", TBK_W, TBK_H

    def detect_source(path):
        """
        What kind of thing is in this folder, decided by looking.

        Epubs are unambiguous by extension. Otherwise the pages are measured:
        webtoon slices sit near 0.35 wide-over-tall, page scans near 0.67 —
        the same measurement that used to power the wrong-tab warning, doing
        the choosing instead of the warning.
        """
        path = (path or "").strip()
        if not path or not os.path.isdir(path):
            return None, ""
        try:
            if [b for b in find_books(path) if b.lower().endswith(EPUB_EXTS)]:
                return "epub", "epub books"
        except Exception:
            pass
        try:
            looks, med = guess_source_mode(path, cv["group"].get())
        except Exception:
            looks, med = None, None
        if looks == "strip":
            return "strip", "webtoon slices (median aspect %.2f)" % med
        if looks == "page":
            return "page", "page scans (median aspect %.2f)" % med
        return None, "could not tell — pick the source yourself"

    def cv_source():
        """The pipeline the Convert tab will run: strip | page | epub."""
        label = cv["src"].get()
        value = choice_value(SRC_CHOICES, label, "auto")
        if value != "auto":
            return value
        if detected["kind"] is None:
            k, note = detect_source(cv["in"].get())
            detected["kind"], detected["note"] = k, note
        return detected["kind"] or "page"

    edits = {
        "map": dict(state.get("adjust_map") or {}),
        "adj": clean_adjust(state.get("adjust") or {}) if state.get("adjust") else {},
        "cover": {},
    }
    if is_plain(edits["adj"]):
        edits["adj"] = {}
    # one cover adjustment per conversion tab, since their covers differ
    cover_adj = {"wt": clean_adjust(state.get("wt.cover_adjust") or {}),
                 "mg": clean_adjust(state.get("mg.cover_adjust") or {})}
    for k in cover_adj:
        if is_plain(cover_adj[k]):
            cover_adj[k] = {}

    # ---- hover hints -------------------------------------------------------
    tips = {"win": None, "after": None}

    def tip(widget, text):
        def enter(_e=None):
            cancel()
            tips["after"] = root.after(450, lambda: show(widget, text))

        def show(w, t):
            try:
                x = w.winfo_rootx() + 18
                y = w.winfo_rooty() + w.winfo_height() + 6
            except Exception:
                return
            win = tk.Toplevel(root)
            win.wm_overrideredirect(True)
            win.wm_geometry("+%d+%d" % (x, y))
            ttk.Label(win, text=t, justify="left", padding=8,
                      background="#ffffe0", relief="solid", borderwidth=1,
                      font=("", 9), wraplength=430).pack()
            tips["win"] = win

        def cancel(_e=None):
            if tips["after"] is not None:
                try:
                    root.after_cancel(tips["after"])
                except Exception:
                    pass
                tips["after"] = None
            if tips["win"] is not None:
                try:
                    tips["win"].destroy()
                except Exception:
                    pass
                tips["win"] = None

        widget.bind("<Enter>", enter)
        widget.bind("<Leave>", cancel)
        widget.bind("<ButtonPress>", cancel)
        return widget

    def start_dir(var, *fallbacks):
        for cand in [var.get().strip()] + [f for f in fallbacks if f]:
            cand = cand.strip()
            if not cand or is_url(cand):
                continue
            if os.path.isdir(cand):
                return cand
            parent = os.path.dirname(cand.rstrip("/\\"))
            if os.path.isdir(parent):
                return parent
        return ""

    def show_scan(path, mode, group="auto", title="What is in there"):
        """Read the folder and show it before anything is converted."""
        try:
            lines, warns = scan_source(path, group=group, mode=mode)
        except Exception as e:
            lines, warns = [("Problem", str(e))], []
        win = tk.Toplevel(root)
        win.title("%s — %s" % (APP_NAME, title))
        win.transient(root)
        body = ttk.Frame(win, padding=(14, 12, 14, 4))
        body.pack(fill="both", expand=True)
        for i, (k, v) in enumerate(lines):
            ttk.Label(body, text=k, foreground="#666", font=("", 9)
                      ).grid(row=i, column=0, sticky="nw", padx=(0, 12), pady=1)
            ttk.Label(body, text=str(v), font=("", 9), wraplength=460,
                      justify="left").grid(row=i, column=1, sticky="w", pady=1)
        if warns:
            wf = ttk.Frame(win, padding=(14, 6, 14, 0))
            wf.pack(fill="x")
            for w in warns:
                ttk.Label(wf, text="!  " + w, foreground="#a33", font=("", 9),
                          wraplength=470, justify="left").pack(anchor="w")
        bar3 = ttk.Frame(win, padding=(14, 10, 14, 12))
        bar3.pack(fill="x")
        ttk.Button(bar3, text="OK", width=10, command=win.destroy).pack(side="right")
        try:
            win.grab_set()
            root.wait_window(win)
        except Exception:
            pass

    def show_test(kind, src, opts, seed=None):
        """
        A few random pages, rendered as they would be written.

        Two views. "On the glass" is the default and simulates the panel —
        true physical size, paper tones, capsule bleed — because a monitor at
        1:1 is systematically CRUELLER than the device and a preview should
        not mislead in that direction. "Exact pixels" shows the written
        bitmap, for inspecting the dither pattern itself.
        """
        try:
            from PIL import ImageTk
        except Exception:
            messagebox.showerror(APP_NAME,
                                 "The test view needs Pillow's ImageTk, which "
                                 "is not installed.\n\npy -m pip install pillow")
            return
        import random
        state = {"seed": random.randrange(1 << 30) if seed is None else seed,
                 "pages": None, "note": ""}
        win = tk.Toplevel(root)
        win.title("%s — test pages" % APP_NAME)
        win.transient(root)
        head = ttk.Label(win, font=("", 9), foreground="#444", wraplength=980,
                         justify="left")
        head.pack(anchor="w", padx=12, pady=(10, 2))
        grid = ttk.Frame(win, padding=(8, 4))
        grid.pack(fill="both", expand=True)
        keep = {"photos": [], "cells": []}

        def screen_dpi():
            """The monitor's real pixel density, so true size is TRUE size."""
            try:
                d = float(root.winfo_fpixels("1i"))
                if 50 <= d <= 400:
                    return d
            except Exception:
                pass
            return 96.0

        def draw(resample=True):
            for child in keep["cells"]:
                try:
                    child.destroy()
                except Exception:
                    pass
            keep["cells"] = []
            head.config(text="rendering…")
            try:
                root.update_idletasks()
            except Exception:
                pass
            if resample or state["pages"] is None:
                state["pages"], state["note"] = sample_pages(
                    kind, src, opts, count=6, seed=state["seed"], log=gui_log)
            pages, note = state["pages"], state["note"]
            keep["photos"] = []
            if not pages:
                head.config(text=note)
                return
            paper = test_paper.get()
            dpi = screen_dpi()
            if paper:
                # On the glass: true physical size (the panel is 235 dpi and
                # this monitor is not), an AVERAGED shrink, paper tones, a
                # touch of capsule bleed. Magnified 2x when true size fits,
                # because tones survive magnification and eyes vary.
                zoom = 2.0 if (800 * dpi / PANEL_DPI) * 2 + 200 <= \
                    _screen_h() else 1.0
                what = ("on the glass — true size" if zoom == 1.0
                        else "on the glass — 2× size, true tones")
            else:
                # Exact pixels: for inspecting the dither pattern itself.
                # Halving, when needed, AVERAGES (the spec forbids sampling a
                # dither); the pattern is only truly the pattern at 1:1.
                zoom = 1.0 if pages[0][1].height * 2 + 200 <= _screen_h() \
                    else 0.5
                what = ("exact pixels, 1:1 — over twice the physical size, "
                        "so the dither reads harsher than the glass"
                        if zoom == 1.0 else
                        "exact pixels at half size, averaged — open on a "
                        "taller screen for the true pattern")
            for i, (label, im) in enumerate(pages):
                cell = ttk.Frame(grid)
                cell.grid(row=i // 3, column=i % 3, padx=6, pady=(4, 0),
                          sticky="n")
                keep["cells"].append(cell)
                ttk.Label(cell, text=label[:34], font=("", 8),
                          foreground="#666").pack(anchor="w")
                if paper:
                    show = paper_view(im, screen_dpi=dpi, zoom=zoom)
                elif zoom == 1.0:
                    show = im
                else:
                    show = im.resize((im.width // 2, im.height // 2),
                                     Image.BOX)
                photo = ImageTk.PhotoImage(show)
                keep["photos"].append(photo)
                ttk.Label(cell, image=photo, borderwidth=1,
                          relief="solid").pack()
            head.config(text="%s   ·   %s" % (note, what))

        def _screen_h():
            try:
                return root.winfo_screenheight() - 60
            except Exception:
                return 860

        bar4 = ttk.Frame(win, padding=(12, 8, 12, 12))
        bar4.pack(fill="x")

        def again():
            state["seed"] = random.randrange(1 << 30)
            draw(resample=True)

        rb_paper = ttk.Radiobutton(bar4, text="On the glass", value=True,
                                   variable=test_paper,
                                   command=lambda: draw(resample=False))
        rb_paper.pack(side="left")
        rb_exact = ttk.Radiobutton(bar4, text="Exact pixels", value=False,
                                   variable=test_paper,
                                   command=lambda: draw(resample=False))
        rb_exact.pack(side="left", padx=(10, 0))
        tip(rb_paper, "The page as the DEVICE will show it: true physical "
            "size (computed from this monitor's real dpi), an averaged "
            "shrink, ink-on-paper tones (~15:1, not a monitor's 1000:1), and "
            "a touch of capsule bleed.\n\nA monitor at 1:1 shows the page "
            "over twice its real size at many times the contrast — the glass "
            "will look BETTER than that.")
        tip(rb_exact, "Every pixel as written, for inspecting the dither "
            "pattern itself. Harsher than the device will ever look — that "
            "is the point of the other view.")
        ttk.Button(bar4, text="Close", width=10,
                   command=win.destroy).pack(side="right")
        ttk.Button(bar4, text="Different pages", width=16,
                   command=again).pack(side="right", padx=6)
        draw()
        try:
            win.grab_set()
            root.wait_window(win)
        except Exception:
            pass

    def start_test():
        """Test, on whichever tab is in front."""
        if running["on"]:
            messagebox.showinfo(APP_NAME, "Wait for the current run to finish.")
            return
        kind = tab_kind()
        v = tab_vars()
        src = (v["in"].get().strip() if v.get("in") is not None else "")
        if kind == "wallpaper" and wp["url"].get().strip():
            src = wp["url"].get().strip()
        if not src:
            messagebox.showerror(APP_NAME,
                                 "Pick an input folder on this tab first.")
            return
        # sample_pages speaks pipelines, not tabs
        show_test(kind_mode(kind), src, opts_for(kind))

    def folder_row(parent, var, label, title, other=None, on_pick=None):
        """The input or output box, on the tab that uses it."""
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(0, 2))
        ttk.Label(row, text=label, width=13).pack(side="left")
        ent = ttk.Entry(row, textvariable=var)
        ent.pack(side="left", fill="x", expand=True, padx=6)

        def pick():
            d = filedialog.askdirectory(title=title,
                                        initialdir=start_dir(var, other and other.get()))
            if d:
                var.set(d)
                if on_pick:
                    on_pick(d)

        ttk.Button(row, text="Browse…", width=10, command=pick).pack(side="left")
        return ent

    def volumes_block(parent, v):
        """Volume grouping, on the tab that will use it."""
        f = ttk.LabelFrame(parent, text=" Volumes ", padding=6)
        f.pack(fill="x", pady=(6, 0))
        r1 = ttk.Frame(f)
        r1.pack(fill="x")
        ttk.Checkbutton(r1, variable=v["vol_on"],
                        text="Group chapters into volumes").pack(side="left")
        ttk.Radiobutton(r1, text="every", value="count",
                        variable=v["vol_mode"]).pack(side="left", padx=(12, 2))
        sp = ttk.Spinbox(r1, from_=1, to=200, textvariable=v["per_vol"], width=5)
        sp.pack(side="left")
        ttk.Label(r1, text="chapters").pack(side="left", padx=(4, 0))
        r2 = ttk.Frame(f)
        r2.pack(fill="x", pady=(3, 0))
        ttk.Radiobutton(r2, text="or ranges", value="ranges",
                        variable=v["vol_mode"]).pack(side="left")
        ttk.Entry(r2, textvariable=v["ranges"], width=22).pack(side="left", padx=6)
        if "series" in v:
            ttk.Label(r2, text="series").pack(side="left", padx=(8, 0))
            ttk.Entry(r2, textvariable=v["series"]).pack(side="left", fill="x",
                                                        expand=True, padx=6)
        return f

    # ---- the two pipeline blocks -------------------------------------------
    #
    # Built by a function rather than typed twice: the Convert tab shows one
    # or the other depending on what the scan found, and the pair used to be
    # copied across a Webtoon tab and a Manga tab that drifted apart.

    def cut_block(parent, v):
        """Long-strip cutting: the Webtoon pipeline's own settings."""
        cut = ttk.LabelFrame(parent, text=" Cutting ", padding=6)
        cut.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(cut, variable=v["smart"],
                        text="Smart cut — snap to blank gutters so pages never slice through art"
                        ).pack(anchor="w")
        trow = ttk.Frame(cut)
        trow.pack(fill="x", pady=(3, 0))
        ttk.Label(trow, text="Search window ±", width=16).pack(side="left")
        sc_tol = ttk.Scale(trow, from_=5, to=60, orient="horizontal", length=190,
                           command=lambda x: v["tol"].set(int(float(x))))
        sc_tol.set(v["tol"].get())
        sc_tol.pack(side="left", padx=6)
        ttk.Label(trow, textvariable=v["tol"], width=3).pack(side="left")
        ttk.Label(trow, text="%").pack(side="left")

        hrow = ttk.Frame(cut)
        hrow.pack(fill="x", pady=(3, 0))
        ttk.Label(hrow, text="Page height", width=16).pack(side="left")
        for text, val in (("Natural", "none"), ("Pad to exact", "pad"),
                          ("Stretch", "fixed")):
            ttk.Radiobutton(hrow, text=text, value=val,
                            variable=v["fit"]).pack(side="left", padx=(0, 8))

        grow = ttk.Frame(cut)
        grow.pack(fill="x", pady=(3, 0))
        ttk.Label(grow, text="Chapters", width=16).pack(side="left")
        cb_group = ttk.Combobox(grow, textvariable=v["group"], state="readonly",
                                width=18,
                                values=["auto", "archives", "chapters", "folder", "each"])
        cb_group.pack(side="left")
        ttk.Checkbutton(grow, variable=v["upscale"],
                        text="Upscale narrow slices").pack(side="left", padx=(12, 0))
        tip(cb_group, "How chapters are found.\n\nauto: .cbz files if there "
            "are any, else subfolders of images, else the folder itself.")

        brow = ttk.Frame(cut)
        brow.pack(fill="x", pady=(3, 0))
        ttk.Checkbutton(brow, variable=v["trim"],
                        text="Trim blank gaps to").pack(side="left")
        sp_blank = ttk.Spinbox(brow, from_=10, to=400, textvariable=v["blank"],
                               width=5)
        sp_blank.pack(side="left", padx=6)
        ttk.Label(brow, text="px").pack(side="left")

        cb_side = ttk.Checkbutton(cut, variable=v["side_trim"],
                                  text="Trim the bars down the sides")
        cb_side.pack(anchor="w", pady=(3, 0))
        cb_fill = ttk.Checkbutton(cut, variable=v["tbk_fill"],
                                  text="Fill the panel — cut at full height, "
                                       "search backwards for the gutter")
        cb_fill.pack(anchor="w")
        cb_flat = ttk.Checkbutton(cut, variable=v["flat_pad"],
                                  text="Flat bands instead of a smeared edge row")
        cb_flat.pack(anchor="w")
        tip(cb_side, "Some webtoons ship with flat bars baked down both "
            "sides.\n\nMeasured once for the whole chapter and cropped "
            "before anything is scaled, so the art keeps one scale from page "
            "to page. On a source whose art is 63% of the width, this is "
            "1.6x more detail.")
        tip(cb_fill, "Aim the cut at the full page height instead of 75% of "
            "it.\n\nMEASURED, and honestly: this helps less than it sounds. "
            "The cut still has to land on a gutter, and if the nearest one is "
            "at 577px that is where the page ends whatever you aim for. On "
            "the sample chapters it moved the median page from 553 to 577 "
            "rows -- about 4%.")
        tip(cb_flat, "THIS is the fix for a page that looks smeared.\n\n"
            "A short page is padded to full height, and the padding used to "
            "repeat the last row of art -- so a row crossing a tree line or "
            "a crowd was dragged down the page as unbroken vertical stripes. "
            "Measured: infinite vertical runs become 1.3px. The band keeps "
            "the same tone, so a black page still gets a black band.")

        tip(sc_tol, "How far from the ideal page height the cutter may look for a "
            "blank gutter.\n\nAt 800px, 35% searches 280px either way.\n"
            "Measured on Episode 001: 18% cut through the knight's legs, 60% found "
            "a clean gutter. 35% is the tuned default.")
        tip(sp_blank, "The tallest blank gap to keep, in pixels.\n\n"
            "60 recovers 18-31% of the page count on real chapters. Art and caption "
            "text are never touched.")
        tip(cb_group, "How chapters are found.\n\nauto: .cbz files if there are any, "
            "else subfolders of images, else the folder itself.")
        return cut

    def page_block(parent, v):
        """Page scans: margins, spreads, reading direction."""
        pg = ttk.LabelFrame(parent, text=" Pages ", padding=6)
        pg.pack(fill="x", pady=(6, 0))
        mrow = ttk.Frame(pg)
        mrow.pack(fill="x")
        ttk.Label(mrow, text="Trim margins", width=14).pack(side="left")
        cb_mtrim = ttk.Combobox(mrow, textvariable=v["mtrim"], state="readonly",
                                width=36, values=[t for t, _v in TRIM_CHOICES])
        cb_mtrim.pack(side="left", padx=6)

        srow = ttk.Frame(pg)
        srow.pack(fill="x", pady=(3, 0))
        ttk.Label(srow, text="Spreads", width=14).pack(side="left")
        cb_spread = ttk.Combobox(srow, textvariable=v["spread"], state="readonly",
                                 width=36, values=[t for t, _v in SPREAD_CHOICES])
        cb_spread.pack(side="left", padx=6)

        orow = ttk.Frame(pg)
        orow.pack(fill="x", pady=(3, 0))
        ttk.Label(orow, text="Halves overlap", width=14).pack(side="left")
        sp_over = ttk.Spinbox(orow, from_=0, to=20, textvariable=v["sp_over"],
                              width=5)
        sp_over.pack(side="left", padx=6)
        ttk.Label(orow, text="%").pack(side="left")
        cb_turn = ttk.Checkbutton(orow, variable=v["sp_turn"],
                                  text="whole-spread page sideways")
        cb_turn.pack(side="left", padx=(12, 0))

        srow = ttk.Frame(pg)
        srow.pack(fill="x", pady=(3, 0))
        ttk.Label(srow, text="Split page", width=14).pack(side="left")
        cb_psplit = ttk.Combobox(srow, textvariable=v["page_split"],
                                 state="readonly", width=24,
                                 values=[t for t, _x in PAGE_SPLIT_CHOICES])
        cb_psplit.pack(side="left", padx=6)
        tip(cb_psplit, "Show an ordinary page WHOLE, then again in parts.\n\n"
            "A whole B5 scan on a 480x800 panel puts the lettering below "
            "what most people can read. Split, each part fills the glass.\n\n"
            "The whole page comes first, so you always see what the next "
            "pages are zooming into: two parts means three pictures, three "
            "means four, quarters means five.\n\n"
            "Parts overlap by the Spreads overlap above, so a bubble sitting "
            "on the cut survives whole in one of them. Quarters follow the "
            "Right-to-left tick. Detected spreads are left to the Spreads "
            "setting -- nothing is cut twice.")

        rrow = ttk.Frame(pg)
        rrow.pack(fill="x", pady=(3, 0))
        ttk.Label(rrow, text="Chapters", width=14).pack(side="left")
        cb_group2 = ttk.Combobox(rrow, textvariable=v["group"], state="readonly",
                                 width=18,
                                 values=["auto", "archives", "chapters", "folder", "each"])
        cb_group2.pack(side="left", padx=6)
        tip(cb_group2, "How chapters are found.\n\nauto: .cbz files if there "
            "are any, else subfolders of images, else the folder itself.")
        cb_rtl = ttk.Checkbutton(rrow, variable=v["rtl"],
                                 text="Right-to-left reading")
        cb_rtl.pack(side="left", padx=(12, 0))

        tip(cb_mtrim, "Scanner borders.\n\nuniform crops every page the same, so the "
            "scale stays steady. Per page wins ~12% more resolution but swings "
            "page-to-page scale by 17%, measured on a real chapter.")
        tip(cb_spread, "Double-page spreads.\n\n\"whole spread, then each half\" gives "
            "THREE pages: the full picture, then each half in reading order.")
        tip(sp_over, "How far each half reaches past the centre of a spread.\n\n"
            "A spread cut exactly down the middle cuts whatever stands on the gutter "
            "in half on BOTH pages. Measured on a 2133px spread: at 0% a 48px band "
            "across the gutter matches nothing in either half; at 6% the right half "
            "contains it exactly.")
        tip(cb_turn, "The whole-spread page, rotated for a sideways read.\n\n"
            "Upright, a 2133x1600 spread letterboxes to 480x360 — 45% of the panel. "
            "Turned it is 480x640: 1.78x the area. Rotated anticlockwise, so it comes "
            "upright when you turn the device clockwise.")
        tip(cb_group2, "How chapters are found.\n\nauto: .cbz files if there are any, "
            "else subfolders of images, else the folder itself.")
        tip(cb_rtl, "Right-to-left reading.\n\nSets the .tbk flag where the format "
            "has one, and puts the right half of a split spread first. Getting it "
            "backwards silently reverses every spread in the volume.")
        return pg

    # ---- the output block, one per conversion tab --------------------------

    def output_block(parent, v, key_fn):
        """Format, depth, dither, cover. `key_fn` names the cover-edit slot
        ("wt" for a webtoon run, "mg" for manga) at the moment the editor
        opens, because on one Convert tab that answer changes with the
        detected source."""
        f = ttk.LabelFrame(parent, text=" Output ", padding=6)
        f.pack(fill="x", pady=(6, 0))

        # No format row: this build writes .tbk. The engine still has the
        # .cbz/.pdf/images sinks and the CLI still reaches them; putting a
        # picker here would only offer a file the Sticky cannot open.
        r2 = ttk.Frame(f)
        r2.pack(fill="x", pady=(3, 0))
        ttk.Label(r2, text="Grey", width=9).pack(side="left")
        cb_bpp = ttk.Combobox(r2, textvariable=v["bpp"], state="readonly",
                              width=16,
                              values=["2-bit (4 levels)", "1-bit (black/white)"])
        cb_bpp.pack(side="left")
        cb_dit = ttk.Combobox(r2, textvariable=v["dither"], state="readonly",
                              width=24,
                              values=[t for t, _v in DITHER_CHOICES])
        cb_dit.pack(side="left", padx=(6, 0))

        r3 = ttk.Frame(f)
        r3.pack(fill="x", pady=(3, 0))
        ttk.Label(r3, text="Cover", width=9).pack(side="left")
        en_cov = ttk.Entry(r3, textvariable=v["cover"])
        en_cov.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Label(r3, text="page").pack(side="left")
        sp_cp = ttk.Spinbox(r3, from_=1, to=999, textvariable=v["cover_page"],
                            width=4)
        sp_cp.pack(side="left", padx=(4, 6))

        def pick_cover():
            fn = filedialog.askopenfilename(
                title="Cover image, or a .cbz to take one from",
                initialdir=start_dir(v["cover"], v["in"].get()),
                filetypes=[("Covers", "*.cbz *.zip *.jpg *.jpeg *.png *.webp *.bmp"),
                           ("All files", "*.*")])
            if fn:
                v["cover"].set(fn)

        def edit_cover():
            path = v["cover"].get().strip()
            if not path:
                messagebox.showerror(APP_NAME,
                                     "Pick a cover image first.\n\nWith the box "
                                     "empty the cover is page 1 of the book — "
                                     "already a rendered page, so there is "
                                     "nothing here to correct.")
                return

            def load():
                im = load_cover(path, int_or(v["w"].get(), TBK_W),
                                int_or(v["h"].get(), TBK_H),
                                page_no=v["cover_page"].get(), log=gui_log)
                if im is None:
                    raise ValueError("could not read that cover")
                return im

            key = key_fn()
            box = {"cover": cover_adj[key]} if not is_plain(cover_adj[key]) else {}
            open_image_editor(root, [(os.path.basename(path.rstrip("/\\")) or path,
                                      "cover", load)],
                              adj_store=box, global_store=None, fixed_fit=True,
                              fixed_dither="fs", allow_scope=False,
                              title="book cover",
                              on_done=lambda: (cover_adj.__setitem__(key, box.get("cover") or {}),
                                               schedule_save()),
                              log=gui_log)

        btn_cov = ttk.Button(r3, text="Browse…", width=10, command=pick_cover)
        btn_cov.pack(side="left")
        btn_ced = ttk.Button(r3, text="Edit…", width=7, command=edit_cover)
        btn_ced.pack(side="left", padx=(4, 0))
        btn_ccl = ttk.Button(r3, text="Clear", width=7,
                             command=lambda: v["cover"].set(""))
        btn_ccl.pack(side="left", padx=(4, 0))

        # How many covers a run makes, which is not a preference so much as
        # what the two kinds of book are. A webtoon is one continuous story
        # cut into parts, so the parts share one cover; a manga volume is a
        # book in its own right and its first page IS its cover.
        # Both variants are built; the tab shows the one the detected source
        # calls for (f.wt_note for a webtoon, f.mg_row+f.mg_note for manga).
        extra = []
        f.wt_note = ttk.Label(f, foreground="#555",
                              text="One cover for the whole series — the box "
                                   "above takes a file or a link (https://…); "
                                   "leave it empty and part 1's first page is "
                                   "used for every part.")
        f.wt_note.pack(anchor="w", pady=(3, 0))
        if True:
            r4 = ttk.Frame(f)
            r4.pack(fill="x", pady=(3, 0))
            f.mg_row = r4
            ttk.Label(r4, text="Covers", width=9).pack(side="left")
            en_cd = ttk.Entry(r4, textvariable=v["cover_dir"])
            en_cd.pack(side="left", fill="x", expand=True, padx=(0, 6))

            def pick_cover_dir():
                d = filedialog.askdirectory(
                    title="Folder of volume covers, named by number",
                    initialdir=start_dir(v["cover_dir"], v["in"].get()))
                if d:
                    v["cover_dir"].set(d)

            btn_cd = ttk.Button(r4, text="Browse…", width=10,
                                command=pick_cover_dir)
            btn_cd.pack(side="left")
            btn_cdc = ttk.Button(r4, text="Clear", width=7,
                                 command=lambda: v["cover_dir"].set(""))
            btn_cdc.pack(side="left", padx=(4, 0))
            f.mg_note = ttk.Label(
                f, foreground="#555",
                text="One cover per volume. Empty: each volume's own "
                     "first page. A folder here is matched by number — "
                     "1.jpg, vol.02.png — and falls back to page 1.")
            f.mg_note.pack(anchor="w", pady=(2, 0))
            extra = [en_cd, btn_cd, btn_cdc]
            tip(en_cd, "A folder of cover pictures, one per volume.\n\n"
                "The number in each filename picks the volume: \"1.jpg\", "
                "\"03.png\", \"Volume 2.webp\" all work. A volume with no "
                "picture here keeps its own first page.")

        # Two settings measured on real pages, both off by default: each one
        # changes every page it touches, and the existing output is what all
        # the tuning was done against.
        rl = ttk.Frame(f)
        rl.pack(fill="x", pady=(3, 0))
        ttk.Label(rl, text="Lines", width=9).pack(side="left")
        cb_shrp = ttk.Checkbutton(rl, variable=v["sharp_lines"],
                                  text="Sharpen before dithering")
        cb_shrp.pack(side="left")
        cb_ink = ttk.Checkbutton(rl, variable=v["ink_keep"],
                                 text="Keep solid ink solid")
        cb_ink.pack(side="left", padx=(12, 0))

        cb_side = ttk.Checkbutton(f, variable=v["sidecar"],
                                  text="Also write a .cover.tbi beside each book")
        cb_side.pack(anchor="w", pady=(3, 0))

        def sync(*_a):
            # Everything in this block belongs to the .tbk route, which is
            # the only route now. The function stays because a control that
            # can never be disabled is one refactor away from being one that
            # can, and the engine still has the other sinks for the CLI.
            tbk = v["fmt"].get() == "tbk"
            for w in (cb_bpp, cb_dit):
                w.config(state="readonly" if tbk else "disabled")
            for w in [en_cov, btn_cov, btn_ced, btn_ccl, sp_cp, cb_side,
                      cb_shrp, cb_ink] + extra:
                w.config(state="normal" if tbk else "disabled")

        v["fmt"].trace_add("write", sync)
        sync()
        tip(cb_side, "Also write <book>.cover.tbi next to each .tbk.\n\n"
            "The sidecar WINS over the cover inside the book and is re-read "
            "when it changes, so a cover can be replaced without rebuilding a "
            "10 MB volume. Same 48,008 bytes as a wallpaper.")
        tip(btn_ced, "Crop, straighten and correct the cover you picked.\n\n"
            "Useful on a dark or low-contrast scan: it is fitted whole on white "
            "and dithered to 1 bit, and a muddy source stays muddy.")
        tip(cb_dit, "How grey becomes the levels the panel has.\n\n"
            "Floyd-Steinberg is the default and reproduces tone best. "
            "SERPENTINE is the same kernel with the scan direction reversed "
            "every other row: measured on four real pages, identical tone "
            "error (5.5 vs 5.4) and 29x less directional bias, which is the "
            "faint banding FS leaves in flat greys. It costs 130ms a page "
            "against 2ms, so it is a choice, not the default.\n\n"
            "Atkinson passes on 6/8 of the error: crisper lettering, flatter "
            "gradients. None is a hard threshold — for text plates only.")
        tip(cb_shrp, "Unsharp after the resize, before the dither.\n\n"
            "At 1 bit a line is either there or it is not, and resampling a "
            "1067px scan to 480 softens strokes just enough for the dither to "
            "break them. Measured on four real pages: line survival 86% -> "
            "90%, for about three points of tone error.")
        tip(cb_ink, "After dithering, force the pixels that were solid ink "
            "back to black and solid paper back to white.\n\n"
            "Error diffusion spends black on reproducing grey and takes it "
            "from the edges of a line. This gives it back: line survival 86% "
            "-> 97%, the crispest measured — at roughly double the tone error. "
            "Best on 1-bit manga, where lines matter more than tone.")
        tip(en_cov, "The cover picture: a file, a .cbz to take a page from, a "
            "folder, or a link starting http:// or https://.\n\n"
            "A link is downloaded when the run starts, so a webtoon's cover "
            "can come straight from its series page without saving it first.")
        tip(sp_cp, "Which page to take when the cover above is a .cbz or a folder.\n\n"
            "Example: 3 takes the third image — useful when page 1 is a "
            "credits or scanlation-group page.")
        return f

    def int_or(text, fallback):
        try:
            return int(str(text).strip())
        except (TypeError, ValueError):
            return fallback

    # ---- tabs --------------------------------------------------------------
    #
    # Two, named for the two jobs: CONVERT (books to device pages) and
    # WALLPAPER (pictures to the panel). This app converts .cbz and .epub for
    # the Sticky and does nothing else -- the Library tab, which regrouped
    # files without rendering anything, was removed for being filing rather
    # than converting. The scan measures which pipeline a folder wants, so
    # the machine asks only what it cannot know.

    frm = ttk.Frame(root)
    frm.pack(fill="both", expand=True)
    book = ttk.Notebook(frm)
    book.pack(fill="both", expand=True, padx=8, pady=(8, 0))

    tab_conv = ttk.Frame(book, padding=8)
    tab_wall = ttk.Frame(book, padding=8)
    book.add(tab_conv, text="  Convert  ")
    book.add(tab_wall, text="  Wallpaper  ")

    # ---- convert -----------------------------------------------------------

    def convert_picked(d):
        """A folder was chosen: look at it, say what it is, then show the scan."""
        detected["kind"], detected["note"] = detect_source(d)
        sync_convert()
        show_scan(d, kind_mode("convert"), cv["group"].get())

    folder_row(tab_conv, cv["in"], "Input folder",
               "Chapters (.cbz or images), or a folder of .epub files",
               cv["out"], on_pick=convert_picked)
    folder_row(tab_conv, cv["out"], "Output folder",
               "Where the converted copy goes", cv["in"])

    srow = ttk.Frame(tab_conv)
    srow.pack(fill="x", pady=(6, 0))
    ttk.Label(srow, text="Source", width=13).pack(side="left")
    for text, _val in SRC_CHOICES:
        ttk.Radiobutton(srow, text=text.split(" — ")[0].split(" (")[0],
                        value=text, variable=cv["src"]
                        ).pack(side="left", padx=(0, 10))
    lbl_detect = ttk.Label(tab_conv, foreground="#666", font=("", 8), text="")
    lbl_detect.pack(anchor="w", padx=(98, 0))

    ttk.Label(tab_conv, foreground="#666", font=("", 8),
              text="Everything here is made for the Sticky: 480×800 .tbk, "
                   "with the cover and sidecar machinery."
              ).pack(anchor="w", pady=(6, 0))

    # Everything tuned lives here, out of the way. The defaults were all
    # measured on real chapters; a typical run never needs to open this.
    adv_state = tk.BooleanVar(value=bool(state.get("adv_open", False)))
    remembered["adv_open"] = adv_state
    btn_adv = ttk.Button(tab_conv, text="Advanced settings  ▸")
    btn_adv.pack(anchor="w", pady=(8, 0))
    adv = ttk.Frame(tab_conv)

    def sync_adv(*_a):
        if adv_state.get():
            adv.pack(fill="both", expand=True, pady=(4, 0))
            btn_adv.config(text="Advanced settings  ▾")
        else:
            adv.pack_forget()
            btn_adv.config(text="Advanced settings  ▸")

    btn_adv.config(command=lambda: adv_state.set(not adv_state.get()))
    adv_state.trace_add("write", sync_adv)

    adv_cut = cut_block(adv, cv)
    adv_pages = page_block(adv, cv)

    # epub artwork — shown only when the source is epub books
    adv_art = ttk.LabelFrame(adv, text=" Epub artwork ", padding=6)
    adv_art.pack(fill="x", pady=(6, 0))
    arow = ttk.Frame(adv_art)
    arow.pack(fill="x")
    ttk.Label(arow, text="Dithering", width=10).pack(side="left")
    cb_adit = ttk.Combobox(arow, textvariable=cv["art_dither"], state="readonly",
                           width=34,
                           values=[t for t, _v in ART_DITHER_CHOICES])
    cb_adit.pack(side="left", padx=6)
    cb_astr = ttk.Checkbutton(adv_art, variable=cv["art_stretch"],
                              text="Stretch contrast (line art and flat character art)")
    cb_astr.pack(anchor="w", pady=(4, 0))
    cb_atrim = ttk.Checkbutton(adv_art, variable=cv["art_trim"],
                               text="Trim the blank border before fitting")
    cb_atrim.pack(anchor="w")
    cb_aturn = ttk.Checkbutton(adv_art, variable=cv["art_turn"],
                               text="Turn a wide picture sideways to fill the panel")
    cb_aturn.pack(anchor="w")
    ttk.Label(adv_art, foreground="#666", font=("", 8),
              text="Nothing inside the text is edited, so the book still opens "
                   "elsewhere and its bookmarks still hold."
              ).pack(anchor="w", pady=(4, 0))

    adv_out = output_block(
        adv, cv,
        key_fn=lambda: "wt" if cv_source() == "strip" else "mg")
    adv_vol = volumes_block(adv, cv)

    def sync_convert(*_a):
        """One tab, showing only what the chosen source and device use."""
        src = None
        label = cv["src"].get()
        value = choice_value(SRC_CHOICES, label, "auto")
        src = detected["kind"] if value == "auto" else value
        # detection label
        if value != "auto":
            lbl_detect.config(text="")
        elif detected["kind"] is None:
            lbl_detect.config(text=detected["note"]
                              or "pick a folder and the scan decides")
        else:
            lbl_detect.config(text="detected: " + detected["note"])
        # The panel fixes the format and the size; nothing on screen can
        # move them, so keep them pinned even against an old settings file.
        if cv["fmt"].get() != "tbk":
            cv["fmt"].set("tbk")
        cv["w"].set(str(TBK_W))
        cv["h"].set(str(TBK_H))
        # the source picks its pipeline block
        for w in (adv_cut, adv_pages, adv_art, adv_out, adv_vol):
            try:
                w.pack_forget()
            except Exception:
                pass
        try:
            if src == "epub":
                adv_art.pack(fill="x", pady=(6, 0))
            else:
                (adv_cut if src == "strip" else adv_pages).pack(
                    fill="x", pady=(6, 0))
                adv_out.pack(fill="x", pady=(6, 0))
                adv_vol.pack(fill="x", pady=(6, 0))
                # cover scope wording follows the source
                if src == "strip":
                    adv_out.mg_row.pack_forget()
                    adv_out.mg_note.pack_forget()
                    adv_out.wt_note.pack(anchor="w", pady=(3, 0))
                else:
                    adv_out.wt_note.pack_forget()
                    adv_out.mg_row.pack(fill="x", pady=(3, 0))
                    adv_out.mg_note.pack(anchor="w", pady=(2, 0))
        except Exception:
            pass

    def on_cv_in(*_a):
        detected["kind"], detected["note"] = None, ""
        sync_convert()

    cv["in"].trace_add("write", on_cv_in)
    cv["src"].trace_add("write", sync_convert)
    sync_adv()
    sync_convert()

    # ---- wallpaper ---------------------------------------------------------
    #
    # One picture at a time, by request. A wallpaper is one picture and one
    # crop; a folder was the wrong unit — you never crop a folder. The picker
    # asks for a picture, opens the editor at once, and Done writes the file.
    # (A folder path left in an old settings file still converts; the tab
    # just no longer offers picking one.)

    def pick_picture():
        f = filedialog.askopenfilename(
            title="A picture to make a wallpaper from",
            initialdir=start_dir(wp["in"], wp["out"].get()),
            filetypes=[("Pictures", "*.jpg *.jpeg *.png *.webp *.bmp *.gif *.tif *.tiff"),
                       ("All files", "*.*")])
        if f:
            wp["url"].set("")
            wp["in"].set(f)
            wallpaper_picked(f)

    prow = ttk.Frame(tab_wall)
    prow.pack(fill="x", pady=(0, 2))
    ttk.Label(prow, text="Picture", width=13).pack(side="left")
    en_wpin = ttk.Entry(prow, textvariable=wp["in"])
    en_wpin.pack(side="left", fill="x", expand=True, padx=6)
    btn_pick1 = ttk.Button(prow, text="Open a picture…", width=16,
                           command=pick_picture)
    btn_pick1.pack(side="left")
    ttk.Label(tab_wall, foreground="#666", font=("", 8),
              text="Opens the editor at once — crop, straighten, correct — and Done writes the file."
              ).pack(anchor="w", padx=(98, 0))

    urow = ttk.Frame(tab_wall)
    urow.pack(fill="x", pady=(4, 2))
    ttk.Label(urow, text="or a link", width=13).pack(side="left")
    ttk.Entry(urow, textvariable=wp["url"]).pack(side="left", fill="x",
                                                 expand=True, padx=6)

    def open_link():
        links = [u for u in re.split(r"[\s,]+", wp["url"].get().strip()) if u]
        if not links:
            messagebox.showerror(APP_NAME, "Paste an https:// link first.")
            return
        if len(links) > 1:
            gui_log("One picture at a time — taking the first link.")
        wp["url"].set(links[0])
        wp["in"].set("")
        wallpaper_picked()

    ttk.Button(urow, text="Open link", width=10,
               command=open_link).pack(side="left")
    ttk.Button(urow, text="Clear", width=8,
               command=lambda: wp["url"].set("")).pack(side="left", padx=(4, 0))

    folder_row(tab_wall, wp["out"], "Save to",
               "Where the finished wallpaper goes", wp["in"])

    frow = ttk.Frame(tab_wall)
    frow.pack(fill="x", pady=(6, 0))
    ttk.Label(frow, text="Make", width=13).pack(side="left")
    cb_wfmt = ttk.Combobox(frow, textvariable=wp["wfmt"], state="readonly",
                           width=44,
                           values=[t for t, _v in WALL_FORMAT_CHOICES])
    cb_wfmt.pack(side="left", padx=6)
    lbl_wfmt = ttk.Label(tab_wall, foreground="#666", font=("", 8), text="")
    lbl_wfmt.pack(anchor="w", padx=(85, 0), pady=(2, 0))

    wrow = ttk.Frame(tab_wall)
    wrow.pack(fill="x", pady=(6, 0))
    ttk.Label(wrow, text="Framing", width=13).pack(side="left")
    cb_wfit = ttk.Combobox(wrow, textvariable=wp["wfit"], state="readonly",
                           width=38,
                           values=["fill the panel — crop the overflow",
                                   "fit the whole picture — bars at the edges"])
    cb_wfit.pack(side="left", padx=6)

    drow = ttk.Frame(tab_wall)
    drow.pack(fill="x", pady=(3, 0))
    ttk.Label(drow, text="Dithering", width=13).pack(side="left")
    cb_wdit = ttk.Combobox(drow, textvariable=wp["wdither"], state="readonly",
                           width=38,
                           values=[t for t, _v in WALL_DITHER_CHOICES])
    cb_wdit.pack(side="left", padx=6)

    def picture_loader(path):
        def load():
            if is_url(path):
                return download_image(path, log=gui_log)
            with Image.open(path) as im:
                return im.convert("L").copy()
        return load

    def wall_entries():
        src = wp["url"].get().strip() or wp["in"].get().strip()
        if not src:
            return []
        try:
            return [(stem, adjust_key(p), picture_loader(p))
                    for stem, p in wallpaper_sources(src)]
        except Exception:
            return []

    def write_wallpapers(entries=None):
        """Write the .tbi for the pictures currently in play, right now.

        A wallpaper is one picture and one crop; making that a two-step
        set-then-Convert is a step too many when the crop is the whole job.
        """
        dst = wp["out"].get().strip()
        if not dst:
            messagebox.showerror(APP_NAME,
                                 "Pick an output folder on this tab first.")
            return False
        src = wp["url"].get().strip() or wp["in"].get().strip()
        opts = opts_for("wallpaper")
        opts["redo"] = True          # you just edited it; write it
        try:
            run_wallpapers(src, dst, opts, log=gui_log)
        except Exception as e:
            gui_log("FATAL: %s" % e)
            return False
        return True

    def edit_wallpapers(write_on_done=True):
        ent = wall_entries()
        if not ent:
            messagebox.showerror(APP_NAME,
                                 "Nothing to edit yet.\n\nOpen a picture, or "
                                 "paste a link and press Open link.")
            return

        def done():
            sync_edits()
            schedule_save()
            if write_on_done:
                write_wallpapers()

        open_image_editor(root, ent, index=0, adj_store=edits["map"],
                          global_store=edits, fit_var=wp["wfit"],
                          dither_var=wp["wdither"],
                          grey_fn=lambda: wall_format_value(
                              wp["wfmt"].get()) == "bmp",
                          title="wallpaper", on_done=done, log=gui_log)

    def wallpaper_picked(_d=None):
        """Straight into the editor: the crop is the reason you are here."""
        root.after(80, lambda: edit_wallpapers(write_on_done=True))

    def clear_edits():
        edits["map"].clear()
        edits["adj"] = {}
        sync_edits()
        schedule_save()

    def sync_edits():
        n = len(edits["map"])
        parts = []
        if not is_plain(edits["adj"]):
            parts.append("every picture: %s" % adjust_summary(edits["adj"]))
        if n:
            parts.append("%d picture%s with its own edit" % (n, "" if n == 1 else "s"))
        lbl_edit.config(text="   ".join(parts) if parts else
                        "No adjustments — pictures convert exactly as they are.")

    erow = ttk.Frame(tab_wall)
    erow.pack(fill="x", pady=(6, 0))
    ttk.Label(erow, text="Adjust", width=13).pack(side="left")
    btn_edit = ttk.Button(erow, text="Edit this picture again…", width=22,
                          command=edit_wallpapers)
    btn_edit.pack(side="left", padx=6)
    btn_eclr = ttk.Button(erow, text="Clear all edits", width=15,
                          command=clear_edits)
    btn_eclr.pack(side="left")
    lbl_edit = ttk.Label(tab_wall, foreground="#666", font=("", 8), text="")
    lbl_edit.pack(anchor="w", padx=(85, 0), pady=(2, 0))
    def sync_wall_format(*_a):
        """Grey art is not dithered here, so the dither control does not apply
        to it — say so rather than leaving a live-looking box that does
        nothing."""
        grey = wall_format_value(wp["wfmt"].get()) == "bmp"
        try:
            cb_wdit.config(state="disabled" if grey else "readonly")
        except Exception:
            pass
        lbl_wfmt.config(
            text=("Greyscale 480x800 BMP. The DEVICE dithers it to four-level "
                  "grey — " + SLEEP_ART_NOTE.split(" — ")[0] + ".")
            if grey else
            "A 48,008-byte .tbi. Copy the results to the card's root or /wallpapers.")

    wp["wfmt"].trace_add("write", sync_wall_format)

    # ---- inspect, as a dialog ----------------------------------------------
    #
    # Reading a file back is a tool, not a workflow — it does not deserve a
    # tab next to the three jobs. The Inspect button on the run strip opens
    # this window; everything in it is the old tab, re-homed.

    def open_inspect():
        _iw = tk.Toplevel(root)
        _iw.title("%s — inspect a file" % APP_NAME)
        _iw.transient(root)
        tab_look = ttk.Frame(_iw, padding=10)
        tab_look.pack(fill="both", expand=True)
        irow = ttk.Frame(tab_look)
        irow.pack(fill="x")
        ttk.Label(irow, text="File", width=13).pack(side="left")
        en_insp = ttk.Entry(irow, textvariable=ins["file"])
        en_insp.pack(side="left", fill="x", expand=True, padx=6)

        def pick_inspect():
            f = filedialog.askopenfilename(
                title="A .tbk book or .tbi wallpaper",
                initialdir=start_dir(ins["file"], cv["out"].get()),
                filetypes=[("Sticky files", "*.tbk *.tbi"), ("All files", "*.*")])
            if f:
                ins["file"].set(f)
                do_inspect()

        ttk.Button(irow, text="Browse…", width=10, command=pick_inspect).pack(side="left")

        info = tk.Text(tab_look, height=10, wrap="word", font=("Consolas", 9))
        info.pack(fill="both", expand=True, pady=(8, 6))

        brow2 = ttk.Frame(tab_look)
        brow2.pack(fill="x")
        btn_view = ttk.Button(brow2, text="View pages…", width=14)
        btn_view.pack(side="left")
        ttk.Button(brow2, text="Re-check", width=10,
                   command=lambda: do_inspect()).pack(side="left", padx=6)

        opened = {"file": None}

        def do_inspect():
            path = ins["file"].get().strip()
            info.delete("1.0", "end")
            if opened["file"]:
                opened["file"].close()
                opened["file"] = None
            if not path or not os.path.isfile(path):
                info.insert("end", "Pick a .tbk or .tbi file.")
                return
            try:
                tf = TbkFile(path)
            except Exception as e:
                info.insert("end", "Cannot read this file:\n  %s\n" % e)
                return
            opened["file"] = tf
            for line in tf.summary():
                info.insert("end", line + "\n")
            info.insert("end", "\n")
            bad = 0
            for label, ok in tf.checks():
                info.insert("end", "  %s  %s\n" % ("PASS" if ok else "FAIL", label))
                bad += 0 if ok else 1
            info.insert("end", "\n")
            info.insert("end", "The device will take this file.\n" if not bad else
                        "%d check(s) failed — the device would refuse or hide it.\n" % bad)

        def open_viewer():
            tf = opened["file"]
            if tf is None:
                do_inspect()
                tf = opened["file"]
            if tf is None:
                return
            try:
                from PIL import ImageTk
            except Exception:
                messagebox.showerror(APP_NAME,
                                     "Page viewing needs Pillow's ImageTk, which is "
                                     "not installed.\n\nThe checks above still work.")
                return
            win = tk.Toplevel(root)
            win.title("%s — %s" % (APP_NAME, os.path.basename(tf.path)))
            st = {"n": 0, "cover": False, "img": None}
            canvas = ttk.Label(win)
            canvas.pack(padx=10, pady=10)
            bar = ttk.Frame(win)
            bar.pack(fill="x", padx=10, pady=(0, 10))
            lbl = ttk.Label(bar, text="")
            lbl.pack(side="left")

            def show():
                try:
                    im = tf.cover() if st["cover"] else tf.page(st["n"])
                except Exception as e:
                    lbl.config(text=str(e))
                    return
                im = im.resize((tf.width // 2, tf.height // 2), Image.LANCZOS)
                st["img"] = ImageTk.PhotoImage(im)
                canvas.config(image=st["img"])
                lbl.config(text="cover" if st["cover"] else
                           "page %d of %d" % (st["n"] + 1, tf.count))

            def step(d):
                st["cover"] = False
                st["n"] = max(0, min(tf.count - 1, st["n"] + d))
                show()

            ttk.Button(bar, text="◀", width=4, command=lambda: step(-1)
                       ).pack(side="left", padx=(12, 2))
            ttk.Button(bar, text="▶", width=4, command=lambda: step(1)
                       ).pack(side="left", padx=2)
            if tf.has_cover:
                ttk.Button(bar, text="Cover", width=8,
                           command=lambda: (st.update(cover=True), show())
                           ).pack(side="left", padx=8)
            show()

        btn_view.config(command=open_viewer)

        ttk.Separator(tab_look, orient="horizontal").pack(fill="x", pady=(8, 6))
        ttk.Label(tab_look, foreground="#444",
                  text="Covers for books already on the card — reads them, rewrites nothing."
                  ).pack(anchor="w")
        rcrow = ttk.Frame(tab_look)
        rcrow.pack(fill="x", pady=(4, 0))
        ttk.Label(rcrow, text="Books folder", width=13).pack(side="left")
        en_rc = ttk.Entry(rcrow, textvariable=ins["recover_dir"])
        en_rc.pack(side="left", fill="x", expand=True, padx=6)

        def pick_recover():
            d = filedialog.askdirectory(title="The card's /books folder",
                                        initialdir=start_dir(ins["recover_dir"],
                                                             cv["out"].get()))
            if d:
                ins["recover_dir"].set(d)

        ttk.Button(rcrow, text="Browse…", width=10, command=pick_recover).pack(side="left")
        btn_recover = ttk.Button(rcrow, text="Write sidecars", width=15,
                                 command=lambda: start_recover())
        btn_recover.pack(side="left", padx=(4, 0))
        ttk.Label(tab_look, foreground="#666", font=("", 8),
                  text="Walks series subfolders. .tbk uses its embedded cover or page 1; .epub uses its own."
                  ).pack(anchor="w", padx=(85, 0), pady=(2, 0))
        tip(en_rc, "A folder of books you already made — the card's /books, "
            "say.\n\nNothing is rewritten: each book is read and a "
            "48,008-byte .cover.tbi appears beside it.")
        tip(btn_recover, "Writes the sidecars.\n\nA .tbk gives up its embedded "
            "cover, or page 1 if it has none. An .epub gives up its own cover "
            "image.")
        tip(en_insp, "Open a finished .tbk or .tbi and check it the way the "
            "device would — every rule the firmware enforces, including the "
            "127-byte card path.")


    # ---- the run strip, shared by every tab --------------------------------

    lbl_sum = ttk.Label(frm, foreground="#444", font=("", 9))
    lbl_sum.pack(anchor="w", padx=12, pady=(6, 0))
    lbl_run = ttk.Label(frm, foreground="#444", font=("", 9))
    lbl_run.pack(anchor="w", padx=12)

    runrow = ttk.Frame(frm)
    runrow.pack(fill="x", padx=8, pady=(4, 0))
    bar = ttk.Progressbar(runrow, mode="determinate")
    bar.pack(side="left", fill="x", expand=True)
    btn_scan = ttk.Button(runrow, text="Scan", width=8,
                          command=lambda: show_scan(
                              (tab_vars().get("in").get()
                               if tab_vars().get("in") is not None else ""),
                              scan_mode(), scan_group()))
    btn_scan.pack(side="left", padx=(8, 0))
    btn_insp = ttk.Button(runrow, text="Inspect…", width=9,
                          command=lambda: open_inspect())
    btn_insp.pack(side="left", padx=(6, 0))
    btn_test = ttk.Button(runrow, text="Test", width=8,
                          command=lambda: start_test())
    btn_test.pack(side="left", padx=(6, 0))
    btn = ttk.Button(runrow, text="Convert", width=12)
    btn.pack(side="left", padx=(6, 0))

    redo_row = ttk.Frame(frm)
    redo_row.pack(fill="x", padx=12)
    v_redo_shown = {"var": cv["redo"]}
    cb_redo = ttk.Checkbutton(
        redo_row, variable=cv["redo"],
        text="Redo everything (otherwise work already done is skipped)")
    cb_redo.pack(anchor="w")

    log_box = tk.Text(frm, height=7, wrap="none", font=("Consolas", 9))
    log_box.pack(fill="both", expand=False, padx=8, pady=(4, 8))

    msgs = queue.Queue()
    running = {"on": False}
    stop_flag = {"stop": False}

    def gui_log(msg):
        msgs.put(str(msg))

    beat = {"phase": "", "done": 0, "total": 0, "chapter": "",
            "t0": 0.0, "last": 0.0, "step": 0, "steps": 0, "pct": 0.0}

    def gui_tick(phase, done=0, total=0, chapter=None):
        beat["phase"] = phase
        beat["done"], beat["total"] = done, total
        if chapter is not None:
            beat["chapter"] = chapter
        beat["last"] = time.time()

    def gui_progress(i, n):
        beat["step"], beat["steps"] = i, n
        beat["pct"] = i * 100.0 / max(1, n)
        beat["last"] = time.time()

    SPIN = "|/-\\"

    def clock(t):
        t = int(t)
        return ("%d:%02d" % (t // 60, t % 60) if t < 3600 else
                "%d:%02d:%02d" % (t // 3600, (t % 3600) // 60, t % 60))

    def heartbeat():
        if running["on"]:
            now = time.time()
            el = now - beat["t0"]
            bits = ["%s  %s" % (SPIN[int(el * 3) % 4], clock(el))]
            if beat["steps"]:
                bits.append("%d of %d" % (min(beat["step"] + 1, beat["steps"]),
                                          beat["steps"]))
            if beat["chapter"]:
                bits.append(str(beat["chapter"]))
            if beat["phase"]:
                p = beat["phase"]
                if beat["total"]:
                    p += " %d/%d" % (beat["done"], beat["total"])
                bits.append(p)
            quiet = now - beat["last"]
            if quiet > 20:
                bits.append("this step has taken %s so far — still going"
                            % clock(quiet))
            lbl_run.config(text="   ·   ".join(bits))
            try:
                bar.config(value=beat["pct"])
                root.title("%s — %d%%" % (APP_NAME, beat["pct"]))
            except Exception:
                pass
        root.after(300, heartbeat)

    heartbeat()

    def pump():
        while True:
            try:
                m = msgs.get_nowait()
            except queue.Empty:
                break
            log_box.insert("end", m + "\n")
            log_box.see("end")
        root.after(120, pump)

    pump()

    # ---- what the current tab is, and what it will do -----------------------

    TABS = ("convert", "wallpaper")

    def tab_index():
        try:
            return book.index(book.select())
        except Exception:
            return 0

    def tab_kind():
        i = tab_index()
        return TABS[i] if 0 <= i < len(TABS) else "convert"

    def tab_vars():
        return {"convert": cv, "wallpaper": wp}[TABS[tab_index()]]

    def kind_mode(kind):
        """Which pipeline a tab runs. Convert resolves to strip/page/epub."""
        return cv_source() if kind == "convert" else kind

    def sync_summary(*_a):
        kind = tab_kind()
        if kind == "wallpaper":
            bits = ["Sleep art" if wall_format_value(wp["wfmt"].get()) == "bmp"
                    else "Wallpaper",
                    "grey .bmp 480x800"
                    if wall_format_value(wp["wfmt"].get()) == "bmp"
                    else ".tbi 480x800",
                    "fit whole" if wp["wfit"].get().startswith("fit") else "fill panel"]
        else:
            src = cv_source() if cv["in"].get().strip() else None
            bits = [{"strip": "Webtoon", "page": "Manga", "epub": "Epub",
                     None: "Convert"}.get(src, "Convert"), "→ Sticky"]
            if src == "epub":
                bits.append("covers + artwork prepared")
            elif src:
                bits.append("%s %sx%s" % (cv["fmt"].get().upper(),
                                          cv["w"].get(), cv["h"].get()))
                if cv["fmt"].get() == "tbk":
                    bits.append(cv["bpp"].get().split(" ")[0])
                    if dither_value(cv["dither"].get()) == "serpentine":
                        bits.append("serpentine")
                    if cv["sharp_lines"].get():
                        bits.append("sharp lines")
                    if cv["ink_keep"].get():
                        bits.append("ink kept")
                    if src == "page" and cv["rtl"].get():
                        bits.append("right-to-left")
                if cv["vol_on"].get():
                    bits.append(("volumes of %s" % cv["per_vol"].get())
                                if cv["vol_mode"].get() == "count"
                                else "volume ranges")
        lbl_sum.config(text="  ·  ".join(bits))

    def sync_redo(*_a):
        """The Redo box belongs to whichever tab is in front — each tab has its
        own, so a redo left on for one job cannot surprise another."""
        v = tab_vars()
        var = v.get("redo")
        if var is None or var is v_redo_shown["var"]:
            if var is None:
                cb_redo.config(state="disabled")
            return
        v_redo_shown["var"] = var
        cb_redo.config(variable=var, state="normal")

    # ---- settings ----------------------------------------------------------

    warned = {"done": False}
    EDIT_MAX = 400
    pending = {"id": None}

    def prune_edits():
        gone = [k for k in edits["map"]
                if not is_url(k) and not os.path.exists(k)]
        for k in gone:
            edits["map"].pop(k, None)
        over = len(edits["map"]) - EDIT_MAX
        if over > 0:
            for k in list(edits["map"])[:over]:
                edits["map"].pop(k, None)

    def remember():
        pending["id"] = None
        snap = {}
        for key, var in remembered.items():
            try:
                snap[key] = var.get()
            except Exception:
                pass
        prune_edits()
        snap["adjust"] = edits["adj"]
        snap["adjust_map"] = edits["map"]
        snap["wt.cover_adjust"] = cover_adj["wt"]
        snap["mg.cover_adjust"] = cover_adj["mg"]
        try:
            snap["tab"] = tab_index()
            snap["geometry"] = root.geometry()
        except Exception:
            pass
        err = save_settings(snap, log=None if warned["done"] else gui_log)
        if err:
            warned["done"] = True

    def schedule_save(*_a):
        if pending["id"] is not None:
            try:
                root.after_cancel(pending["id"])
            except Exception:
                pass
        pending["id"] = root.after(600, remember)

    for _v in remembered.values():
        _v.trace_add("write", schedule_save)
    for _v in (cv["in"], cv["src"], cv["fmt"], cv["w"], cv["h"],
               cv["bpp"], cv["dither"], cv["sharp_lines"], cv["ink_keep"],
               cv["rtl"], cv["vol_on"], cv["vol_mode"], cv["per_vol"],
               cv["cover"], cv["art_stretch"], cv["art_trim"], cv["art_turn"],
               wp["wfit"], wp["wfmt"]):
        _v.trace_add("write", sync_summary)

    def scan_mode():
        return kind_mode(tab_kind())

    def scan_group():
        return cv["group"].get() if tab_kind() == "convert" else "auto"

    asked = set()

    def tab_changed(_e=None):
        schedule_save()
        sync_summary()
        sync_redo()
        # A tab with no folder yet opens the picker for you; one that already
        # has a folder stays quiet, so switching tabs to check a setting does
        # not put a dialog in your face.
        kind = tab_kind()
        if kind in asked:
            return
        v = tab_vars()
        if kind == "wallpaper":
            return          # a picture is not a folder; use "Open a picture…"
        if v.get("in") is not None and not v["in"].get().strip():
            asked.add(kind)
            root.after(120, lambda: pick_into(v, kind))

    def pick_into(v, kind):
        d = filedialog.askdirectory(title="Input folder for this tab")
        if not d:
            return
        v["in"].set(d)
        if v.get("out") is not None and not v["out"].get().strip():
            v["out"].set(os.path.join(
                os.path.dirname(d.rstrip("/\\")),
                "converted" if kind == "convert" else "wallpapers"))
        if kind == "convert":
            convert_picked(d)
        else:
            show_scan(d, kind_mode(kind), scan_group())

    book.bind("<<NotebookTabChanged>>", tab_changed)

    if isinstance(state.get("tab"), int):
        try:
            book.select(max(0, min(len(TABS) - 1, state["tab"])))
        except Exception:
            pass

    def restore_geometry(g):
        """Put the window back where it was, but never off the screen. A saved
        size outlives the layout that produced it."""
        m = re.match(r"^(\d+)x(\d+)(?:([+-]\d+)([+-]\d+))?$", str(g).strip())
        if not m:
            return
        w, h = int(m.group(1)), int(m.group(2))
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        w = max(720, min(w, sw - 40))
        h = max(560, min(h, sh - 80))
        if m.group(3) is None:
            root.geometry("%dx%d" % (w, h))
            return
        x, y = int(m.group(3)), int(m.group(4))
        x = max(0, min(x, sw - 200))
        y = max(0, min(y, sh - 120))
        root.geometry("%dx%d+%d+%d" % (w, h, x, y))

    if state.get("geometry"):
        try:
            restore_geometry(state["geometry"])
        except Exception:
            pass

    # ---- running -----------------------------------------------------------

    def opts_for(kind):
        """Everything a run needs, taken from the tab that will run it."""
        opts = dict(DEFAULTS)
        if kind == "convert":
            mode = cv_source()
            if mode == "epub":
                opts.update(
                    mode="epub", redo=cv["redo"].get(), series="",
                    art_stretch=cv["art_stretch"].get(),
                    art_trim=cv["art_trim"].get(),
                    art_turn=cv["art_turn"].get(),
                    art_dither=art_dither_value(cv["art_dither"].get()))
                return opts
            _dkind, w, h = cv_device()
            fmt = "tbk"
            opts.update(
                mode=mode, width=w, height=h, format=fmt,
                img_ext=cv["ext"].get(), quality=cv["q"].get(),
                group=cv["group"].get(), redo=cv["redo"].get(),
                grey=False,
                volumes=(cv["vol_mode"].get() if cv["vol_on"].get() else "off"),
                per_volume=cv["per_vol"].get(),
                volume_ranges=cv["ranges"].get(),
                series=cv["series"].get().strip())
            if fmt == "tbk":
                opts.update(
                    bpp=1 if cv["bpp"].get().startswith("1") else 2,
                    dither=dither_value(cv["dither"].get()),
                    page_sharpen=1.0 if cv["sharp_lines"].get() else 0.0,
                    ink_protect=cv["ink_keep"].get(),
                    cover=cv["cover"].get().strip(),
                    cover_page=cv["cover_page"].get(),
                    cover_sidecar=cv["sidecar"].get(),
                    cover_adjust=cover_adj["wt" if mode == "strip" else "mg"],
                    cover_scope="series" if mode == "strip" else "volume",
                    cover_dir=("" if mode == "strip"
                               else cv["cover_dir"].get().strip()))
            if mode == "strip":
                opts.update(smart=cv["smart"].get(),
                            tolerance=cv["tol"].get() / 100.0,
                            fit=cv["fit"].get(), upscale=cv["upscale"].get(),
                            trim=cv["trim"].get(), max_blank=cv["blank"].get(),
                            side_trim=cv["side_trim"].get(),
                            tbk_fill=cv["tbk_fill"].get(),
                            rtl=False)
            else:
                opts.update(
                    trim_margins=choice_value(TRIM_CHOICES, cv["mtrim"].get(),
                                              "uniform"),
                    spreads=choice_value(SPREAD_CHOICES, cv["spread"].get(),
                                         "split"),
                    spread_overlap=max(0, min(20, cv["sp_over"].get())) / 100.0,
                    spread_rotate=cv["sp_turn"].get(), rtl=cv["rtl"].get(),
                    page_split=page_split_value(cv["page_split"].get()))
            # A smeared band can happen on any short page, strip or scan.
            opts.update(flat_pad=cv["flat_pad"].get())
        elif kind == "wallpaper":
            opts.update(mode="wallpaper", redo=wp["redo"].get(),
                        wall_format=wall_format_value(wp["wfmt"].get()),
                        wall_fit=wp["wfit"].get().startswith("fit"),
                        wall_dither=wall_dither_value(wp["wdither"].get()),
                        adjust=edits["adj"], adjust_map=dict(edits["map"]))
        return opts

    def run_preview(kind, src, dst, opts):
        """
        What this run is about to do, in the words that matter.

        Deliberately shows DERIVED values — the series name it worked out, the
        first filename it will write — not just the boxes you can already see.
        A stale series name is invisible in the form and obvious here.
        """
        L = []
        L.append(("From", src))
        L.append(("To", dst))
        if kind == "convert" and opts["mode"] in ("strip", "page"):
            series = opts["series"]
            ext = {"images": "", "cbz": ".cbz", "pdf": ".pdf", "tbk": ".tbk"}[opts["format"]]
            if opts["volumes"] in ("count", "ranges"):
                first = "Volume 1" + ext
                grouped = ("every %d chapters" % opts["per_volume"]
                           if opts["volumes"] == "count"
                           else "ranges %s" % opts["volume_ranges"])
            else:
                first = "<each chapter>" + ext
                grouped = "one file per chapter"
            name = device_book_name(first, series) if opts["format"] == "tbk" else first
            L.append(("Series", series or "(the input folder's name)"))
            L.append(("Writes", "%s/%s" % (safe_name(series), name)))
            L.append(("Volumes", grouped))
            L.append(("Pages", "%d x %d, %s" % (opts["width"], opts["height"],
                                                opts["format"].upper())))
            if opts["format"] == "tbk":
                if opts.get("page_sharpen") or opts.get("ink_protect"):
                    L.append(("Lines", ", ".join([x for x in (
                        "sharpened before dithering" if opts.get("page_sharpen")
                        else "",
                        "solid ink kept solid" if opts.get("ink_protect")
                        else "") if x])))
                L.append(("Grey", "%d-bit, %s dither%s"
                          % (opts["bpp"], opts["dither"],
                             ", right-to-left" if opts.get("rtl") else "")))
                if opts["cover"]:
                    what = (opts["cover"] if is_url(opts["cover"])
                            else os.path.basename(opts["cover"]) + "  page %d"
                            % opts["cover_page"])
                elif opts.get("cover_dir"):
                    what = ("%s, matched by volume number"
                            % os.path.basename(opts["cover_dir"].rstrip("/\\")))
                else:
                    what = ("the first part's first page"
                            if opts.get("cover_scope") == "series"
                            else "each volume's first page")
                L.append(("Cover", "%s  (%s)"
                          % (what, "one for the whole series"
                             if opts.get("cover_scope") == "series"
                             else "one per volume")))
                L.append(("Sidecar", "yes, <book>.cover.tbi"
                          if opts.get("cover_sidecar") else "no"))
            if opts["mode"] == "page":
                L.append(("Spreads", "%s, halves overlap %d%%%s"
                          % (opts["spreads"], round(opts["spread_overlap"] * 100),
                             ", whole page sideways" if opts.get("spread_rotate") else "")))
                L.append(("Margins", opts["trim_margins"]))
            else:
                L.append(("Cutting", "search window %d%%, %s"
                          % (round(opts["tolerance"] * 100),
                             "trim blank gaps to %dpx" % opts["max_blank"]
                             if opts["trim"] else "no gap trimming")))
        elif kind == "wallpaper":
            n = len(wallpaper_sources(src)) if not is_url(src) or True else 0
            L.append(("Pictures", "%d" % n))
            L.append(("Framing", "fit whole" if opts["wall_fit"] else "fill the panel"))
            if opts.get("wall_format") == "bmp":
                L.append(("Writes", "greyscale .bmp, 480x800 — the DEVICE "
                                    "dithers it to four-level grey"))
                L.append(("Goes to", "/sleep on the card, or /sleep.bmp"))
            else:
                L.append(("Writes", "48,008-byte .tbi"))
                L.append(("Dither", opts["wall_dither"]))
            L.append(("Edits", adjust_summary(opts.get("adjust"))
                      + ("   plus %d picture(s) edited individually"
                         % len(opts.get("adjust_map") or {})
                         if opts.get("adjust_map") else "")))
        else:
            books = [b for b in find_books(src) if b.lower().endswith(EPUB_EXTS)]
            L.append(("Books", "%d .epub" % len(books)))
            L.append(("Artwork", "%s dither%s"
                      % (opts["art_dither"],
                         ", contrast stretched" if opts["art_stretch"] else "")))
            L.append(("Wide art", ", ".join(
                [x for x in ("border trimmed" if opts.get("art_trim") else "",
                             "turned sideways" if opts.get("art_turn") else "")
                 if x]) or "fitted whole, as it comes"))
            L.append(("Also", "a .cover.tbi beside each book"))
        L.append(("Already done", "rebuilt" if opts.get("redo") else "skipped"))
        return L

    def confirm_run(kind, src, dst, opts):
        """Show it, then ask. Returns True to go ahead."""
        if not ask_first.get():
            return True
        win = tk.Toplevel(root)
        win.title("%s — about to run" % APP_NAME)
        win.transient(root)
        if kind == "convert":
            title = {"strip": "Webtoon — long strip",
                     "page": "Manga — page scans",
                     "epub": "Epub — prepare for the device"}.get(
                         opts.get("mode"), "Convert")
            title += "  →  Sticky"
        else:
            title = "Wallpaper"
        ttk.Label(win, text=title,
                  font=("", 11, "bold"), padding=(14, 12, 14, 6)).pack(anchor="w")
        body = ttk.Frame(win, padding=(14, 0, 14, 6))
        body.pack(fill="both", expand=True)
        for i, (k, v) in enumerate(run_preview(kind, src, dst, opts)):
            ttk.Label(body, text=k, foreground="#666", font=("", 9)
                      ).grid(row=i, column=0, sticky="nw", padx=(0, 12), pady=1)
            ttk.Label(body, text=str(v), font=("", 9), wraplength=430,
                      justify="left").grid(row=i, column=1, sticky="w", pady=1)
        ttk.Checkbutton(win, variable=ask_first, padding=(14, 4),
                        text="Show this before every run").pack(anchor="w")
        out = {"go": False}
        bar2 = ttk.Frame(win, padding=(14, 6, 14, 12))
        bar2.pack(fill="x")

        def go():
            out["go"] = True
            win.destroy()

        ttk.Button(bar2, text="Convert", width=12, command=go).pack(side="right")
        ttk.Button(bar2, text="Cancel", width=10,
                   command=win.destroy).pack(side="right", padx=6)
        try:
            win.grab_set()
            root.wait_window(win)
        except Exception:
            pass
        return out["go"]

    def start():
        if running["on"]:
            stop_flag["stop"] = True
            gui_log("Stopping after the current page…")
            return
        kind = tab_kind()
        v = tab_vars()
        src, dst = v["in"].get().strip(), v["out"].get().strip()
        if kind == "wallpaper" and wp["url"].get().strip():
            src = wp["url"].get().strip()
        elif kind == "wallpaper":
            if not src or not os.path.exists(src):
                messagebox.showerror(APP_NAME,
                                     "Open a picture on this tab first, or "
                                     "paste a link.")
                return
        elif not src or not os.path.isdir(src):
            messagebox.showerror(APP_NAME,
                                 "Pick a valid input folder on this tab.")
            return
        if not dst:
            messagebox.showerror(APP_NAME, "Pick an output folder on this tab.")
            return
        if kind == "convert" and cv_source() != "epub":
            mode = kind_mode(kind)
            w, h = int_or(v["w"].get(), 0), int_or(v["h"].get(), 0)
            if w <= 0 or h <= 0:
                messagebox.showerror(APP_NAME,
                                     "Width and height must be positive whole numbers.")
                return
            if v["fmt"].get() == "tbk" and (w, h) != (TBK_W, TBK_H):
                if not messagebox.askyesno(
                        APP_NAME,
                        "TBK pages must be exactly %d x %d.\n\nThe device refuses "
                        "any other size outright, so a %d x %d file would list "
                        "and then fail to open.\n\nSet the size to %d x %d and "
                        "carry on?" % (TBK_W, TBK_H, w, h, TBK_W, TBK_H)):
                    return
                v["w"].set(str(TBK_W))
                v["h"].set(str(TBK_H))
            if v["vol_on"].get() and v["vol_mode"].get() == "ranges":
                try:
                    parse_ranges(v["ranges"].get())
                except ValueError as e:
                    messagebox.showerror(APP_NAME,
                                         "%s\n\nExample:  1-12, 13-25, 26-\nor just the first chapter of each volume:  1, 13, 26" % e)
                    return
                # Ranges are read against chapter numbers. If the names cannot
                # give them, say so here rather than converting everything into
                # one leftover volume and letting it look like it worked.
                try:
                    chapters = [c for c, _s in find_jobs(src, v["group"].get())]
                except Exception:
                    chapters = []
                if chapters:
                    ok, why, bad = ranges_can_apply(chapters)
                    if not ok:
                        messagebox.showerror(
                            APP_NAME,
                            "Volume ranges need chapter numbers, and these "
                            "chapter names cannot give them — %s:\n\n%s\n\n"
                            "Use \"every N chapters\" instead, or rename the "
                            "chapters so their numbers read in order."
                            % (why, "\n".join("    " + b for b in bad)))
                        return
            # With Source on auto the measurement IS the choice, so there is
            # nothing to warn about. A warning only makes sense when the
            # override disagrees with what the pages measure as.
            if choice_value(SRC_CHOICES, cv["src"].get(), "auto") != "auto":
                looks, med = guess_source_mode(src, cv["group"].get())
                if looks and looks != mode:
                    which = ("webtoon slices" if looks == "strip"
                             else "page scans")
                    running_now = "webtoon" if mode == "strip" else "manga"
                    if not messagebox.askyesno(
                            APP_NAME,
                            "These look like %s (median aspect %.2f), but the "
                            "Source is set to %s.\n\nPage scans run through "
                            "the webtoon pipeline get cut in half; webtoon "
                            "strips run through the manga pipeline get "
                            "squashed to fit one page.\n\nSetting Source back "
                            "to auto would use what the pages measure as."
                            "\n\nConvert anyway?" % (which, med, running_now)):
                        return
        if (not is_url(src)
                and os.path.abspath(dst).startswith(os.path.abspath(src) + os.sep)):
            if not messagebox.askyesno(
                    APP_NAME, "Output is inside the input folder. Continue?"):
                return

        remember()
        opts = opts_for(kind)
        if kind == "convert" and opts.get("mode") in ("strip", "page") \
                and not opts["series"]:
            opts["series"] = os.path.basename(src.rstrip("/\\"))
        try:
            if not confirm_run(kind, src, dst, opts):
                return
        except Exception as e:
            gui_log("(could not show the confirmation: %s)" % e)

        log_box.delete("1.0", "end")
        stop_flag["stop"] = False
        beat.update(phase="starting", done=0, total=0, chapter="", step=0,
                    steps=0, pct=0.0, t0=time.time(), last=time.time())
        running["on"] = True
        btn.config(text="Stop")
        bar.config(value=0, maximum=100)

        def worker():
            try:
                runner = {"wallpaper": run_wallpapers,
                          "epub": run_epubs}.get(opts.get("mode"), run_batch)
                runner(src, dst, opts, log=gui_log, progress=gui_progress,
                       should_stop=lambda: stop_flag["stop"], tick=gui_tick)
            except Exception as e:
                gui_log("FATAL: %s" % e)
                gui_log(traceback.format_exc())
            finally:
                running["on"] = False
                root.after(0, finished)

        threading.Thread(target=worker, daemon=True).start()

    def finished():
        btn.config(text="Convert")
        root.title(APP_NAME)
        took = time.time() - beat["t0"]
        lbl_run.config(text="Finished in %s%s"
                       % (clock(took), "  (stopped early)" if stop_flag["stop"] else ""))

    def start_recover():
        if running["on"]:
            messagebox.showinfo(APP_NAME, "Wait for the current run to finish.")
            return
        folder = ins["recover_dir"].get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showerror(APP_NAME,
                                 "Pick the folder your books are in — the card's "
                                 "/books, or wherever you keep them.")
            return
        remember()
        opts = dict(DEFAULTS)
        opts.update(redo=True, cover_adjust={})
        log_box.delete("1.0", "end")
        stop_flag["stop"] = False
        beat.update(phase="starting", done=0, total=0, chapter="", step=0,
                    steps=0, pct=0.0, t0=time.time(), last=time.time())
        running["on"] = True
        btn.config(text="Stop")
        bar.config(value=0, maximum=100)

        def worker():
            try:
                run_cover_sidecars(folder, opts, log=gui_log,
                                   progress=gui_progress, tick=gui_tick,
                                   should_stop=lambda: stop_flag["stop"])
            except Exception as e:
                gui_log("FATAL: %s" % e)
                gui_log(traceback.format_exc())
            finally:
                running["on"] = False
                root.after(0, finished)

        threading.Thread(target=worker, daemon=True).start()

    btn.config(command=start)

    def on_close():
        remember()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)

    # ---- worked examples, on hover -----------------------------------------
    tip(btn_test, "Six random pages from this tab's folder, rendered exactly "
        "as a run would write them — dither, depth, spreads, trims and all.\n\n"
        "Random on purpose: page 1 of chapter 1 is the page every setting was "
        "already tuned against, and the least likely to surprise you. A page "
        "test reads a few images; a webtoon test stitches three slices, so the "
        "cuts are real. Under two seconds either way, against minutes to hours "
        "for the run you are deciding about.")
    tip(cb_wfit,"Framing a wallpaper.\n\nFill crops the overflow and suits "
        "photos; fit keeps the whole picture, for posters and line art.")
    tip(cb_wdit, "A wallpaper is 1-bit whatever the source was — the .tbi "
        "format has no depth field and the device takes only 48,008-byte "
        "files.\n\nPhotos need the dither; flat line art is cleaner without. "
        "SERPENTINE is the same Floyd-Steinberg with the scan direction "
        "reversed each row: measured 29x less directional banding at identical "
        "tone, which shows most in exactly what a wallpaper is made of — big "
        "smooth areas of sky, skin and paper.")
    tip(btn_edit, "Crop, straighten and correct a picture before it becomes a "
        "wallpaper.\n\nThe preview is dithered, because contrast is exactly the "
        "setting you cannot judge until you see where two levels put it.\n"
        "Measured on a dim photo: gamma 1.6 took it from 43% of the panel inked "
        "to 5%. Contrast alone made it worse.")
    tip(btn_eclr, "Forget every adjustment: the per-picture edits and the "
        "every-picture one.")
    tip(cb_adit, "How artwork becomes the one bit the panel has.\n\n"
        "The device refuses a PROGRESSIVE JPEG and falls back to one value per "
        "8x8 block — a 1404x2000 cover reaches the panel from a 175x250 decode, "
        "stretched 2.7x. Most commercial ebook art is progressive, so preparing "
        "it here means the device never decodes anything.\n\n"
        "Hard threshold is for text-heavy plates, where the spec says never to "
        "dither: dithered small text turns to fuzz.")
    tip(cb_atrim, "Crop the flat border a picture ships with, before it is "
        "fitted.\n\nThe scale is then computed from the art instead of the "
        "frame. The border colour is measured, not assumed, so a plate bled to "
        "black is trimmed the same as one on white. A picture that is flat all "
        "through, or one where the crop would leave a sliver, is left alone.")
    tip(cb_aturn, "Turn a picture wider than it is tall a quarter turn.\n\n"
        "Measured on a 2.2:1 plate: upright it covers 27% of the panel, turned "
        "it covers 75% — 2.8x, read by turning the device. This is the only "
        "thing that helps a wide picture inline: the reader draws exactly ONE "
        "prepared image where the tag sits, so there is no second page to put "
        "a half on. Anticlockwise, like the manga spread page, so both come "
        "upright when you turn the device the same way.")
    tip(cb_astr, "Autocontrast at 1%, applied after the picture is scaled.\n\n"
        "Line art, ink and flat character art want the stretch; photographs and "
        "painted covers do not, and a cover must never have it.")

    sync_summary()
    sync_redo()
    sync_edits()
    gui_log("%s ready.\n"
            "CONVERT turns .cbz and .epub into pages for the Sticky — pick a "
            "folder and the scan says what it found.\n"
            "WALLPAPER makes lock and home pictures. Test renders real pages "
            "before a long run; Inspect checks a finished file."
            % APP_NAME)
    root.mainloop()


def main():
    if len(sys.argv) == 1:
        try:
            launch_gui()
        except ImportError:
            print("tkinter is not installed. Run with arguments instead, e.g.:\n"
                  "  python toybox_slicer.py INPUT -o OUTPUT -f tbk")
        return

    ap = argparse.ArgumentParser(
        description="TOYBOX Slicer - comics, manga and ebooks for the Sticky.")
    ap.add_argument("input")
    ap.add_argument("-o", "--output", default="",
                    help="output folder (not needed with --mode covers, which "
                         "writes beside the books it reads)")
    ap.add_argument("-W", "--width", type=int, default=DEFAULTS["width"])
    ap.add_argument("-H", "--height", type=int, default=DEFAULTS["height"])
    ap.add_argument("-f", "--format", choices=["images", "cbz", "pdf", "tbk"],
                    default="images")
    ap.add_argument("-e", "--ext", choices=["jpg", "png", "webp"], default="jpg")
    ap.add_argument("-q", "--quality", type=int, default=90)
    ap.add_argument("-g", "--group",
                    choices=["auto", "archives", "chapters", "folder", "each"], default="auto")
    ap.add_argument("--fit", choices=["none", "pad", "fixed"], default="none")
    ap.add_argument("--tolerance", type=float, default=35.0, help="smart-cut search window, %%")
    ap.add_argument("--dumb", action="store_true", help="disable smart cut")
    ap.add_argument("--upscale", action="store_true")
    ap.add_argument("--trim", action="store_true", help="shorten over-long blank gaps")
    ap.add_argument("--max-blank", type=int, default=60,
                    help="tallest blank gap to keep, px (with --trim)")
    ap.add_argument("--volumes", choices=["off", "count", "ranges"], default="off",
                    help="group chapters into volumes")
    ap.add_argument("--per-volume", type=int, default=10,
                    help="chapters per volume (with --volumes count)")
    ap.add_argument("--volume-ranges", default="",
                    help='chapter ranges "1-12, 13-25, 26-", or just each volume\'s first chapter "1, 13, 26" (with --volumes ranges)')
    ap.add_argument("--series", default="",
                    help="series name for volume filenames (default: input folder name)")
    ap.add_argument("--bpp", type=int, choices=[1, 2], default=2,
                    help="tbk bit depth: 1 = black/white, 2 = 4-level grey")
    ap.add_argument("--dither",
                    choices=["fs", "serpentine", "atkinson", "none"],
                    default="fs",
                    help="tbk dithering. serpentine is Floyd-Steinberg with "
                         "the scan direction reversed each row — same tone, "
                         "29x less directional banding, 130ms a page against "
                         "2ms. atkinson is ~200x slower than fs")
    ap.add_argument("--rtl", action="store_true",
                    help="tbk: mark as right-to-left reading")
    ap.add_argument("--cover", default="",
                    help="tbk cover: an image, a .cbz, a folder, or an http(s) "
                         "link (default: page 1 of the book)")
    ap.add_argument("--no-cover", action="store_true",
                    help="tbk: write no cover at all")
    ap.add_argument("--redo", action="store_true",
                    help="rebuild output that already exists (default: skip it)")
    ap.add_argument("--cover-page", type=int, default=1,
                    help="which page to take when --cover points at a .cbz or "
                         "a folder (default 1)")
    ap.add_argument("--wall-format", choices=["tbi", "bmp"], default="tbi",
                    help="wallpaper output: tbi = 1-bit, dithered here; "
                         "bmp = greyscale sleep art, dithered on the device "
                         "into four-level grey for the lock screen")
    ap.add_argument("--sharpen-lines", action="store_true",
                    help="unsharp each page after the resize and before the "
                         "dither: line survival 86%% -> 90%% on real pages")
    ap.add_argument("--ink-protect", action="store_true",
                    help="after dithering, force solid ink black and solid "
                         "paper white: line survival 86%% -> 97%%, at about "
                         "double the tone error")
    ap.add_argument("--no-art-trim", action="store_true",
                    help="epub artwork: keep the flat border baked into a "
                         "picture instead of cropping it before fitting")
    ap.add_argument("--no-art-turn", action="store_true",
                    help="epub artwork: leave a wide picture upright, however "
                         "small it lands on a portrait panel")
    ap.add_argument("--grey", action="store_true",
                    help="write single-channel jpg/png/webp pages. The "
                         "pipeline is greyscale either way, so this is an "
                         "encoding choice: ~3%% smaller, no visible change")
    ap.add_argument("--cover-scope", choices=["volume", "series"], default="",
                    help="one cover per book (default for --mode page) or one "
                         "for the whole series (default for --mode strip)")
    ap.add_argument("--cover-dir", default="",
                    help="folder of covers named by volume number — \"1.jpg\", "
                         "\"Volume 03.png\"; a volume with none keeps page 1")
    ap.add_argument("--mode",
                    choices=["strip", "page", "wallpaper", "covers",
                             "epub"],
                    default="strip",
                    help="strip = webtoon long strip (default), "
                         "page = conventional manga one image per page, "
                         "wallpaper = pictures to .tbi, "
                         "covers = write .cover.tbi beside books that already "
                         "exist (INPUT is the books folder; no OUTPUT needed), "
                         "epub = a device-ready copy of a folder of epubs, "
                         "with covers and every picture prepared for the "
                         "reader")
    ap.add_argument("--art-stretch", action="store_true",
                    help="epub mode: autocontrast artwork 1%% — for line art "
                         "and flat character art, never for photographs")
    ap.add_argument("--page-split", choices=["off", "2", "3", "4"],
                    default="off",
                    help="page mode: show an ordinary page whole, then in "
                         "parts -- 2 (top/bottom), 3 (top/middle/bottom) or "
                         "4 (quarters). Two parts means three pictures. "
                         "Quarters follow --rtl")
    ap.add_argument("--art-dither", choices=["fs", "serpentine", "none"],
                    default="fs",
                    help="epub mode: fs for illustrations (default), "
                         "serpentine for large tonal plates (same kernel, "
                         "scan direction alternated, 29x less directional "
                         "bias), none (threshold) for text-heavy plates")
    ap.add_argument("--no-sidecar", action="store_true",
                    help="do not write the .cover.tbi beside each .tbk")
    ap.add_argument("--wall-fit", action="store_true",
                    help="wallpaper: fit the whole picture instead of filling the panel")
    ap.add_argument("--wall-dither", choices=["fs", "none"], default="fs",
                    help="wallpaper: fs (photos, default) or none (line art)")
    ap.add_argument("--trim-margins", choices=["uniform", "page", "off"],
                    default="uniform",
                    help="page mode: uniform crops every page the same (keeps "
                         "scale steady), page crops each to its own content, "
                         "off keeps the scanner border")
    ap.add_argument("--spreads", choices=["split", "split-keep", "whole", "off"],
                    default="split",
                    help="page mode: double-page spread handling. split-keep "
                         "gives three pages — the whole spread, then each half "
                         "in reading order")
    ap.add_argument("--spread-overlap", type=float, default=SPREAD_OVERLAP * 100,
                    help="page mode: how far each half reaches past the centre, "
                         "%%, so art on the gutter survives (default 6)")
    ap.add_argument("--spread-rotate", action="store_true",
                    help="page mode: turn the whole-spread page sideways — "
                         "1.8x the area, read with the device rotated")
    # Picture adjustments. The crop box is a GUI thing — there is no sane way
    # to type one — but the tone controls are exactly the ones a batch wants.
    ap.add_argument("--auto-levels", action="store_true",
                    help="stretch each picture's histogram to full range first")
    ap.add_argument("--brightness", type=float, default=1.0,
                    help="1.0 = unchanged; lifts everything, whites included")
    ap.add_argument("--contrast", type=float, default=1.0, help="1.0 = unchanged")
    ap.add_argument("--gamma", type=float, default=1.0,
                    help="1.0 = unchanged; above 1 lifts midtones only, which is "
                         "what rescues a dark photo on a 1-bit panel")
    ap.add_argument("--sharpen", type=float, default=0.0,
                    help="unsharp amount, applied after the downscale (try 1.0)")
    ap.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=0,
                    help="quarter turns clockwise")
    ap.add_argument("--side-trim", action="store_true",
                    help="crop the flat bars some webtoons bake down both "
                         "sides; measured once per chapter so the scale never "
                         "drifts between pages")
    ap.add_argument("--fill-panel", action="store_true",
                    help="aim the cut at the full page height and search "
                         "backwards for a gutter, instead of aiming at 75%%")
    ap.add_argument("--flat-pad", action="store_true",
                    help="pad a short page with a flat band of the edge row's "
                         "tone, instead of repeating the row itself (which "
                         "smears its detail down the page)")
    ap.add_argument("--tbk-reach", type=float, default=1.0,
                    help="tbk: how far past the page height the cutter may look "
                         "for a clean gutter, e.g. 1.2. Pages that overshoot are "
                         "scaled down to fit")
    a = ap.parse_args()
    if not a.output and a.mode != "covers":
        ap.error("-o/--output is required")

    adjust = clean_adjust({"auto": a.auto_levels, "brightness": a.brightness,
                           "contrast": a.contrast, "gamma": a.gamma,
                           "sharpen": a.sharpen, "rotate": a.rotate})
    adjust = {} if is_plain(adjust) else adjust
    if adjust and a.mode != "wallpaper":
        # Pages are art the author already set the tone of; the editor exists
        # for photographs. Saying nothing here would look like the flags did
        # nothing at all.
        sys.stderr.write("Note: outside --mode wallpaper these adjust the cover "
                         "image only%s.\n"
                         % ("" if a.cover else ", and no --cover was given, so "
                            "they do nothing"))

    if (a.format == "tbk" and a.mode not in ("epub", "covers")
            and (a.width, a.height) != (TBK_W, TBK_H)):
        sys.exit("tbk pages must be exactly %dx%d — the device refuses any other\n"
                 "size outright. You asked for %dx%d."
                 % (TBK_W, TBK_H, a.width, a.height))

    looks, med = ((None, None)
                  if a.mode in ("wallpaper", "covers", "epub")
                  else guess_source_mode(a.input, a.group))
    if looks and looks != a.mode:
        sys.stderr.write(
            "warning: these look like %s (median aspect %.2f) but --mode is %s.\n"
            "         %s\n"
            % ("webtoon slices" if looks == "strip" else "page scans", med, a.mode,
               "Page scans run through strip mode get cut in half; webtoons run "
               "through page mode get squashed."))

    opts = dict(DEFAULTS)
    opts.update(width=a.width, height=a.height, smart=not a.dumb, tolerance=a.tolerance / 100.0,
                fit=a.fit, format=a.format, img_ext=a.ext, quality=a.quality,
                group=a.group, upscale=a.upscale, trim=a.trim, max_blank=a.max_blank,
                side_trim=a.side_trim, tbk_fill=a.fill_panel, flat_pad=a.flat_pad,
                volumes=a.volumes, per_volume=a.per_volume,
                volume_ranges=a.volume_ranges, series=a.series,
                bpp=a.bpp, dither=a.dither, rtl=a.rtl, tbk_reach=a.tbk_reach,
                page_sharpen=1.0 if a.sharpen_lines else 0.0,
                ink_protect=a.ink_protect,
                mode=a.mode, trim_margins=a.trim_margins, spreads=a.spreads,
                spread_overlap=max(0.0, min(20.0, a.spread_overlap)) / 100.0,
                spread_rotate=a.spread_rotate, page_split=a.page_split,
                cover=a.cover, no_cover=a.no_cover, cover_page=a.cover_page, redo=a.redo,
                grey=a.grey,
                cover_scope=(a.cover_scope
                             or ("series" if a.mode == "strip" else "volume")),
                cover_dir=a.cover_dir,
                wall_fit=a.wall_fit, wall_dither=a.wall_dither,
                wall_format=a.wall_format,
                adjust=adjust, adjust_map={},
                cover_adjust=adjust if (a.cover or a.mode == "covers") else {},
                cover_sidecar=not a.no_sidecar,
                art_stretch=a.art_stretch, art_dither=a.art_dither,
                art_trim=not a.no_art_trim, art_turn=not a.no_art_turn)
    if a.mode == "covers":
        run_cover_sidecars(a.input, opts)
    elif a.mode == "epub":
        run_epubs(a.input, a.output, opts)
    elif a.mode == "wallpaper":
        run_wallpapers(a.input, a.output, opts)
    else:
        run_batch(a.input, a.output, opts)


if __name__ == "__main__":
    main()
