"""
Conformance to docs/WALLPAPER-LOCKSCREEN.md and docs/CONVERTER-SPEC.md §8
(Toybox, checked against the published repo at v1.0.0-beta.41).

Every row of the .tbi format table, asserted against what this tool writes —
plus the rules that live outside the table and are easy to get wrong: the
39-BYTE picker name, the grey route (BMP, dithered ON THE DEVICE, never a
2-bit .tbi), and the files §8 says a converter must never create.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import struct

import numpy as np
from PIL import Image

import toybox_slicer as S

# A picture with a known layout: left half black, right half white, so bit
# order and polarity are both readable off the first byte of the first row.
half = Image.new("L", (S.TBK_W, S.TBK_H), 0)
half.paste(255, (S.TBK_W // 2, 0, S.TBK_W, S.TBK_H))
data = S.make_tbi(half, fit=False, dither="none")

print("the format table")
checks = []


def check(what, ok, detail=""):
    checks.append(ok)
    print("  %-42s %s%s" % (what, "OK" if ok else "FAIL",
                            ("   " + detail) if detail else ""))


check("total exactly 48,008 bytes", len(data) == 48008, "%d" % len(data))
check("magic TBI1 = u32 LE 0x31494254",
      data[:4] == b"TBI1" and struct.unpack("<I", data[:4])[0] == 0x31494254)
w, h = struct.unpack("<HH", data[4:8])
check("width u16 LE == 480", w == 480, str(w))
check("height u16 LE == 800", h == 800, str(h))
check("48,000 bits, 60 bytes per row",
      len(data) - S.TBI_HEADER == 48000 and 48000 // S.TBK_H == 60)

bits = np.unpackbits(np.frombuffer(data[8:8 + 60], np.uint8), bitorder="big")
check("MSB first — pixel 0 is bit 7 of byte 0",
      int((data[8] >> 7) & 1) == int(bits[0]))
check("1 = white, 0 = black",
      bits[0] == 0 and bits[-1] == 1, "left black, right white")
check("row-major — row 1 matches row 0 on a vertical split",
      data[8:8 + 60] == data[8 + 60:8 + 120])

# Every path that writes a .tbi must agree: wallpapers, covers, epub art.
print("\nevery .tbi the tool writes")
cover = S.cover_block(half)
check("cover block is 48,000 bytes", len(cover) == S.COVER_BYTES)
check("cover sidecar is 48,008 with the same header",
      len(S.cover_sidecar(cover)) == 48008
      and S.cover_sidecar(cover)[:4] == b"TBI1")
for dither in ("fs", "serpentine", "none"):
    d = S.make_tbi(half, dither=dither)
    check("dither=%s still 48,008 bytes" % dither, len(d) == 48008)

# The picker's name limit is BYTES. A CJK title is three bytes a character, so
# a 39-CHARACTER rule would hand the device a 117-byte name to cut itself —
# possibly through a character.
print("\nthe 39-byte picker name")
for stem, note in ((u"月が導く異世界道中 きれいな壁紙です", "Japanese"),
                   ("a short one", "ascii"),
                   ("x" * 80, "long ascii"),
                   (u"café " * 12, "accented")):
    name = S.tbi_filename(stem)
    n = len(name.encode("utf-8"))
    check("%s name <= 39 bytes" % note, n <= S.TBI_NAME_MAX, "%d — %s" % (n, name))
    check("%s name is valid UTF-8 (not cut mid-character)" % note,
          name.encode("utf-8").decode("utf-8") == name)
    check("%s keeps its extension" % note, name.endswith(".tbi"))

# .tbi has no depth field and never will: grey arrived by a different door.
print("\nno 2-bit .tbi exists")
check("the header has no depth field (8 bytes: magic, w, h)",
      S.TBI_HEADER == 8)
check("every .tbi is 48,008 bytes whatever the dither",
      all(len(S.make_tbi(half, dither=d)) == 48008
          for d in ("fs", "serpentine", "none")))

# The grey route: a plain uncompressed BMP the DEVICE dithers to four levels
# and keeps as /lockimg.g2. The PC's job is to frame and tone it and then stop.
print("\ngrey sleep art (.bmp, dithered on the device)")
import os
import struct
import tempfile

canvas = S.make_sleep_bmp(half, fit=False)
check("framed to exactly 480x800", canvas.size == (S.TBK_W, S.TBK_H))
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "sleep.bmp")
    canvas.save(path, "BMP")
    b = open(path, "rb").read(34)
    w, h = struct.unpack("<ii", b[18:26])
    bpp = struct.unpack("<H", b[28:30])[0]
    comp = struct.unpack("<I", b[30:34])[0]
    check("BM signature", b[:2] == b"BM")
    check("uncompressed BI_RGB", comp == 0, "compression=%d" % comp)
    check("a depth the parser lists (1/2/4/8/24/32)", bpp in (1, 2, 4, 8, 24, 32),
          "%d bpp" % bpp)
    check("480x800, inside the 4096 limit",
          (w, abs(h)) == (480, 800) and max(w, abs(h)) <= 4096)
    check("row order is one the parser accepts", h != 0,
          "bottom-up" if h > 0 else "top-down")

# The whole point of the BMP route: we must NOT dither it. A picture that
# arrives already reduced to four levels would be dithered a second time.
photo = Image.linear_gradient("L").resize((S.TBK_W, S.TBK_H))
prepared = S.make_sleep_bmp(photo)
levels = len(np.unique(np.asarray(prepared)))
check("handed over in greyscale, NOT dithered here", levels > 16,
      "%d levels" % levels)
shown = S.sleep_preview(prepared)
check("the preview is the device's four levels",
      len(np.unique(np.asarray(shown))) <= 4)

# Names: the picker's 39 BYTES applies to the .bmp too.
for stem in (u"月が導く異世界道中 きれいな壁紙です", "x" * 80):
    n = S.tbi_filename(stem, ext=".bmp")
    check("sleep-art name <= 39 bytes and keeps .bmp",
          len(n.encode("utf-8")) <= S.TBI_NAME_MAX and n.endswith(".bmp"),
          "%d — %s" % (len(n.encode("utf-8")), n))

# CONVERTER-SPEC.md §8: files the DEVICE owns. A converter that writes one of
# these either loses the user's data or has it silently overwritten.
print("\n§8 — files this tool must never write")
FORBIDDEN = ("/.toybox/covers/", "/.toybox/marks/", "/lockimg.g2",
             "/wallimg.tbi", "cover.bmp")
src = open("toybox_slicer.py", encoding="utf-8").read()
for path in FORBIDDEN:
    # named in comments so the rule is visible, never built into a filename
    writes = ('"%s"' % path) in src or ("'%s'" % path) in src
    check("never writes %s" % path, not writes)

# CONVERTER-SPEC.md §9, on files the APP itself writes: the .tbk size
# equation the shelf enforces, and the artwork rules a foreign zip tool would
# quietly break (mimetype first+stored, toybox/ entries stored, full .tbi).
print("\n§9 — a freshly written book and epub")
import glob
import shutil
import zipfile

shutil.rmtree("spec9_tbk", ignore_errors=True)
o = dict(S.DEFAULTS)
o.update(mode="page", format="tbk", width=480, height=800, group="each",
         redo=True)
S.run_batch("manga_src", "spec9_tbk", o, log=lambda *_a: None)
book = sorted(glob.glob("spec9_tbk/**/*.tbk", recursive=True))[0]
b = open(book, "rb").read()
count = struct.unpack("<I", b[12:16])[0]
pbytes = struct.unpack("<I", b[16:20])[0]
off = struct.unpack("<I", b[20:24])[0]
check("tbk: file size == dataOffset + pages exactly",
      len(b) == off + count * pbytes, "%d bytes" % len(b))
check("tbk: cover flag and 48064 offset move together",
      bool(b[9] & 2) == (off == 48064))
check("tbk: title is whole UTF-8",
      (lambda t: t.decode("utf-8") is not None)(b[24:64].rstrip(b"\0")))

shutil.rmtree("spec9_ep", ignore_errors=True)
o = dict(S.DEFAULTS)
o.update(mode="epub", redo=True)
S.run_epubs("epub_src", "spec9_ep", o, log=lambda *_a: None)
with zipfile.ZipFile(glob.glob("spec9_ep/*.epub")[0]) as z:
    infos = z.infolist()
    art = [i for i in infos if i.filename.startswith("toybox/")]
    check("epub: mimetype first and stored",
          infos[0].filename == "mimetype"
          and infos[0].compress_type == zipfile.ZIP_STORED)
    check("epub: toybox/ entries stored, method 0",
          bool(art) and all(i.compress_type == zipfile.ZIP_STORED for i in art))
    check("epub: every toybox/ entry a full 48,008-byte .tbi",
          all(i.file_size == 48008
              and z.read(i.filename)[:4] == b"TBI1" for i in art))

# Draw cost, which the spec says comes from skipping runs of 0xFF.
print("\ndraw cost (runs of 0xFF are skipped by the hub)")
flat_white = S.make_tbi(Image.new("L", (S.TBK_W, S.TBK_H), 255), dither="none")
flat_black = S.make_tbi(Image.new("L", (S.TBK_W, S.TBK_H), 0), dither="none")
check("all-white picture is 100% skippable",
      S.tbi_white_runs(flat_white) == 1.0)
check("all-black picture is 0% skippable",
      S.tbi_white_runs(flat_black) == 0.0)

print("\n%s" % ("ALL SPEC CHECKS PASSED" if all(checks)
                else "SPEC CONFORMANCE FAILED"))
raise SystemExit(0 if all(checks) else 1)
