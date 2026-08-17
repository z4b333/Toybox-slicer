# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

#!/usr/bin/env python3
"""
Proof-print a .tbk: every page at the panel's true physical size.

The trick (KS's) is to write the PDF at the panel's own 235 dpi, so a viewer
showing "actual size" — or a printer — reproduces a page at exactly the
51.9 x 86.5 mm it occupies on the device. No screen calibration needed.

Image data is Flate (lossless). JPEG would smear the dither into grey mush,
which is the one thing this is meant to show honestly.

    python tbk_proof.py FILE.tbk                  # every page
    python tbk_proof.py FILE.tbk -n 12            # first 12 pages
    python tbk_proof.py FILE.tbk -p 10 11 12      # specific pages
    python tbk_proof.py FILE.tbk -o proof.pdf
"""
import argparse, os, sys, zlib
import numpy as np

import tbk_read

DPI = 235.0


class LosslessPDF:
    """Minimal PDF writer; one greyscale image per page, Flate-compressed."""

    def __init__(self, path, dpi=DPI):
        self.f = open(path, "wb")
        self.dpi = float(dpi)
        self.offsets = {}
        self.pages = []
        self.next_id = 1
        self.f.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        self.pages_id = self._reserve()

    def _reserve(self):
        n = self.next_id
        self.next_id += 1
        return n

    def _obj(self, body):
        oid = self._reserve()
        self.offsets[oid] = self.f.tell()
        self.f.write(b"%d 0 obj\n" % oid + body + b"\nendobj\n")
        return oid

    @staticmethod
    def _n(v):
        return ("%.3f" % v).encode("ascii")

    def add_page(self, arr, caption=None):
        h, w = arr.shape
        data = zlib.compress(arr.astype(np.uint8).tobytes(), 9)
        img = self._obj(
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode "
            b"/Length %d >>\nstream\n" % (w, h, len(data)) + data + b"\nendstream")
        pw, ph = w * 72.0 / self.dpi, h * 72.0 / self.dpi
        pad = 18.0 if caption else 0.0
        content = (b"q " + self._n(pw) + b" 0 0 " + self._n(ph) + b" 0 "
                   + self._n(pad) + b" cm /Im Do Q")
        if caption:
            txt = caption.encode("ascii", "replace").replace(b"(", b"\\(").replace(b")", b"\\)")
            content += (b"\nBT /F1 6 Tf 0 " + self._n(pad - 10) + b" Td ("
                        + txt + b") Tj ET")
        cont = self._obj(b"<< /Length %d >>\nstream\n" % len(content)
                         + content + b"\nendstream")
        font = b" /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>" if caption else b""
        self.pages.append(self._obj(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 " % self.pages_id
            + self._n(pw) + b" " + self._n(ph + pad) + b"] /Resources << /XObject << /Im "
            + b"%d 0 R >>" % img + font + b" >> /Contents %d 0 R >>" % cont))

    def close(self):
        self.offsets[self.pages_id] = self.f.tell()
        kids = b" ".join(b"%d 0 R" % p for p in self.pages)
        self.f.write(b"%d 0 obj\n<< /Type /Pages /Count %d /Kids [%s] >>\nendobj\n"
                     % (self.pages_id, len(self.pages), kids))
        cat = self._obj(b"<< /Type /Catalog /Pages %d 0 R >>" % self.pages_id)
        xref = self.f.tell()
        n = self.next_id
        self.f.write(b"xref\n0 %d\n0000000000 65535 f \n" % n)
        for i in range(1, n):
            self.f.write(b"%010d 00000 n \n" % self.offsets.get(i, 0))
        self.f.write(b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                     % (n, cat, xref))
        self.f.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tbk")
    ap.add_argument("-o", "--output")
    ap.add_argument("-n", "--count", type=int, help="first N pages")
    ap.add_argument("-p", "--pages", type=int, nargs="+", help="specific page numbers")
    ap.add_argument("--dpi", type=float, default=DPI,
                    help="panel density (default 235, the Sticky's)")
    ap.add_argument("--no-captions", action="store_true")
    a = ap.parse_args()

    out = a.output or os.path.splitext(a.tbk)[0] + " (proof).pdf"
    with open(a.tbk, "rb") as f:
        hd = tbk_read.read_header(f)
        idx = a.pages if a.pages else list(range(min(a.count or hd["count"], hd["count"])))
        pdf = LosslessPDF(out, a.dpi)
        for n in idx:
            if not 0 <= n < hd["count"]:
                print("skipping page %d (file has %d)" % (n, hd["count"]))
                continue
            arr = np.asarray(tbk_read.page_image(f, hd, n))
            cap = None if a.no_captions else "%s  -  page %d of %d  -  %d-bit" % (
                hd["title"], n + 1, hd["count"], hd["bpp"])
            pdf.add_page(arr, cap)
        pdf.close()
    mm = hd["width"] / a.dpi * 25.4, hd["height"] / a.dpi * 25.4
    print("%s\n  %d page(s) at %.1f dpi = %.1f x %.1f mm each"
          % (out, len(idx), a.dpi, mm[0], mm[1]))
    print("  open it at 100% / actual size in a viewer, or print at 100%")


if __name__ == "__main__":
    sys.exit(main())
