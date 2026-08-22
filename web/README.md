# TOYBOX Slicer for the web

The EPUB half of the desktop app, as a static page. No server, no upload, no
account: you drop a book on the page and the book never leaves your machine.

It produces **the same bytes as the desktop app**. Not "visually the same" —
the same. `tests/webbooktest.js` converts a book both ways and compares every
entry; on the volume it was built against, all 109 entries of the output EPUB
are identical, including all 28 `toybox/*.tbi`.

## Running it

Module workers do not run from `file://`, so it needs to be served. Anything
will do:

```bash
cd web
python -m http.server 8000
```

then open <http://localhost:8000>.

To publish it, push the `web/` folder to GitHub Pages — it is four JS files
and an HTML page, and it costs nothing to host because nothing runs on the
server.

## What it does

For every `<img>` the reader will put on a page, in spine order:

1. **Trim** the flat border, whatever colour it is (a plate bled to black has
   one too). Taken before fitting, so the scale is computed from the art.
   **The cover is the exception** — the first picture in reading order is left
   whole, because there the flat band is the design rather than dead space.
2. **Turn** a plate wider than 1.15:1 anticlockwise — a 2.2:1 picture covers
   27% of the glass upright and 75% turned.
3. **Fit** it whole on a white 480×800 canvas, Lanczos.
4. **Dither** to one bit and pack it as `toybox/<entry>.tbi`, 48,008 bytes.
   Serpentine by default here; the desktop app defaults to Floyd–Steinberg.

You also get **`<book>.cover.tbi`** as a second download — the shelf cover,
saved beside the book on the card. Without it the device decodes a cover
itself, which is slower to open and worse to look at; the firmware's own
comment is blunt about why (*"Floyd-Steinberg is a photographic algorithm and
it turns a flat grey background into a field of worms"*).

The sidecar is **not page one again**. It follows `cover_block()`: fitted, no
trim, **no turn**, always Floyd–Steinberg whatever the dropdown says — the
cover spec names that algorithm, and a shelf cover must not lie on its side.
When page one happens to use those settings the two are the same bytes, and
the second render is skipped. It picks the first picture in reading order,
where the desktop app uses a fuller rule (OPF-declared, then a filename saying
cover, then the largest image); on a normal book they agree.

The book's own entries are copied through **without recompressing** — the
original deflate streams are moved across byte for byte — so the output opens
in any other reader exactly as the input did, and a 15 MB novel rewrites in
milliseconds.

## Speed

Measured on this book, 28 pictures, in Chromium:

| | |
|---|---|
| desktop app, Python, one core | 1.6 s |
| web, 1 worker | 3.0 s |
| web, 2 workers | 1.8 s |

Per core the JavaScript is about 1.9× slower than Pillow's C, and the pixel
work parallelises almost linearly across workers. On an 8-core desktop it
should land near 0.5 s. The test machine had 2 cores, so anything beyond
`workers=2` is a projection, not a measurement.

## Files

```
index.html    the page
convert.js    the job: epub in, epub with toybox/*.tbi out
worker.js     one core's worth of picture work
tbi.js        trim, turn, fit, dither, pack
pil.js        Pillow's arithmetic, transcribed exactly
zip.js        enough ZIP to read an EPUB and write it back unharmed
```

### Why `pil.js` is written the way it is

It is a transcription of Pillow 12.3.0's `Resample.c` and `Convert.c`, down to
the integer truncation. That is not pedantry — a dither turns a one-level
difference into a flipped bit, so a resize that is merely *close* fails the
byte-identity test on tens of thousands of pixels. Three things bite:

- C integer division truncates toward zero; `Math.floor` does not.
- Python's `round()` is round-half-to-even; `Math.round` is not.
- Pillow thresholds at `l > 128`, not `>= 128`.

The browser's own JPEG decoder is the one part of the pipeline that is not
ours. On this book Chromium and Pillow agree on every pixel — both are
libjpeg-turbo — but that is a measured fact about these files, not a promise,
which is why `webbooktest.js` exists and runs against a real book.

## Known limits

- **SVG is skipped**, and says so. The desktop app skips it too, and the
  device cannot read one either.
- **CBZ manga and wallpapers are desktop-only.** This page does EPUB artwork
  and the cover sidecar, and nothing else.
- **The sidecar's picture is chosen by a simpler rule** than the desktop app's
  (first in reading order, rather than OPF-declared → a filename saying cover
  → the largest image). They agree on a normal book; `webbooktest.js` prints a
  note when they do not.
- **PNGs with transparency** go through a canvas, which may zero the colour of
  fully transparent pixels where Pillow keeps it. It has not changed a byte on
  any book tested so far, but it is the one place the two could drift.
- **CMYK JPEGs** are rare in EPUBs and are not covered by the byte-identity
  test.

## Tests

```bash
python tests/webref.py        # reference bytes from the desktop app
node tests/webtest.js         # the primitives: resize, dither, trim, turn
node tests/webbooktest.js     # the whole site, in headless Chromium, on a book
```

`webbooktest.js` takes EPUB paths as arguments; with none it uses the fixture
books that `tests/make_fixtures.py` draws, so a fresh clone can run it.
