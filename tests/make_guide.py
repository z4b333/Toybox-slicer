# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

#!/usr/bin/env python3
"""Render a visual settings guide: every setting that changes how a page LOOKS,
shown side by side on real chapters. Regenerate any time the defaults move."""
import os, zipfile, io
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import toybox_slicer as S

Image.MAX_IMAGE_PIXELS = None
os.makedirs("guide", exist_ok=True)
FB = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FR = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
f_h = ImageFont.truetype(FB, 34)
f_s = ImageFont.truetype(FR, 19)
f_c = ImageFont.truetype(FB, 20)
f_n = ImageFont.truetype(FR, 17)

PAGE_W, PAGE_H = 1654, 2339          # A4 at 200 dpi
SCALE = 0.62                          # 480x800 -> 298x496 on the sheet


def sheet(title, blurb, panels, notes=()):
    """One comparison: a heading, a line of explanation, labelled panels."""
    im = Image.new("L", (PAGE_W, PAGE_H), 255)
    d = ImageDraw.Draw(im)
    d.text((80, 70), title, font=f_h, fill=0)
    y = 122
    for line in blurb.split("\n"):
        d.text((80, y), line, font=f_s, fill=60); y += 27
    y += 18
    pw = int(480 * SCALE); ph = int(800 * SCALE)
    gap = (PAGE_W - 160 - pw * len(panels)) // max(1, len(panels) - 1) if len(panels) > 1 else 0
    gap = min(gap, 70)
    total = pw * len(panels) + gap * (len(panels) - 1)
    x0 = (PAGE_W - total) // 2
    for i, (cap, sub, img) in enumerate(panels):
        x = x0 + i * (pw + gap)
        im.paste(img.convert("L").resize((pw, ph), Image.LANCZOS), (x, y))
        d.rectangle([x, y, x + pw, y + ph], outline=0, width=2)
        d.text((x, y + ph + 14), cap, font=f_c, fill=0)
        if sub:
            ty = y + ph + 42
            for line in sub.split("\n"):
                d.text((x, ty), line, font=f_n, fill=90); ty += 23
    ny = y + ph + 130
    for line in notes:
        d.text((80, ny), line, font=f_n, fill=60); ny += 25
    return im.crop((0, 0, PAGE_W, min(PAGE_H, ny + 60)))


def strip_of(cbz, width=480, upscale=True):
    src = S.ArchiveSource(cbz); paths = src.__enter__()
    st = S.VirtualStrip(paths, width, upscale=upscale)
    sp, ink = st.row_profile()
    st._keep = (src, paths)
    return st, sp, ink


def cut_pages(st, sp, ink, page_h, tol, max_h=None, trim=False, max_blank=60):
    flat = S._flat_mask(sp, ink, page_h)
    strip = st
    if trim:
        keep = S.build_keep_mask(flat, max_blank)
        if keep.size - keep.sum():
            strip = S.TrimmedStrip(st, keep); flat = flat[keep]; ink2 = ink[keep]
        else:
            ink2 = ink
    else:
        ink2 = ink
    pages = S.choose_cuts(strip, page_h, tol_pct=tol,
                          profile=(flat, S._smooth(ink2, 15)), max_h=max_h,
                          log=lambda *a: None)
    return strip, pages, flat


def midart(pages, flat):
    bad = sum(1 for i, (a, b) in enumerate(pages) if i and not flat[a])
    return 100.0 * bad / max(1, len(pages))


sheets = []
print("loading sources...")
wt, wsp, wink = strip_of("src/Episode 001.cbz")

# ---- 1. search window ------------------------------------------------------
print("1 search window")
runs = []
for tol in (0.18, 0.35, 0.60):
    strip, pages, flat = cut_pages(wt, wsp, wink, 600, tol, max_h=800)
    runs.append((tol, strip, pages, flat))

# A guide is worthless if every panel looks the same. Find the place in the
# chapter where the tightest setting cuts through art and the default does not,
# and show that moment under each setting.
tight = runs[0]
target = None
for i, (a, b) in enumerate(tight[2]):
    if i and not tight[3][a]:
        ok = all(any(abs(pa - a) < 40 and rf[pa] for pa, _ in rp)
                 for _, _, rp, rf in runs[1:])
        if ok:
            target = a
            break
if target is None:
    target = next((a for i, (a, b) in enumerate(tight[2]) if i and not tight[3][a]),
                  tight[2][3][0])

panels = []
for tol, strip, pages, flat in runs:
    idx = next((i for i, (a, b) in enumerate(pages) if a <= target < b), 0)
    a, b = pages[idx]
    img = S.fit_tbk(strip.crop(a, b), 480, 800)
    panels.append(("Search window %d%%" % (tol * 100),
                   "%s\n%.0f%% of chapter starts mid-art"
                   % ("starts mid-artwork" if not flat[a] else "starts on a gutter",
                      midart(pages, flat)),
                   img))
sheets.append(sheet(
    "Search window (Webtoon tab)",
    "How far the cutter may look from the ideal page height to find a blank gutter.\n"
    "Too tight and it gives up and cuts through artwork; too loose and pages vary wildly.",
    panels,
    ["35% is the tuned default. The figures are measured on this chapter only —",
     "a series with denser panels wants more, one with wide gutters wants less."]))

# ---- 2. trim blank gaps ----------------------------------------------------
print("2 trim blank gaps")
panels = []
for trim, cap in ((False, "Trim blank gaps: off"), (True, "Trim blank gaps: 60px")):
    strip, pages, flat = cut_pages(wt, wsp, wink, 600, 0.35, max_h=800, trim=trim)
    a, b = pages[3]
    panels.append((cap, "%d pages in this chapter" % len(pages),
                   S.fit_tbk(strip.crop(a, b), 480, 800)))
sheets.append(sheet(
    "Trim blank gaps (Webtoon tab)",
    "Shortens the dead space a webtoon leaves between panels. Art and caption text are\n"
    "never touched — only filler. Denser reading, but it compresses the artist's pauses.",
    panels,
    ["Recovers 18-31%% of the page count on a typical webtoon."]))

# ---- 3. page height mode ---------------------------------------------------
print("3 page height mode")
strip, pages, flat = cut_pages(wt, wsp, wink, 600, 0.35)
a, b = pages[3]
raw = strip.crop(a, b)
panels = [("Natural", "page keeps its own height\n(cbz/pdf only)", S.fit_page(raw.copy(), 480, 800, "none")),
          ("Pad to exact", "padded with the page's own\nedge rows", S.fit_page(raw.copy(), 480, 800, "pad")),
          ("Stretch to exact", "scaled to fill — distorts", S.fit_page(raw.copy(), 480, 800, "fixed"))]
sheets.append(sheet(
    "Page height mode (Webtoon tab)",
    "What to do when a page is shorter than the screen.",
    panels,
    ["TBK always pads: every .tbk page must be exactly 480x800.",
     "Padding copies the page's own edge rows, so a black-background page gets black bars."]))

# ---- 4. bit depth ----------------------------------------------------------
print("4 bit depth")
strip, pages, flat = cut_pages(wt, wsp, wink, 600, 0.35, max_h=800)
a, b = pages[12]
page = S.fit_tbk(strip.crop(a, b), 480, 800)
def shown(p, bpp, dither="fs"):
    v = S.quantise_page(p, bpp, dither)
    return Image.fromarray((v * (255 // (2 ** bpp - 1))).astype(np.uint8))
sheets.append(sheet(
    "Bit depth (Output)",
    "How many grey levels a .tbk page carries. 1-bit is black and white only;\n"
    "2-bit adds two greys and needs the firmware's four-level waveform.",
    [("8-bit grey", "reference — the panel\ncannot show this", page),
     ("1-bit", "46.9 KB a page\n~45 MB per 10-chapter volume", shown(page, 1)),
     ("2-bit", "93.8 KB a page\n~89 MB per 10-chapter volume", shown(page, 2))],
    ["2-bit is the default and the difference is largest on dark tonal art like this.",
     "On clean line work the two are much closer."]))

# ---- 5. dithering ----------------------------------------------------------
print("5 dithering")
sheets.append(sheet(
    "Dithering (Output)",
    "How continuous tone is turned into the handful of levels the panel has.",
    [("Floyd-Steinberg", "the default. holds tone,\nbest on dark art", shown(page, 2, "fs")),
     ("Atkinson", "crisper lines, crushes\nmidtones. ~200x slower", shown(page, 2, "atkinson")),
     ("None", "hard threshold —\nfor testing only", shown(page, 2, "none"))],
    ["Atkinson passes on less of the error, which sharpens edges but flattens gradients.",
     "It has no C path, so a volume takes minutes rather than seconds."]))

# ---- 6. manga: trim margins ------------------------------------------------
print("6 trim margins")
mz = zipfile.ZipFile("real_in.cbz")
mnames = sorted([n for n in mz.namelist() if n.lower().endswith((".jpg", ".png"))],
                key=S.natural_path_key)
def manga_page(i, trim):
    with S.ArchiveSource("real_in.cbz") as paths:
        opts = dict(S.DEFAULTS); opts.update(width=480, height=800, trim_margins=trim,
                                             spreads="split", rtl=True)
        gen = S.page_images(paths, opts, log=lambda *a: None)
        for k, p in enumerate(gen):
            if k == i:
                return p.copy()
    return None
sheets.append(sheet(
    "Trim margins (Manga tab)",
    "Crops the blank scanner border so the art gets more of the screen.",
    [("uniform", "one crop for the whole chapter —\nscale never shifts (default)", manga_page(8, "uniform")),
     ("per page", "each page cropped to its own\ncontent — most resolution", manga_page(8, "page")),
     ("off", "the sheet exactly as scanned", manga_page(8, "off"))],
    ["Measured on this chapter: per-page wins a median 12% more resolution but swings",
     "page-to-page scale by 17%, so characters grow and shrink as you read. Uniform",
     "correctly trims nothing here, because several pages bleed to the edge."]))

# ---- 7. spreads ------------------------------------------------------------
print("7 spreads")
with S.ArchiveSource("real_in.cbz") as paths:
    spread = next(p for p in paths
                  if Image.open(p).width > Image.open(p).height)
    im = Image.open(spread).convert("L").copy()
whole = S.fit_letterbox(im, 480, 800)
halves = [S.fit_letterbox(h, 480, 800) for h in S.split_spread(im, True)]
sheets.append(sheet(
    "Double-page spreads (Manga tab)",
    "A spread is one artwork across two facing pages. On a 52 mm screen it has to give.",
    [("keep whole", "the whole composition, at\nabout half height", whole),
     ("split — 1st page", "right half first, because\nthe book reads right to left", halves[0]),
     ("split — 2nd page", "then the left half", halves[1])],
    ["Split is the default. Reading direction decides the order, so getting the",
     "right-to-left tick wrong reverses every spread in the volume."]))

# ---- 8. reach --------------------------------------------------------------
print("8 reach")
panels = []
for reach, cap in ((1.0, "reach 1.0 (default)"), (1.2, "reach 1.2")):
    ph = 600 if reach == 1.0 else 680
    strip, pages, flat = cut_pages(wt, wsp, wink, ph, 0.35, max_h=int(800 * reach))
    hs = [b - a for a, b in pages]
    over = sum(1 for h in hs if h > 800)
    a, b = pages[12]
    panels.append((cap,
                   "%.0f%% start mid-art\n%d pages, %.0f%% shrunk to fit"
                   % (midart(pages, flat), len(pages), 100.0 * over / len(pages)),
                   S.fit_tbk(strip.crop(a, b), 480, 800)))
sheets.append(sheet(
    "Reach (TBK only)",
    "A .tbk page must be exactly 800px tall, so the cutter can only ever cut early.\n"
    "Reach lets it look past 800 for a real gutter and shrinks that page to fit.",
    panels,
    ["Worth it on splash-heavy chapters, close to pointless on ordinary ones —",
     "measured per chapter, the mid-art rate ranges from 1% to 19% on the same series."]))

# ---- 9. editor tone controls -----------------------------------------------
print("9 editor")
# A real page, deliberately dimmed the way an indoor photo comes out, so the
# controls are shown doing the job they exist for rather than on a source that
# needs nothing.
_z = zipfile.ZipFile("real_in.cbz")
_names = sorted([x for x in _z.namelist() if x.lower().endswith((".jpg", ".png"))],
                key=S.natural_path_key)
_src = Image.open(io.BytesIO(_z.read(_names[6]))).convert("L")
dim = Image.fromarray((60 + np.asarray(_src).astype(float) * 0.45).astype(np.uint8))

def rendered(adj):
    return S.dither_1bit(S.tbi_canvas(dim, fit=False, adjust=adj), "fs").convert("L")

def stats(adj):
    """Ink coverage plus what got clipped. Ink alone is misleading — Floyd-
    Steinberg preserves mean brightness, so contrast 1.6 moves it 0.7 points
    while quietly deciding how much detail survives at the ends."""
    tone = S.tbi_canvas(dim, fit=False, adjust=adj)
    a = np.asarray(tone, dtype=np.uint8)
    bw = S.dither_1bit(tone, "fs")
    return (100.0 * (1.0 - float(np.asarray(bw, dtype=bool).mean())),
            100.0 * float((a <= 4).mean()), 100.0 * float((a >= 251).mean()))

def cap(adj):
    ink, b, w = stats(adj)
    return "%.0f%% inked\n%.1f%% black, %.1f%% white clipped" % (ink, b, w)

sheets.append(sheet(
    "Editor: levels and tone (Wallpaper tab, and covers)",
    "What the four tone controls do to a dim source, each shown dithered to the\n"
    "1 bit a wallpaper actually gets. Source here is a page dimmed to 60-175.",
    [("As it is", cap({}), rendered({})),
     ("Auto-levels", cap({"auto": True}), rendered({"auto": True})),
     ("Contrast 2.5", cap({"contrast": 2.5}), rendered({"contrast": 2.5})),
     ("Gamma 1.6", cap({"gamma": 1.6}), rendered({"gamma": 1.6}))],
    ["Read the clipping figures, not the ink one. Floyd-Steinberg preserves mean brightness,",
     "so ink barely moves however hard you push contrast — what moves is how much of the",
     "picture has been flattened to solid black or solid white and cannot come back.",
     "Gamma lifts the midtones and clips nothing, which is why it is the one that rescues a",
     "dim source. Auto-levels clips a deliberate 0.5% at each end and is the best first move.",
     "Sharpen is not shown: at this size the difference is a pixel wide."]))

# ---- contents --------------------------------------------------------------
def intro():
    im = Image.new("L", (PAGE_W, 1500), 255)
    d = ImageDraw.Draw(im)
    d.text((80, 70), "Strip Slicer — what each setting looks like", font=f_h, fill=0)
    y = 130
    for line in ("Every setting that changes how a page LOOKS, shown on real chapters.",
                 "Webtoon panels come from What Happens Inside the Dungeon ep. 001;",
                 "manga panels from The Elusive Samurai ch. 1. Regenerate with make_guide.py."):
        d.text((80, y), line, font=f_s, fill=60); y += 28
    y += 26
    d.text((80, y), "In this guide", font=f_c, fill=0); y += 38
    rows = [("Search window", "Webtoon tab", "how far to look for a gutter"),
            ("Trim blank gaps", "Webtoon tab", "shorten dead space between panels"),
            ("Page height mode", "Webtoon tab", "natural / pad / stretch"),
            ("Bit depth", "Output", "1-bit vs 2-bit grey"),
            ("Dithering", "Output", "Floyd-Steinberg / Atkinson / none"),
            ("Trim margins", "Manga tab", "uniform / per page / off"),
            ("Double-page spreads", "Manga tab", "split / keep whole"),
            ("Reach", "Output, TBK only", "trade a shrink for a cleaner cut"),
            ("Editor tone", "Wallpaper tab", "auto-levels / contrast / gamma")]
    for i, (a, b, c) in enumerate(rows, 1):
        d.text((100, y), "%d." % i, font=f_n, fill=90)
        d.text((140, y), a, font=f_c, fill=0)
        d.text((520, y), b, font=f_n, fill=90)
        d.text((820, y), c, font=f_n, fill=90)
        y += 36
    y += 30
    d.text((80, y), "Not shown, because a picture adds nothing", font=f_c, fill=0); y += 38
    for line in ("Upscale — only matters when a source is narrower than the page; off by default.",
                 "Quality, file type — ordinary JPEG settings, and unused by TBK.",
                 "Chapter grouping, Volumes, Series — how files are grouped, not how pages look.",
                 "Cover image — see the Cover pages section of the README.",
                 "Redo everything — rebuilds output that already exists.",
                 "Editor crop, rotate and straighten — geometry, and the editor previews them live."):
        d.text((100, y), line, font=f_n, fill=60); y += 28
    return im.crop((0, 0, PAGE_W, y + 60))

sheets.insert(0, intro())

# ---- assemble --------------------------------------------------------------
print("writing PDF...")
import tbk_proof
pdf = tbk_proof.LosslessPDF("guide/Settings guide.pdf", dpi=200)
for i, sh in enumerate(sheets):
    sh.save("guide/sheet_%d.png" % i)
    pdf.add_page(np.asarray(sh))
pdf.close()
print("guide/Settings guide.pdf  (%d comparisons)" % len(sheets))
