#!/usr/bin/env python3
"""
Reference data for the web port.

Writes, into tests/_webref/, the exact bytes toybox_slicer.py produces for a
set of synthetic images: the greyscale after a LANCZOS resize, and the .tbi
after each dither. tests/webtest.js reads these and asserts the JavaScript
produces the same bytes. Run this first.

    python tests/webref.py
"""
import os
import sys
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
OUT = os.path.join(HERE, "_webref")

import toybox_slicer as ts        # noqa: E402


def cases():
    """Shapes chosen to exercise the awkward paths, not to look pretty."""
    rng = np.random.default_rng(11)
    yield "noise", rng.integers(0, 256, (523, 341), dtype=np.uint8)
    # A flat mid grey is where a dither's bias shows and where round-half-even
    # in the serpentine quantiser actually fires.
    yield "flat128", np.full((300, 200), 128, dtype=np.uint8)
    # Upscale, not just downscale: filterscale stays 1.0 and the coefficient
    # window is a different shape.
    yield "small", rng.integers(0, 256, (37, 29), dtype=np.uint8)
    # A picture already the right width: Pillow short-circuits one axis.
    yield "wide480", rng.integers(0, 256, (600, 480), dtype=np.uint8)
    # Landscape, to catch the turn.
    yield "landscape", rng.integers(0, 256, (400, 1000), dtype=np.uint8)
    # A plate with a flat border, to catch trim_border.
    bordered = np.full((500, 400), 30, dtype=np.uint8)
    bordered[60:440, 50:350] = rng.integers(0, 256, (380, 300), dtype=np.uint8)
    yield "bordered", bordered
    # Ramp: every level, so any off-by-one in the resize shows.
    ramp = np.tile(np.arange(256, dtype=np.uint8), (200, 3))[:, :700]
    yield "ramp", ramp


def main():
    os.makedirs(OUT, exist_ok=True)
    index = []
    for name, arr in cases():
        h, w = arr.shape
        src = os.path.join(OUT, "%s.raw" % name)
        with open(src, "wb") as f:
            f.write(arr.tobytes())
        im = Image.fromarray(arr)

        # 1. the canvas, before any dither
        canvas = ts.tbi_canvas(im, fit=True)
        with open(os.path.join(OUT, "%s.canvas" % name), "wb") as f:
            f.write(np.asarray(canvas, dtype=np.uint8).tobytes())

        # 2. each dither, as the real .tbi
        for d in ("fs", "serpentine", "none"):
            with open(os.path.join(OUT, "%s.%s.tbi" % (name, d)), "wb") as f:
                f.write(ts.make_tbi(im, fit=True, dither=d))

        # 3. trim + turn, the geometry decisions
        cut = ts.trim_border(im)
        did_trim = cut is not im
        pic = cut
        turned = pic.width > pic.height * ts.ART_WIDE
        if turned:
            pic = pic.rotate(90, expand=True)
        with open(os.path.join(OUT, "%s.prepared" % name), "wb") as f:
            f.write(np.asarray(pic.convert("L"), dtype=np.uint8).tobytes())

        index.append({
            "name": name, "w": w, "h": h,
            "trimmed": bool(did_trim), "turned": bool(turned),
            "pw": pic.width, "ph": pic.height,
        })
        print("  %-10s %dx%d  trim=%-5s turn=%-5s -> %dx%d"
              % (name, w, h, did_trim, turned, pic.width, pic.height))

    import json
    with open(os.path.join(OUT, "index.json"), "w") as f:
        json.dump(index, f, indent=1)
    print("wrote %d cases to %s" % (len(index), OUT))


if __name__ == "__main__":
    main()
