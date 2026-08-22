# TOYBOX Slicer

Converts **`.cbz` and `.epub`** for the **Seeed reTerminal Sticky** running
Toybox — and makes the pictures that go with them. Nothing else: 480×800,
one bit, `.tbk`.

**One job, on purpose.** The Library tab, which regrouped files into volumes
without rendering a pixel, was removed along with the Kobo tab and the
free-size "Other reader". Filing files is not converting them. What is left
is two tabs: **Convert** (books in, device pages out) and **Wallpaper**
(pictures for the panel), plus **Test** and **Inspect**, which are aids to
converting rather than jobs of their own.

**One device, on purpose.** The Kobo tab and the free-size "Other reader" are
gone as of this version — every button here writes something the Sticky can
open. The engine still has its `.cbz`, `.pdf` and loose-image sinks and the
CLI still reaches them (`-f`, `-W`, `-H`), so nothing was thrown away; the
GUI just no longer offers a file the device would refuse.

## What is in the folder

| | |
| --- | --- |
| `toybox_slicer.py` | the app — double-click it |
| `toybox_slicer.settings.json` | everything you set, remembered. A `toybox_slicer.settings.json` from the old name is read once and adopted, so nothing was lost in the rename |
| `README.md` / `HANDOFF.md` | this file, and the session-to-session handoff |
| `guides/` | things to look at: the settings guide, the 1-bit rendering comparison, the true-size proofs, the test-card `.tbk`s |
| `tests/` | the standing checks — run any of them with `python tests/<name>.py`; they find the app one level up by themselves |
| `web/` | the same EPUB conversion as a static page, for people without Python — see [Epubs in a browser](#epubs-in-a-browser) |
| `tools/` | `stage-site.mjs`, which lays `web/` out the way the Toybox site serves it |
| `_old/` | superseded early scratch, safe to delete |

## Setup (once)

```
py -m pip install pillow numpy
```

Then double-click `toybox_slicer.py`.

## What it does

1. Reads `.cbz` chapters (or folders of loose images).
2. Stitches every slice in a chapter back into one continuous strip. This
   repairs rips that were already cut mid-frame — a very common problem.
3. Re-cuts the strip to your page size, snapping each cut to a blank gutter
   so pages never slice through art, faces, or speech bubbles.
4. Writes numbered images, a `.cbz`, a `.pdf`, or a `.tbk` for the Sticky —
   one file per chapter, or grouped into volumes.

## Using it day to day

**Three tabs, named for the three jobs.**

| tab | what it does |
| --- | --- |
| **Convert** | books → device pages. One flow: pick a folder, the scan says what it found, Convert. |
| **Wallpaper** | pictures → the panel: 1-bit `.tbi`, or greyscale `.bmp` sleep art the device dithers itself. |

**Inspect** sits as a button beside Convert: reading a finished file back is a
tool, not a workflow.

There used to be seven tabs — Webtoon, Manga, Kobo and Epub each had their own
— but those were four doors into one machine. The app already *measures*
whether a folder is webtoon slices or page scans (median aspect: slices ~0.35,
scans ~0.67) and spots epubs by extension. So the Convert tab asks the one
thing it cannot know:

- **Source** — *auto* by default; the measurement that used to power the
  "wrong tab?" warning now just picks the pipeline. Override it and the
  warning comes back, pointed the right way.

There is no **Device** row any more, and no page-size or format control: the
panel is 480×800 and the book format is `.tbk`, so neither was ever a real
question here.

**Everything tuned lives behind one "Advanced settings" expander**, and only
the sections the current source actually uses are shown: the cutter for a
webtoon, margins/spreads for manga, artwork treatment for epubs. The defaults
were all measured on real chapters; a typical run never opens it.

A settings file from any older layout — the seven tabs, or the flat file
before that — seeds the new one on first launch: folders, cutting, covers,
everything. A saved format or page size from the device-picker era is the one
thing that does *not* carry: those are pinned to `.tbk` at 480×800, because a
`.cbz` from a box nobody can see is a file the Sticky cannot open.

- **It looks in the folder and tells you what is there.** Choosing an input
  folder scans it — chapter count and formats, first and last name, the
  numbering (range, gaps, half chapters, names with no number), typical page
  size, whether these read as webtoon slices or page scans, spreads found, and
  the total size — then waits for OK. Warnings come with it: a ranges run that
  will be refused, a tab that disagrees with what the images look like, a card
  path over 127 bytes. A tab with no folder yet opens the picker for you; one
  that already has a folder stays quiet. **Scan** beside Convert looks again
  whenever you want. Filenames and image headers only — no pixels are decoded,
  so a 78-series library answers in about a second.
- **Test shows you six real pages before you commit to a run.** Beside Convert,
  on every tab. It picks pages **at random** from that tab's folder and renders
  them through the same code a run uses — dither, depth, spreads, margin trim,
  the lot. **Two views**, and *On the glass* is the default: a simulation of
  the panel at its true physical size (computed from your monitor's real dpi),
  with ink-on-paper tones (~15:1, not a monitor's ~1000:1), an averaged shrink,
  and a touch of capsule bleed — because a monitor showing the raw bitmap at
  1:1 is systematically *crueller* than the device: over twice the physical
  size, so the eye cannot blur the dither dots into tone the way it does at
  235 dpi. The glass will look better than a 1:1 preview, and a preview should
  not mislead in that direction. *Exact pixels* shows the written bitmap for
  inspecting the dither pattern itself. Random on purpose:
  page 1 of chapter 1 is the page every setting was already tuned against, and
  the least likely to surprise you. **Different pages** rolls again. A page-scan
  test reads a few images; a webtoon test stitches three slices so the cuts are
  real. Both answer in under a second, against minutes to hours for the run you
  are deciding about. What it shows is not an impression of the output — the
  sampled page is byte-identical to the page the converter writes, and
  `sampletest.py` asserts exactly that.
- **It shows you the run before it starts.** Convert opens a short
  confirmation: where from, where to, **the series name it worked out**, the
  first filename it will write, volumes, page size, depth, cover, spreads. It
  reports *derived* values, not just the boxes you can already see — a stale
  series name is invisible in the form and obvious as
  `Writes: A Pervert's Daily Life/Volume 1.tbk` on a Black Clover run. Untick
  *Show this before every run* to skip it.
- **The series name follows the input folder.** Point at `D:/Manga/Black
  Clover` and the series is *Black Clover*. Type your own and it stays; change
  the folder again and a name you typed is kept, while an auto one moves on. A
  series name inherited from an older settings file is dropped outright rather
  than applied to whatever you convert next.
- **Everything is remembered**, per tab, in `toybox_slicer.settings.json` beside
  the script. Saving happens **as you change things**, not only on exit, so it
  survives a force-quit. If the file cannot be written the log says so rather
  than quietly forgetting.
- **Browse opens where you left off**, falling back to the parent folder, then
  the tab's other folder.
- **Work already done is skipped.** Re-running after changing one setting takes
  seconds instead of hours. Each tab has its own **Redo everything** tick, so a
  redo left on for one job cannot surprise another.
- **Outputs are written to a `.part` file and renamed only when complete**, so
  an interrupted run never leaves a file that looks finished.
- **The wrong tab is caught before it costs a run.** Source images are measured
  first: webtoon slices sit near 0.35 wide over tall, page scans near 0.67. If
  they disagree with the tab you are on, you get asked.
- **A saved window size can never leave the window off the screen.** The
  geometry is restored clamped to the actual display: a size stored back when
  the window needed 921px, or one saved on a bigger monitor, comes back
  fitting.
- **You can always tell it apart from a freeze.** While a run is going, a line
  above the progress bar shows a spinner, elapsed time, which chapter, which
  phase, and the page count. It is redrawn four times a second **by the window
  itself**, so a worker buried in one enormous chapter cannot stop the clock.
- **Hover any control for a worked example** — a real number from a real
  chapter, not a restatement of the label.

## What each setting looks like

`Settings guide.pdf` shows every setting that changes how a page **looks**,
rendered side by side on real chapters — search window, trim, page height mode,
bit depth, dithering, margins, spreads, reach, and the editor's tone controls. Where two options produce the
same result on a given chapter it says so rather than pretending otherwise.

Regenerate it after changing a default:

```
python tests/make_guide.py
```

## Settings tuned for 480x800

Measured against *What Happens Inside the Dungeon*, Episodes 001 / 010 / 097:

| Setting | Value | Why |
| --- | --- | --- |
| Width x Height | 480 x 800 | target device — the **Sticky** preset, and the default |
| Smart cut | on | |
| Search window | 35% | the default 18% was too tight — median gap between usable cut points in this series is ~500-690px |
| Page height mode | Natural | pages vary 500-1100px, each ending on a real panel break |
| Trim blank gaps | optional, 60px | recovers 18-31% of the page count |
| Upscale | off | source is 720-1080px wide, target is 480 |

Result: **2.8%** of pages start mid-artwork, down from roughly 25-30%
before tuning. The remainder are splash panels taller than one page, where
no clean break exists; those cut at the flattest available row.

## TBK — output for the Sticky

`.tbk` is the format the Sticky's reader (`tool_book.h`) opens: a 64-byte
header then fixed-size pages in the framebuffer's own layout, so a page turn is
seek, read, blit — no decoder, no zip. Verified against the firmware repo's own
converter: **1-bit pages come out byte-identical**, and both headers match
exactly at 1 and 2 bpp.

Pick **TBK (Sticky)** as the output format. Volumes, trim and tolerance all
still apply. Defaults are 480x800, 2-bit, Floyd-Steinberg.

**480×800 is the only size a `.tbk` may be** — `parseTbkHeader` refuses any
other outright, so a file at the wrong size lists and then fails to open. The
size preset defaults to **Sticky 480×800**, and both the GUI and the command
line refuse to write a `.tbk` at anything else (the GUI offers to fix it).

### Filling the panel: side bars, and the smear

Three options in **Cutting**, all off by default. They exist because a real
webtoon exposed two separate problems, and the measurements disagreed with
what I first guessed.

**Trim the bars down the sides.** Some webtoons are published with flat bars
baked down both edges — the art sits in a middle column and the rest is
padding inside the file. Measured on a real slice: **816 × 1359, with the art
only from x 212 to 724** — 63% of the width, and the bars uneven, 212 px left
against 91 px right. Scaled to the 480-wide panel that leaves the art just
**302 px**; trimmed, it uses the full 480. That is **1.6× more detail**, and
it stops the art sitting off-centre with a fat dark band down one side.

The crop is measured **once for the whole chapter** — the median of up to 24
sampled slices — and applied to every slice. Cropping each slice to its own
content would make each one scale differently, and the art would visibly grow
and shrink as you read; that is the same 17% page-to-page swing the manga
margin trim already learned to avoid. It ignores a bar under 2%, and refuses
outright if the "margin" would be more than 45% of the width.

**Flat bands instead of a smeared edge row.** This is the fix if pages look
*dragged*. A page shorter than the panel is padded to full height, and the
padding used to repeat the page's last row of art — so a row crossing a tree
line or a crowd was pulled down the page as unbroken vertical stripes.
Measured inside the padded band: the mean vertical run goes from **unbroken —
every column one continuous stripe — to 1.3 px**. The band takes that row's
median *tone*, so a black page still gets a black band, which is why the
padding copied the edge in the first place.

**Fill the panel**, and an honest warning: it helps less than it sounds. It
aims the cut at the full page height and searches backwards for a gutter,
instead of aiming at 75% and searching both ways. Measured on the sample
chapters, the median page went from **553 to 577 rows — about 4%**. The cut
still has to land on a gutter, and aiming higher does not put one there. It
costs nothing, so it ships, but the gain is small.

Command line: `--side-trim`, `--flat-pad`, `--fill-panel`.

### Epub artwork gets the same dithers as everything else

The pictures inside an epub used to offer only Floyd–Steinberg or a
hard threshold, and the choice was resolved by testing whether the
label started with "hard" — then collapsed so that anything which
was not the threshold became Floyd–Steinberg. Serpentine could not
reach the renderer even if you asked for it.

All three picture routes — book pages, wallpapers and epub artwork —
now resolve through one table. **Serpentine is worth having here**:
light-novel plates are large tonal illustrations, exactly where
Floyd–Steinberg's directional bias organises into faint diagonal
worms (measured at 29× worse than serpentine), and the 130 ms a
picture is nothing across the ten or twenty in a book.

`--art-dither fs | serpentine | none`.

### Splitting a single page

**Split page** in the manga settings shows an ordinary page whole,
then again in parts. A whole B5 scan on a 480x800 panel puts the
lettering below what most people read comfortably; split, each part
fills the glass.

| setting | pictures per page |
| --- | --- |
| no — one page as it comes | 1 |
| top and bottom | **3** — whole, top, bottom |
| top, middle, bottom | **4** |
| four quarters | **5** |

The whole page comes first on purpose, so you always see what the
next pages are zooming into — the same shape as *whole spread, then
each half*. Parts overlap by the Spreads overlap, so a bubble sitting
on the cut survives whole in one of them, and quarters follow the
**Right-to-left** tick: rows run top first, but the right-hand
quarter of each row leads.

Detected spreads are left to the Spreads setting — nothing is cut
twice. Trimming stays with **Margins**, which is where the
uniform-versus-per-page choice belongs.

`--page-split off | 2 | 3 | 4`.

### Rendering: dithering, lines, and what was measured

Three settings decide how a greyscale page becomes the one or two bits the
panel has. All three were chosen by measuring, not by argument: `ditherlab.py`
renders the same page through 18 candidates and scores each, and
`ditherguide.py` turns the finalists into `1-bit rendering.pdf` — four real
interior pages at the panel's true 235 dpi, with 3× zooms on screentone and on
linework, and the greyscale source alongside.

Averages over four pages. Scores are computed after a 1.2px blur, because at
235 dpi nobody sees one pixel — scoring raw black-and-white against greyscale
ranks a hard threshold first and tells you nothing. `worm` is the difference
between the error's two diagonal autocorrelations: the directional banding
raster-order Floyd–Steinberg leaves in flat greys.

| | tone | artifact | lines | worm |
| --- | --- | --- | --- | --- |
| **Floyd–Steinberg** (default) | 5.4 | 4.9 | 86% | 0.115 |
| **Floyd–Steinberg, serpentine** | 5.5 | 5.0 | 85% | **0.004** |
| **+ sharpen lines** | 8.2 | 7.1 | **90%** | 0.014 |
| **+ keep solid ink solid** | 16.4 | 8.9 | **97%** | 0.008 |
| Atkinson | 13.5 | 7.2 | 92% | 0.016 |
| blue noise | 20.7 | 19.0 | 82% | 0.011 |
| Otsu / Sauvola / edge-mask hybrid | 44 / 61 / 35 | 17 / 20 / 15 | 100 / 80 / 100% | — |

- **Serpentine** is the same kernel with the scan direction reversed every
  other row. Identical tone, 29× less directional bias — and 107× on a single
  real page. It costs 130 ms a page against Pillow's 2 ms, which is why it is
  offered rather than made the default.
- **Sharpen before dithering** is unsharp after the resize. At 1 bit a line is
  either there or it is not, and resampling a 1067px scan to 480 softens
  strokes just enough for the dither to break them.
- **Keep solid ink solid** puts back the black that error diffusion spent on
  reproducing grey. The crispest linework measured, at roughly double the tone
  error — a trade, and the right one for 1-bit manga.

**All three are off by default.** Every one changes every page it touches, and
the existing output is what all the tuning was done against; a page written
with the defaults is byte-identical to what it was before these existed, and
`rendertest.py` asserts exactly that.

What lost, and it is worth recording: **adaptive thresholding does not help
here.** Otsu, Sauvola and an edge-mask hybrid all destroy screentone — 6–11×
the tone error — because they answer a question these files do not ask.
Sauvola is for unevenly lit document scans; a digital manga scan is not one.
Blue noise lost on tone outright.

```
--dither serpentine    --sharpen-lines    --ink-protect
```

### What the device requires

These are read out of `sdcard.cpp` and `tool_book.h`, not guessed. `tbk_read.py`
checks every one of them.

| | |
| --- | --- |
| Location | `/books` on the SD card, or a series folder under it. **`bookList` at `ecc63ab` does not recurse** (`if (f.isDirectory()) continue;`) — on that build, books inside a series folder are invisible. Newer firmware shows those folders as series. |
| **Filename** | **39 characters max, `.tbk` included.** Longer names are truncated into `char file[40]`, so the book lists and then fails to open. Rarely reached now that the series is a folder, but the tool still shortens and says so if it happens. |
| Title | 40 bytes of UTF-8, shown in the list. Kept in full even when the filename is shortened. |
| Page size | exactly 480x800 |
| pageBytes | must equal `48000 * bpp`, or the header is rejected as "lying about itself" |
| Book list | **8 titles.** More volumes than that and the rest are invisible. |
| Reading position | saved against a hash of the filename — renaming a file loses your place |

**Books only come off SD.** There is no internal-flash path in the reader, so
the card has to work. It shares the display's SPI bus, which is the least-proven
thing on the board; the service screen's SD probe tests it (including whether
the panel still answers afterwards) and that is worth running first.

| Option | Default | Notes |
| --- | --- | --- |
| Bit depth | 2-bit | `epd.displayGrey2bpp()` exists and the reader uses it, so grey works on hardware today. Under the footer, or on a host without grey, the reader dithers 2-bit down to 1-bit itself. |
| Dithering | Floyd-Steinberg | Best on dark tonal art. **Atkinson** is crisper on line art but crushes midtones and is ~200x slower. **None** is for testing. |
| Reading direction | left-to-right | Set in the Manga tab, not here — see that section. |
| Reach | 1.0 | See "the ceiling" below. |

| | per page | 10-chapter volume |
| --- | --- | --- |
| 1-bit | 46.9 KB | ~45 MB |
| 2-bit | 93.8 KB | ~89 MB |

### Why not just use tools/make_tbk.py

The firmware repo ships its own converter, and for conventional page-per-image
manga it is the right tool — it scales each page to fit and centres it.

Run a webtoon through it and every long strip is squashed to fit 800px tall,
which is the whole problem this tool exists to solve. TOYBOX Slicer stitches the
chapter back into one strip, re-cuts it on gutters, and only then packs pages.
Use `make_tbk.py` for page manga, this for vertical scroll.

Two other differences: 2-bit dithering here goes through Pillow's `quantize()`
rather than a Python loop, which is ~170x faster (8 ms a page against roughly a
second), and titles are truncated on a UTF-8 character boundary so a Thai or
Japanese title cannot end in half a character.

### The ceiling, and what it costs

`.tbk` requires every page to be exactly 480×800. That is a real constraint on
the cutter, which normally lets pages run to whatever height ends on a clean
gutter. Measured on Episodes 001 / 010 / 097:

| | pages | cuts through art | pages shrunk |
| --- | --- | --- | --- |
| cbz/pdf today (no ceiling) | 289 | 3.8% | — |
| tbk default (ceiling 800) | 389 | 9.8% | none |
| tbk with `reach 1.2` | 350 | 6.3% | 21% |

So a hard ceiling roughly **triples** the rate of cuts landing in artwork,
because the cutter can only ever cut early — it can't reach past 800 to find
the gutter it wants. To claw some back, **reach** lets it look further (e.g.
`1.2` = up to 960px) and scales that page down to fit. At `1.2` about a fifth
of pages end up at 83–100% size, and a third of the bad cuts go away. Whether
that trade is worth it is a taste call best made on hardware.

Under the ceiling the tool aims at 75% of the page height, not 100% — that
measured best, because it leaves the gutter search room on both sides.

### Cover pages

Every `.tbk` gets a cover: **page 1 of the book** by default. To use something
else, point the **Cover image** field at any of:

- a picture — `.jpg`, `.png`, `.webp`, `.bmp`
- **a `.cbz`** — the page is taken from inside it, so you never have to unzip
  one by hand to set a cover
- a folder of images

with **page** choosing which page to take from an archive or folder (1 by
default, which for a manga volume is its cover). It goes in at offset
64, 48,000 bytes, between the header and page 0 — the device uses it for the
loading screen, the hub's recently-read strip and, optionally, the lock screen.

For manga this needs no thought at all: page 1 of a volume *is* the cover, and
it comes out at full 480×800 rather than reduced to a thumbnail.

#### How many covers a run makes

The two tabs answer this differently, because the two kinds of book are
different things:

| | covers | why |
| --- | --- | --- |
| **Webtoon** | **one for the whole series** | it is one continuous story cut into parts; part 7 opening on a random panel is not a cover |
| **Manga** | **one per volume** | a volume is a book in its own right, and its first page already is its cover |

On the **Webtoon** tab the cover is made once — from the picture in the Cover
box, or from the first part's first page — and the exact same 48,000 bytes go
into every part and every sidecar. The Cover box also takes a **link**: paste
`https://…/cover.jpg` and it is downloaded when the run starts, which is
usually where a webtoon's real cover lives.

On the **Manga** tab each volume gets its own. Leave **Covers** empty and that
is each volume's own first page. Point it at a **folder of covers** and they
are matched by the number in the filename — `1.jpg`, `01.png`, `Volume 3.jpg`,
`vol.03.webp` all find their volume; a volume with no picture there quietly
keeps page 1. (The single **Cover image** box still works too, if you want one
picture on every volume.)

```
--cover-scope series|volume   # default: series for --mode strip, volume for --mode page
--cover-dir "D:\Covers"       # folder of covers named by volume number
```

If page 1 is blank — common at the top of a webtoon volume, where the first
slice is often empty or a bare logo — the first page with something on it is
used instead, since a blank loading screen tells you nothing about the book.
`--no-cover` turns the whole thing off.

The cover is built from the page **before** it is quantised to 2-bit, so it is
dithered once from the original greyscale rather than re-dithered from an
already-dithered page.

Prepared as the cover spec asks: greyscale, aspect-fit into 480×800 with
Lanczos, centred on a **white** canvas (not cropped to fill — a cover with its
title sliced off is worse than one with margins), Floyd–Steinberg to 1 bit, no
contrast stretch. Always 1 bpp even when the pages are 2-bpp grey. Verified
byte-identical to the reference implementation in the spec.

Two header fields move together, and the tool never sets one without the other:

| offset | field | with a cover |
| --- | --- | --- |
| 9 | `flags` | bit 1 set (bit 0 is still right-to-left) |
| 20 | `dataOffset` | `48064` instead of `64` |

```
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -f tbk                    # page 1
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -f tbk --cover art.jpg    # a picture
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -f tbk ^
    --cover "vol01.cbz" --cover-page 1                                     # from a .cbz
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -f tbk --no-cover
```

**Requires firmware that reads `dataOffset`.** As of `ecc63ab` the public
`sticky-toybox` still seeks to a hardcoded `64 + idx * pageBytes`, so a
cover-bearing file would be misread there — harmlessly off by one page in a
1-bit book, badly misaligned in a 2-bit one. Check your build, or use
`--no-cover`, before putting these on a card.

### The sidecar, and what changed in beta.41

Beta.41 adds a second sidecar spelling: **`<stem>.cover.bmp`**, a plain BMP the
device scales and dithers itself — recommended by the spec because it keeps a
card on one picture format across firmwares. The prepared **`.cover.tbi` this
tool writes is still honoured and wins when both exist**, and it remains the
higher-quality route by the spec's own argument: your machine has the whole
image and a real dithering library; the device has a streaming decoder and a
band of RAM. So nothing changes here — the tool keeps writing `.cover.tbi`.
Also new in beta.41: the device lists books from `/Read` and `/epub` (CrossInk
shelf roots) beside `/books`, and from the card root; and it reads recipes from
`/recipes/*.json`, which need no converting at all.

### The `.cover.tbi` sidecar

The firmware also reads a cover from a file beside the book — same stem,
`.cover.tbi` — and **it wins over the one inside**. It is re-read whenever it
changes, works for `.epub` as well as `.tbk`, and makes the book open faster
because there is nothing to decode.

```
/books/Uketsu/strange-houses.tbk
/books/Uketsu/strange-houses.cover.tbi
```

The app writes **both** by default. The sidecar is what any firmware that reads
one will use and can be swapped without rebuilding a 10 MB volume; the embedded
block travels with the book when it is moved or renamed, and is the only one an
older build can see. Untick *Also write a `.cover.tbi` beside each book* (or
`--no-sidecar`) to stop.

Both copies are **the same 48,000 bytes** — the sidecar is the embedded block
with a wallpaper header on it, so there is no second dithering path and the two
cannot drift apart. Verified byte-identical to the `make_cover()` in the cover
spec.

### Covers for books already on the card

*Output & volumes → Covers for books already on the card* takes a folder,
walks its series subfolders, and writes a `.cover.tbi` beside every `.tbk` and
`.epub` it finds. **Nothing is rewritten** — the books are only read, which is
the point of the sidecar: a whole library can be re-covered without
reconverting a page. Books that already have one are skipped unless *Redo
everything* is ticked, and any cover adjustments from the editor are applied.

Where each cover comes from:

- **`.tbk`** — its embedded cover, or page 1 if it hasn't got one.
- **`.epub`** — the EPUB 3 `properties="cover-image"` manifest item, then the
  EPUB 2 `<meta name="cover">`, then a file called *cover*, then the largest
  image in the book. Each fallback is there because real libraries contain
  books that only the next one down finds.

From the command line: `python toybox_slicer.py "D:\Books" --mode covers`
(no `-o` — it writes beside what it reads).

Keep sidecars out of the folders the device scans for **wallpapers**. Books
live in `/books` and wallpapers in the root or `/wallpapers`, so they don't
normally collide, but a `.cover.tbi` copied into a wallpaper folder is a valid
48,008-byte `.tbi` and will show up as one.

### Checking a file

`tbk_read.py` does the firmware's job in Python: parses the header, decodes
pages and checks the file is internally consistent.

```
python tbk_read.py "My Series Volume 1.tbk"          # header + integrity
python tbk_read.py "My Series Volume 1.tbk" 0 12 40  # also dump those pages as PNG
```

### Seeing it at real size

A page is **51.9 × 86.5 mm** on the panel — much smaller than it looks on a
monitor, and no browser can be trusted to show it true size. `tbk_proof.py`
sidesteps that by writing a PDF at the panel's own 235 dpi, so any viewer set
to 100% (or a printout at 100%) is exactly device size.

```
python tbk_proof.py "My Series Volume 1.tbk" -n 12      # first 12 pages
python tbk_proof.py "My Series Volume 1.tbk" -p 10 11   # specific pages
```

Image data is Flate, not JPEG — JPEG smears a dither into grey mush, which is
the one thing this is meant to show honestly. Pages come out bit-identical to
the `.tbk`. `--dpi` retargets it if the panel spec ever changes.

## Manga — the second tab

The **Manga — page per image** tab is for conventional manga, where each image
in the `.cbz` is already a page. It is the opposite job to the webtoon tab and
shares none of its cutting: stitching a page scan into a strip and re-cutting
it on gutters would take pages that are already right and slice them in half.
Each page is fitted as it is.

Everything outside the two tabs is shared — page size, volumes, output format,
TBK settings. Only the middle of the window changes. Settings that apply to one
pipeline only live in its tab: **Upscale** under Webtoon, **Right to left**
under Manga.

| Setting | Default | Notes |
| --- | --- | --- |
| Trim margins | uniform | See below. |
| Double-page spreads | split into two | A spread letterboxed onto one page is about half height, which is unreadable at 52 mm. Split order follows the reading direction. |
| Right to left | off | **Manga reads right to left** — tick it, or the reader's tap zones and every split spread come out backwards. It lives in this tab because it only applies here: a sliced webtoon is always written left-to-right, so a tick left over from a manga run cannot leak into one. |

Chapter names come from `ComicInfo.xml` when the `.cbz` carries one, so a file
called `a025b461-Official_Chapter_1_c27720.cbz` still becomes `Chapter 001`.

Tested against: nested chapter folders inside one `.cbz`, entries stored out of
order, mixed `.jpg` and `.png`, colour pages, double spreads, and extra-tall
4-koma pages. Pages inside an archive sort on their full path, so a volume
packaged as `ch01/001.jpg`, `ch02/001.jpg` … keeps its chapters in order rather
than interleaving them.

### Half chapters, and what a range covers

`Chapter 100.5` is chapter **100.5**, not chapter 5. It sorts between 100 and
101, and a range endpoint covers that chapter **and its extras** — so
`90-100` takes 100 and 100.5, and `101-` starts at 101. A `.5` is an omake
sitting after 100, not a chapter of its own, and stranding it in a volume by
itself is nobody's intent.

`Chapter 100v2` is a re-release of 100, so it reads as 100. A number that
follows a chapter marker (*Chapter*, *Ch.*, *Episode*, *#*) beats a number that
merely comes last, which is what `Vol 2 Ch 100.5` needs.

**If the names cannot be numbered, a ranges run is refused** rather than run
wrongly. Ranges are read against chapter numbers; when the names cannot give
them the app used to fall back to numbering by reading position, at which point
`90-100` matched nothing, everything landed in one leftover volume, and it
looked like the ranges had simply been ignored. Now it stops and names the
chapters it could not read:

```
Volume ranges need chapter numbers, and these names cannot give them
— no number in the name:
    Prologue
Nothing was converted. Use 'every N chapters' instead, or rename the
chapters so their numbers read in order.
```

### Double-page spreads

Set **Double-page spreads** to *whole spread, then each half* and a spread
becomes **three pages**: the full picture, then each half in reading order —
right half first when right-to-left is ticked, verified by comparing the output
against the source halves rather than by trusting the flag.

Two settings make that trio worth reading:

**Halves overlap, 6% by default.** A spread cut exactly down the middle cuts
whatever stands on the gutter — a face, a raised blade — in half on *both*
pages, so neither shows it whole. Measured on a 2133px spread: with no overlap
a 48px band across the gutter matches nothing in either half; at 6% (256px
repeated) the right half contains it exactly. Set it to 0 for a clean cut; past
about 12% the repeat starts to read as a stutter.

**Turn the whole-spread page sideways.** Upright, a 2133×1600 spread letterboxes
to 480×360 — 45% of the panel, which makes the overview *half the size* of the
half-pages it is previewing. Turned it is 480×640: 80% of the panel, **1.78×
the area**. It is rotated anticlockwise, so it comes upright when you turn the
Sticky **clockwise**. Only the overview turns; the halves stay upright.

On the command line: `--spreads split-keep --spread-overlap 6 --spread-rotate`.

### Trimming, and why uniform is the default

Cropping the scanner border puts 10-15% more resolution into the art, which
lands on small dialogue — the hardest thing to read on this panel. The catch is
that cropping each page to its own content scales every page differently.
Measured on a real chapter: a median 12% crop, but a **17% swing in page-to-page
scale**, so characters grow and shrink as you read.

`uniform` measures the whole chapter once and crops every page the same way, so
the scale never moves. When the art bleeds to the edge — as it does on that
chapter — there is no shared margin and it correctly trims nothing, and says so.
Switch to `per page` if you want the resolution and can live with the drift.

## Other readers, and what happened to the Kobo tab

**Removed.** This app is for the Sticky now, so the Kobo tab and the free-size
*Other reader* are gone from the GUI. What they did is not lost — the engine
keeps every sink and the CLI keeps every flag:

```
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -W 1072 -H 1448 ^
    -f cbz -q 85 --grey --mode page
```

Two things that work stays worth knowing, because both were measured here:

- **A Kobo needs no converter to open anything** — every current model reads
  `.cbz`, `.cbr`, `.epub` and `.pdf` natively. What a conversion buys is
  cutting webtoons (a chapter is one enormous image and arrives as a postage
  stamp) and page size (the reader decodes every page at full resolution, so a
  2000×3000 scan is four times the pixels a Clara BW can show).
- **A source narrower than the screen**, the case a 480px Sticky never hits.
  Webtoon slices are usually 720–800px wide, so with *Upscale* off the strip
  stays at its own width. The page height is taken **in proportion to that
  width**, not as the panel's pixel height applied to a smaller picture:
  cutting a 720px strip at 1448px would produce pages the reader letterboxes
  into 58% of the screen. Cut in proportion, the file is **42% smaller** than
  upscaling to the panel width first (Episode 001: 6,980 KB against 12,034 KB)
  with the cuts falling in exactly the same places, 103 pages either way.

**Pages come out greyscale** whatever the target. Each page is converted to
grey before it is cut, trimmed or measured — that is how the gutter search and
the margin trim work — so there is no colour left to keep. With `--grey` they
are written as single-channel JPEGs, about 3% smaller than the same grey
pixels in three identical channels.

## What was removed, and why

The app used to do three other jobs. All three are gone, and the reasoning is
the same each time: this is a converter for one device.

| removed | what it did | why |
| --- | --- | --- |
| **Library tab** | regrouped a loose library into volume `.cbz` files, copying every page byte for byte | filing, not converting — it rendered nothing the Sticky reads |
| **Kobo tab** | panel-sized greyscale `.cbz` for five Kobo models | a different device |
| **Other reader** | free page size and a choice of `.cbz` / `.pdf` / loose images | a different device |

The engine still has its `.cbz`, `.pdf` and image sinks and the CLI still
reaches them (`-f`, `-W`, `-H`, `--grey`) — they are also what the standing
byte-identity regression runs through. The GUI simply never offers a file the
Sticky cannot open. `--mode library` is gone entirely.

If you want a tidied master library, that is a file-manager job now, or the
`--mode library` of an older copy in `_old/`.

## Epubs, and the pictures inside them

Built against the Toybox converter spec, now stamped **v1.0.0-beta.41** —
re-verified against it clause by clause; every §9 checklist item passes on
files this tool writes, asserted by `tests/tbispec.py`. The full spec lives in
`guides/CONVERTERSPEC-beta41.md`.

**Part of the one Convert flow.** What happens here is picture preparation for
the panel — the same kind of work a manga run does, on a different container.
The scan spots epubs by extension, so pointing Convert at a folder of them is
all it takes.

The reader gives every `<img>` in a chapter **its own full page**. Left alone
it prints the image's filename on that page; given a prepared picture it draws
yours. The **Epub** tab produces a device-ready copy of a folder of epubs:

- the book itself, with one `toybox/<resolved entry>.tbi` entry added per image
- `<stem>.cover.tbi`, the cover sidecar

**Nothing inside `<body>` is edited.** The reading position is stored as a
count of visible codepoints, so inserting or removing a single character would
move every bookmark after it. Adding zip entries moves nothing, and a reader
that has never heard of Toybox ignores an entry the manifest never mentions —
the book still opens anywhere else exactly as it did. Verified by hashing every
original entry before and after: 11 entries unchanged, 4 added.

The artwork path is the **resolved** zip entry, not the `src` attribute:
`<img src="../OEBPS/img/a1.png">` inside `OEBPS/ch1.xhtml` becomes
`toybox/OEBPS/img/a1.tbi`. Only the last extension is replaced, entries are
stored uncompressed so the device can seek straight to the pixels, and
`mimetype` stays first and stored.

Treatment settings — the first two are from the spec's own table:

| setting | when |
| --- | --- |
| Floyd–Steinberg (default) | illustrations, painted art, photographs |
| hard threshold | text-heavy plates — title pages, credits. Dithered small text turns to fuzz |
| stretch contrast | line art, ink, flat character art. Never a photograph, never a cover |
| trim the blank border (default on) | almost always. See below |
| turn a wide picture sideways (default on) | landscape plates |

SVG is skipped and reported: the device has no vector renderer and Pillow will
not read one either.

### Making a picture fill the panel

Two things waste the glass, and both are fixed before the picture is fitted —
so the scale is computed from the art rather than from the frame around it.

**The border a picture ships with.** Illustrations arrive matted: a white
margin, a black bleed, a coloured field. On a 480×800 panel that is dead space.
The border colour is *measured* from the outermost ring rather than assumed, so
a plate bled to black is trimmed the same as one on white — which the manga
*Trim margins* setting cannot do, since it only ever looks for a light scanner
border. Measured on test plates with a 16% margin: the art is drawn **1.3×
bigger**, and a white-bordered plate covers **78% more panel**.

A picture with nothing to trim comes out byte-identical. A picture that is flat
all through, or one where the crop would leave a sliver — a rule, a gradient —
is left alone.

**A picture wider than it is tall.** Fitted upright into a portrait panel a
landscape plate is tiny: a 2.2:1 illustration covers **27%** of the glass.
Turned a quarter it covers **75%** — 2.8×, read by turning the device.
Anticlockwise, the same direction as the manga whole-spread page, so both come
upright when you turn the Sticky the same way.

**Why not split it into halves,** the way the manga tab does with a spread? The
reader draws exactly **one** prepared image where the `<img>` tag sits. There
is no second page to put a half on without editing the text, and editing the
text moves every bookmark in the book. Turning it is what the format allows.
(The `[Title] plates.tbk` companion book that could have shown halves was
removed when the firmware learned to draw art inline — a separate book to flip
through is strictly worse than the picture appearing where the author put it.)

```
--no-art-trim     keep the border
--no-art-turn     leave wide pictures upright
```

### Progressive JPEGs, and why the sidecar is not a preference

The device's JPEG decoder **refuses progressive JPEGs**. Rather than show
nothing, the firmware reads only the DC coefficients — one value per 8×8 block,
which is the picture at **1/8 scale** — and stretches that to fill the panel.
A 1404×2000 cover reaches the glass from a **176×250** decode, stretched 2.7×.
Big shapes survive; the credits under the title do not.

**Most commercial ebook art is progressive** — it is what a web-oriented export
pipeline produces — so this is the common case. The app detects it by walking
the JPEG markers (`FFC2` is progressive) and says so per book:

```
cover is a PROGRESSIVE JPEG, 1404x2000 — on its own the device decodes
176x250 and stretches that 2.7x to draw it. The sidecar is what it will
use instead.
4 of 5 illustration(s) are progressive too — all are prepared, so the
device never has to decode one.
```

Nothing changes in what gets written: the cover sidecar and the prepared
artwork were already unconditional. What changes is that you can see which
books were being quietly ruined. The detector is checked against files whose
nature is known — baseline and progressive at three sizes, plus a PNG, which
must never be called progressive.

## Epubs in a browser

`web/` is the epub half of this app as a static page. Drop a book on it and it
comes back with its `toybox/*.tbi` artwork, with no Python, no install and no
upload — the file never leaves the tab. It is what the Toybox site serves at
its **Slicer** tab; `tools/stage-site.mjs` lays it out the way that site wants
it, and `.github/workflows/publish-slicer-page.yml` copies it there on a tag.

**It produces this app's bytes, and that is tested rather than hoped for.**
`tests/webbooktest.js` converts a book both ways and compares every entry; on
the volume it was built against, all 109 entries of the output epub match,
including all 28 `.tbi`. Getting there meant transcribing Pillow's arithmetic
rather than approximating it — C's integer division truncates toward zero
where `Math.floor` does not, Python's `round()` is round-half-to-even where
`Math.round` is not, and Pillow thresholds at `l > 128` rather than `>= 128`.
Each of those alone moved thousands of pixels, because a dither turns a
one-level difference into a flipped bit.

```bash
cd web && python -m http.server 8000     # then open http://localhost:8000
```

It has to be served; module workers do not run from `file://`.

**Speed, measured on one book of 28 pictures in Chromium.** The desktop app,
on one core, takes 1.6 s. The page takes 3.0 s with one worker and 1.8 s with
two — so per core the JavaScript is about 1.9× slower than Pillow's C, and it
wins only by using cores Python does not. The machine that measured this had
two; an eight-core desktop landing near half a second is a projection, not a
measurement.

**The cover is not trimmed.** The first picture in reading order is left
whole. Everywhere else a flat border is dead space on a 480×800 panel; on a
cover it is the design — the band the title sits in — and trimming it crops
into the art and rescales the whole thing. It is still *fitted*, not cropped
to fill: filling the panel from a 2:3 cover cuts 5% off each side, which was
enough to take the end off the title and the whole illustrator credit on the
book it was measured against. `cover_block()` refuses to crop the shelf
sidecar for the same reason. `tests/covertrimtest.py` builds a book whose
cover and second plate carry the identical border and checks that only the
second one is trimmed.

**The cover sidecar comes out too**, as a second download named
`<book>.cover.tbi`, to be saved beside the book on the card. It is not page
one again: it follows `cover_block()` — fitted, no trim, **no turn**, always
Floyd–Steinberg whatever the page's dither is set to, because the cover spec
names that algorithm and a shelf cover must not lie on its side. It picks the
first picture in reading order rather than `epub_cover_image()`'s fuller rule;
on a normal book the two agree, and `webbooktest.js` prints a note when they
do not.

**What it does not do.** CBZ manga and wallpapers are desktop
only. SVG is skipped and says so, as it is here and on the device. A PNG with
transparency goes through a canvas that may zero the colour of fully
transparent pixels where Pillow keeps it — it has not changed a byte on any
book tested, but it is the one place the two could drift, and CMYK JPEGs are
outside the byte-identity test altogether.

```bash
python tests/webref.py        # reference bytes, from your own Pillow
node tests/webtest.js         # the primitives: resize, dither, trim, turn
node tests/webbooktest.js     # the whole page, in headless Chromium, on a book
```

`SLICER_WEB=/path/to/modules` points either test at a copy of the JavaScript
somewhere else — the staged site layout, or a `sticky-toybox` checkout — so
there is one copy of the code and the test still reaches it.

## Names, and the limit that actually applies

The rule is the **whole absolute path on the card in 127 bytes**, not a short
filename. The app used to cap filenames at 39 characters, from an older
firmware's `char file[40]`, which turned *What Happens Inside the Dungeon
Volume 1* into `What Happens Inside the Volume 1.tbk` for a path that was 52
bytes and perfectly legal. Names are now only sanitised, and the path is
checked instead — with the byte count in the message, because a book over the
limit is left **off the shelf entirely** rather than shown and broken.

An epub's shelf title is its **filename**, not its `<dc:title>`, so epub names
are never shortened. A `.tbk` carries its title in the header, so there the
series stays a folder and the file is just `Volume 1.tbk`.

## Wallpaper

**One picture, one crop.** Press **Open a picture…**, or paste a link and press
**Open link**, and the editor opens on it straight away showing the dithered
480x800 result. Crop it to the panel, adjust, press **Done** — the `.tbi` is
written there and then. No separate Convert press, because the crop *is* the
job and every picture needs one.

Pointing the input at a folder does the same thing, stepping through the
pictures with the arrows; Done writes them all. Convert still works for a
folder you have already edited.

The **Wallpaper** tab works one picture at a time — a wallpaper is one
picture and one crop, and a folder was the wrong unit; you never crop a
folder. **Open a picture…** (or paste a link and **Open link**) drops you
straight into the editor, and **Done writes the file.** A folder path left in
an old settings file still converts; the tab just no longer offers picking
one, and the command line keeps `--mode wallpaper` over a folder for bulk
runs.

The **Wallpaper** tab turns pictures into `.tbi` wallpapers for the Sticky.
Point the input at a folder of pictures (or one file), or paste **one or more
`https://` links** into the *Image link* box — separated by spaces or commas,
each becomes its own `.tbi`, named after the file in the link. Every one comes
out 480×800. Verified byte-identical to the firmware repo's own
`tools/make_tbi.py` across every framing and dither combination.

| Setting | Default | Notes |
| --- | --- | --- |
| Framing | fill the panel | Crops the overflow. A letterboxed photo on 1-bit e-paper reads as a mistake — but **fit** keeps the whole picture, for posters and line art where the edges carry something. |
| Make | `.tbi` wallpaper | or **`.bmp` sleep art** — greyscale, dithered on the device to four-level grey for the lock screen |
| Dithering | photo dither | `.tbi` only. Floyd–Steinberg, or the **serpentine** variant — same tone, 29× less directional banding, which shows most in what a wallpaper is made of: big smooth areas of sky, skin and paper. **Hard threshold** is cleaner for flat line art and logos. |

A link that fails — 404, a dead host, or a page that isn't an image — is
reported and skipped; the rest of the batch still converts.

### The editor

**Adjust → Open the editor…** crops, straightens and corrects a picture before
it becomes a wallpaper. The same window opens from **Edit…** beside the cover
field, because a cover is the same problem: 480×800, one bit.

Left is the source with a crop box you drag — locked to 480×800 so nothing
comes out squashed, unlockable if you want it. Right is the picture **as the
panel will actually render it**, dithered, redrawn as you move a slider. That
matters: a preview that isn't dithered is a preview of the wrong thing, because
two levels is where the tone actually ends up. **See it 1:1** opens the true
480×800 pixels for judging the dither pattern; the small preview is for judging
tone.

With **`.bmp` sleep art** selected the editor changes register: the Dithering
box greys out and the preview shows **four-level Atkinson grey — the device's
own algorithm**, because for that route the PC hands over greyscale and the
DEVICE dithers. A live dither picker there would be a control that does
nothing, and a 1-bit preview would be a preview of a file nobody writes. The
readout swaps to the clipping figures alone, since "% inked" has no meaning in
four grey levels.

| Control | What it does |
| --- | --- |
| Rotate / Straighten | Quarter turns, plus a fine tilt. Straightening keeps the frame rather than growing it and handing back four white corners — crop in to hide the wedges. |
| Auto-levels | Stretches the histogram to full black-to-white. Usually the right first move; it clips a deliberate 0.5% at each end. |
| Brightness | Lifts everything, whites included. |
| Contrast | Widens the gap. Past about 2.0 it starts flattening detail to solid black and solid white. |
| Gamma | Midtones only. **This is the one that rescues a dark photo** — it lifts the middle and clips nothing at either end. |
| Sharpen | Unsharp, applied *after* the downscale. Sharpening a 4000px photo and then throwing away 94% of its pixels does almost nothing. |

Under the preview: `57% inked · 0.0% crushed to black, 3.8% blown to white`.
**Read the clipping figures, not the ink one.** Floyd–Steinberg preserves mean
brightness, so ink coverage barely moves however hard you push contrast —
measured on a dimmed page, contrast 1.6 moved it 0.7 of a point. What moves is
how much of the picture has been flattened to an end and can't come back.
`Settings guide.pdf` shows all four side by side with the numbers.

**Two scopes.** *This picture* keeps its own edit, crop included, filed against
its path. *Every picture* is tone only — no crop, since a crop box means
nothing across different pictures — and applies to everything that hasn't got
its own edit. The arrows step through the folder, saving as you go.

An edited picture is **never skipped as already-there**. The `.tbi` on disk was
made from whatever the settings were last time and there's no way to tell from
it whether that included your edit, so keeping it would silently ignore the
change you just made. Edits survive restarts, in the same settings file as
everything else; per-picture entries whose file has gone are dropped, and the
400 most recent are kept.

From the command line the tone controls are `--auto-levels`, `--brightness`,
`--contrast`, `--gamma`, `--sharpen` and `--rotate`. There's no crop flag —
there's no sane way to type one. Outside `--mode wallpaper` these apply to the
`--cover` image only, and say so if you use them without one.

**A `.tbi` is 1-bit and cannot be anything else** — the header is eight bytes,
`TBI1`, width, height, with no depth field, and the picker takes only files of
exactly 48,008 bytes.

**Grey exists now, by a different door.** As of **beta.41** the device reads
plain uncompressed **BMP** from the card (`/sleep.bmp`, or a random one from
`/.sleep/` or `/sleep/`), scales it onto white, **Atkinson-dithers it to four
levels itself**, paints it with no footer at power-off, and keeps it internally
as `/lockimg.g2` (`TBG1` + 480 + 800 + 96,000 = 96,008 bytes, in LittleFS).

So the **Make** control on the Wallpaper tab has two settings:

| | writes | dithered by |
| --- | --- | --- |
| **`.tbi` wallpaper** | 48,008 bytes, 1-bit | this tool |
| **`.bmp` sleep art** | greyscale 480×800, uncompressed | **the device**, to four-level grey |

The BMP route is the one place in this whole tool where the right thing to do
is *not* dither. Frame it, tone it, hand over the greyscale — dithering a
dithered picture is mud. The dither control greys out to say so, and **Test**
shows the picture through the device's own Atkinson-to-four-levels, because a
preview of the greyscale would be a preview of something nobody ever sees.
480×800 is what we write because the spec calls it preferred: at that size the
device's box-average is a no-op and its dither is the only thing that touches
the pixels.

A `.bmp` also works as an ordinary wallpaper — the device dithers that one to
1-bit into `/wallimg.tbi`. Grey is only ever the lock screen, because grey is a
3-second full waveform, affordable only on the way to sleep.

**`/lockimg.g2` is written by the firmware, not by us.** `CONVERTER-SPEC.md`
§8 lists the other files the device owns and a converter must never create:
`/.toybox/covers/`, `/.toybox/marks/`, and `/.crosspoint/*/cover.bmp`.
`tbispec.py` asserts this tool writes none of them.

`tbispec.py` asserts every row of that spec against what this tool writes:
48,008 bytes, `TBI1` as u32 LE `0x31494254`, 480×800 as u16 LE, 60 bytes per
row, **MSB first**, **1 = white**, row-major — for wallpapers, covers, sidecars
and epub artwork alike, at every dither setting. It checks the BMP route too:
`BM`, uncompressed `BI_RGB`, a depth the device's parser lists, 480×800 inside
its 4096 limit, and that we hand over 256 levels rather than 4.

**Names are capped in bytes, not characters.** The picker copies into a
40-byte array and shows 39. A Japanese title is three bytes a character, so a
"39 characters" rule would hand the device a 117-byte name to cut itself —
possibly through a character. Counted properly, a CJK name is capped at 13
characters: short, but whole.

**Draw cost is visible now.** The hub draws a wallpaper by skipping runs of
`0xFF`, so what costs time is the bytes that are *not* solid white. The log and
the Test view both report it, because dithering changes it enormously —
measured on real pages:

| | dithered | hard threshold |
| --- | --- | --- |
| painted cover | 15% skippable | 52% |
| screentone page | 20% | 49% |
| line art page | 82% | 92% |

A dithered photograph is roughly 3.5× the draw work of the same picture
thresholded. Worth knowing before you fill a card with them.

*(A CrossPoint `.pxc` sleep image is a different format with **inverted** grey
levels — never reuse one as a `.tbi`.)*

Output format, volumes and the TBK settings don't apply here — a wallpaper is
always a 48,008-byte file. Copy the results to the card's **root or a
`/wallpapers` folder**, then pick one on the device under settings.

**Size is the whole contract.** `listTbi` skips any file that isn't exactly
48,008 bytes, on the reasoning that "a name that can only fail when tapped is
worse than no name" — so a malformed wallpaper doesn't error, it simply never
appears. Filenames are capped at 39 characters for the same reason books are.

## Inspect

The **Inspect** tab opens a finished `.tbk` or `.tbi` and checks it the way the
device would — the same header parse, the same tolerances, the same reasons a
file gets refused or silently hidden. It answers "will the Sticky take this"
without a Sticky.

It shows the title, geometry, bit depth, reading direction, page count, whether
there's a cover, and every check with a PASS or FAIL. A truncated file is caught
by the size check and again when a short page fails to decode.

**View pages…** opens a viewer: arrow keys or the buttons to move, the cover if
there is one, Fit or 1:1, and Save PNG for anything you want to look at
elsewhere. Pages are decoded one at a time, so opening a 23 MB volume is
instant.

Page viewing needs Pillow's `ImageTk`, which ships with the standard Windows
Pillow. If it is missing the checks still work and `tbk_proof.py` will render
pages to a PDF instead.

## Volumes

By default you get one output file per chapter. Tick **Group chapters into
volumes** to bundle several chapters into one file instead — fewer files to
sideload, and a reader that opens where you left off across a whole arc.

```
What Happens Inside the Dungeon/
    Volume 1.cbz
        Chapter 001/  001.jpg  002.jpg  …
        Chapter 002/  001.jpg  …
    Volume 2.cbz
        …
```

Output is always `<series>/<volume>`. The series is a folder, which is how a
reader groups a library — and it takes the series name out of the filename, so
the device's 39-character limit stops being a constraint: `Volume 1.tbk` is
twelve characters however long the series is. The header title still carries
the series in full (`What Happens Inside the Dungeon Volume 1`), because a flat
book list has nothing else to tell two series' Volume 1 apart.

Without volume grouping the same applies, one level shallower:
`<series>/Chapter 001.tbk`.

The folders inside are what most readers show as chapter bookmarks, so you
can still jump chapter to chapter. PDF output gets a real PDF outline with
one entry per chapter instead of folders.

Two ways to decide where a volume ends:

| Mode | Meaning |
| --- | --- |
| Every N chapters | fixed size, e.g. 10 — simple and predictable |
| Chapter ranges | `1-12, 13-25, 26-` — for real published volume boundaries. An open end takes everything left. |
| Volume starts | `1, 13, 26` — the same thing with a third of the typing: just each volume's **first** chapter. Two or more bare numbers with no dash anywhere; each volume runs to just before the next start, the last to the end. For a 200-chapter series this is the form you want. A *single* bare number still means a one-chapter volume, and any dash switches back to full range mode. |

Details worth knowing:

- **A chapter is never split across two volumes.** Slicing is unchanged —
  pages come out byte-for-byte identical to per-chapter output.
- **Series name** fills itself in from the input folder name and is editable.
- **Volume and chapter numbers are padded only as far as needed**, so a
  9-volume series really does read `Volume 1`, not `Volume 01`.
- **Chapters with no number in the name** (`Prologue`, `Side Story`) are
  numbered by reading order instead, and keep their title:
  `001 Prologue/`, `002 Side Story/`. In that case chapter ranges count
  positions rather than names. Unnumbered chapters are ordered alphabetically,
  so if reading order matters, put numbers in the filenames.
- **Memory is still flat.** A 485-page volume peaks at the same ~84MB as a
  single chapter, PDF included.
- Volume mode assumes the input folder is **one series**.

## Notes

- **Search window** is the setting that matters most. If a series still cuts
  through art, raise it. If pages come out too short and inconsistent, lower it.
- **Trim blank gaps** shortens dead space between panels. Art and caption
  text are never touched. It makes reading denser but compresses the pauses
  the artist intended — a taste call.
- **Chapter grouping** is normally best left on `auto`: it uses `.cbz` files
  when it finds them, otherwise subfolders, otherwise the folder itself.
- Only for **vertical-scroll** comics. Conventional page-per-image manga is
  already page-shaped and should not be run through this.
- Memory stays flat regardless of chapter length — a chapter is never loaded
  whole. A 100,000px strip peaks around 220MB.

## Command line

The GUI opens when you double-click. For batch runs:

```
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -W 480 -H 800 ^
    -f cbz --tolerance 35 --trim --max-blank 60
```

With volumes:

```
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -W 480 -H 800 ^
    -f cbz --tolerance 35 --volumes count --per-volume 10 ^
    --series "What Happens Inside the Dungeon"

python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -W 480 -H 800 ^
    -f cbz --volumes ranges --volume-ranges "1, 13, 26"
```

For the Sticky — same as above with `-f tbk`:

```
python toybox_slicer.py "D:\Manga\Series" -o "D:\Out" -W 480 -H 800 ^
    -f tbk --bpp 2 --tolerance 35 --volumes count --per-volume 10 ^
    --series "What Happens Inside the Dungeon"
```

`python toybox_slicer.py --help` lists every option.
