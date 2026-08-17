# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

#!/usr/bin/env python3
"""Read a .tbk back — the firmware's job, done in Python to prove the file.

    python tbk_read.py FILE.tbk            # header + integrity check
    python tbk_read.py FILE.tbk 0 5 9      # also dump those pages as PNG
"""
import os, sys, struct
import numpy as np
from PIL import Image


def read_header(f):
    h = f.read(64)
    if len(h) != 64 or h[0:4] != b"TBK1":
        raise ValueError("not a TBK1 file")
    w, ht = struct.unpack("<HH", h[4:8])
    bpp, flags = h[8], h[9]
    reserved, = struct.unpack("<H", h[10:12])
    count, page_bytes, offset = struct.unpack("<III", h[12:24])
    title = h[24:64].rstrip(b"\0").decode("utf-8", "replace")
    # The firmware's two tolerances: a dataOffset below the header is read as
    # 64 rather than refused (old converters left the field at zero), and a
    # cover flag that dataOffset cannot support is dropped rather than trusted.
    if offset < 64:
        offset = 64
    has_cover = bool(flags & 2) and offset >= 64 + 48000
    return dict(width=w, height=ht, bpp=bpp, rtl=bool(flags & 1), flags=flags,
                reserved=reserved, count=count, page_bytes=page_bytes,
                offset=offset, title=title, cover=has_cover,
                cover_claimed=bool(flags & 2))


def page_image(f, hd, n):
    """Exactly what the device does: seek, read one fixed-size block, blit."""
    f.seek(hd["offset"] + n * hd["page_bytes"])
    raw = np.frombuffer(f.read(hd["page_bytes"]), np.uint8)
    w, h, bpp = hd["width"], hd["height"], hd["bpp"]
    if bpp == 1:
        bits = np.unpackbits(raw.reshape(h, w // 8), axis=1, bitorder="big")
        return Image.fromarray((bits * 255).astype(np.uint8))
    b = raw.reshape(h, w // 4)
    vals = np.stack([(b >> 6) & 3, (b >> 4) & 3, (b >> 2) & 3, b & 3], -1).reshape(h, w)
    return Image.fromarray((vals * 85).astype(np.uint8))


def main():
    path = sys.argv[1]
    with open(path, "rb") as f:
        hd = read_header(f)
        size = os.path.getsize(path)
        expect = hd["offset"] + hd["count"] * hd["page_bytes"]
        print("%s" % os.path.basename(path))
        print("  title      %r" % hd["title"])
        print("  page       %dx%d, %d bpp, %s" %
              (hd["width"], hd["height"], hd["bpp"],
               "right-to-left" if hd["rtl"] else "left-to-right"))
        print("  pages      %d x %d bytes, from offset %d"
              % (hd["count"], hd["page_bytes"], hd["offset"]))
        print("  cover      %s" % ("480x800, 1 bpp, 48000 bytes" if hd["cover"]
                                   else "none"))
        ok = []
        ok.append(("page_bytes = w*h*bpp/8",
                   hd["page_bytes"] == hd["width"] * hd["height"] * hd["bpp"] // 8))
        ok.append(("dataOffset = %d" % (48064 if hd["cover"] else 64),
                   hd["offset"] == (48064 if hd["cover"] else 64)))
        ok.append(("cover flag and dataOffset agree",
                   hd["cover_claimed"] == hd["cover"]))
        ok.append(("reserved = 0", hd["reserved"] == 0))
        ok.append(("file size = dataOffset + pages", size == expect))
        ok.append(("row is byte-aligned", (hd["width"] * hd["bpp"]) % 8 == 0))
        levels = set()
        for n in range(hd["count"]):
            im = page_image(f, hd, n)
            if im.size != (hd["width"], hd["height"]):
                ok.append(("page %d is %dx%d" % (n, im.width, im.height), False))
                break
            levels |= set(np.unique(np.asarray(im)).tolist())
        else:
            ok.append(("all %d pages decode to %dx%d" % (hd["count"], hd["width"], hd["height"]), True))
        ok.append(("only %d grey levels used" % (2 ** hd["bpp"]), len(levels) <= 2 ** hd["bpp"]))

        # What sdcard.cpp::parseTbkHeader actually insists on before it will
        # list a book, plus the two limits that bite after listing.
        name = os.path.basename(path)
        ok.append(("firmware: 480x800 exactly", hd["width"] == 480 and hd["height"] == 800))
        ok.append(("firmware: bpp is 1 or 2", hd["bpp"] in (1, 2)))
        ok.append(("firmware: pageBytes == 48000 * bpp",
                   hd["page_bytes"] == 48000 * hd["bpp"]))
        ok.append(("firmware: pageCount > 0", hd["count"] > 0))
        ok.append(("firmware: filename <= 39 chars (%d)" % len(name), len(name) <= 39))
        ok.append(("firmware: title <= 40 bytes",
                   len(hd["title"].encode("utf-8")) <= 40))
        print("  size       %d bytes" % size)
        for label, good in ok:
            print("   %s %s" % ("PASS" if good else "FAIL", label))
        if not all(g for _, g in ok):
            print("\n  a FAIL on a 'firmware:' line means the device will not"
                  "\n  open this file, however well-formed it looks here")
        print("\n  copy it to /books on the card (the root also works)")
        if hd["cover"]:
            f.seek(64)
            raw = np.frombuffer(f.read(48000), np.uint8).reshape(800, 60)
            out = "%s_cover.png" % os.path.splitext(path)[0]
            Image.fromarray((np.unpackbits(raw, axis=1, bitorder="big") * 255)
                            .astype(np.uint8)).save(out)
            print("  wrote %s" % out)
        for n in [int(x) for x in sys.argv[2:]]:
            out = "%s_p%03d.png" % (os.path.splitext(path)[0], n)
            page_image(f, hd, n).save(out)
            print("  wrote %s" % out)
        return 0 if all(g for _, g in ok) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:      # piping into head/less
        os._exit(0)
