"""Press Convert.

The old harness only proved the window could be BUILT. It never clicked
anything, which is exactly how an UnboundLocalError in the Convert handler
shipped: tkinter prints the traceback to a console nobody is looking at and the
button appears to do nothing. This one drives the button on every tab and
asserts that work actually came out.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import sys, types, json, os, shutil, time, glob

class W:
    def __init__(self, *a, **k):
        self.kw = dict(k)
    def config(self, **k): self.kw.update(k)
    configure = config
    def __getattr__(self, name):
        def f(*a, **k): return W()
        return f

BUTTONS = []
LABELS = []

class Button(W):
    def __init__(self, *a, **k):
        W.__init__(self, *a, **k)
        BUTTONS.append(self)

class Label(W):
    def __init__(self, *a, **k):
        W.__init__(self, *a, **k)
        LABELS.append(self)

class Var:
    def __init__(self, value=None, **k):
        self._v = self._default if value is None else value
        self._cbs = []
    def get(self): return self._v
    def set(self, v):
        self._v = v
        for cb in list(self._cbs): cb()
    def trace_add(self, m, cb): self._cbs.append(lambda *a: cb())

class StringVar(Var): _default = ""
class BooleanVar(Var): _default = False
class IntVar(Var): _default = 0

LOG = []

class Text(W):
    def delete(self, *a): pass
    def insert(self, *a):
        if len(a) > 1 and isinstance(a[1], str): LOG.append(a[1])
    def see(self, *a): pass

AFTERS = []

class Root(W):
    def __init__(self, *a, **k): self._geo = "780x620+0+0"
    def after(self, ms, fn=None):
        if fn: AFTERS.append(fn)      # queued, not fired — no recursion
        return len(AFTERS)
    def after_cancel(self, i): pass
    def update_idletasks(self): pass
    def protocol(self, n, f): self._onclose = f
    def geometry(self, g=None):
        if g is None: return self._geo
        self._geo = g
    def mainloop(self): raise SystemExit("built")

TAB = {"i": 0}

class Notebook(W):
    def __init__(self, *a, **k):
        W.__init__(self, *a, **k)
        self.tabs = []
    def add(self, child, **k): self.tabs.append(k.get("text", ""))
    def select(self): return TAB["i"]
    def index(self, x): return TAB["i"]
    def bind(self, ev, fn): self.on = fn

tk = types.ModuleType("tkinter")
tk.Tk = Root; tk.Toplevel = Root; tk.Text = Text; tk.Canvas = W
tk.StringVar = StringVar; tk.BooleanVar = BooleanVar; tk.IntVar = IntVar
ttk = types.ModuleType("tkinter.ttk")
for n in ("Frame", "Entry", "Separator", "Checkbutton", "Scale",
          "Radiobutton", "Combobox", "Spinbox", "LabelFrame", "Progressbar",
          "Scrollbar"):
    setattr(ttk, n, W)
ttk.Button = Button
ttk.Label = Label
ttk.Notebook = Notebook
fd = types.ModuleType("tkinter.filedialog")
fd.askdirectory = fd.askopenfilename = lambda **k: ""
mb = types.ModuleType("tkinter.messagebox")
SAID = []
mb.showinfo = lambda *a, **k: SAID.append(("info", a[1]))
mb.showerror = lambda *a, **k: SAID.append(("error", a[1]))
mb.askyesno = lambda *a, **k: (SAID.append(("ask", a[1])), True)[1]
tk.ttk = ttk; tk.filedialog = fd; tk.messagebox = mb
sys.modules["tkinter"] = tk; sys.modules["tkinter.ttk"] = ttk
sys.modules["tkinter.filedialog"] = fd; sys.modules["tkinter.messagebox"] = mb

import toybox_slicer as S

SETTINGS = S.settings_path()
BACKUP = SETTINGS + ".convtest-backup"


def run_tab(tab, settings, outdir, expect_glob, label):
    if os.path.isdir(outdir):
        shutil.rmtree(outdir)
    TAB["i"] = tab
    BUTTONS[:] = []
    SAID[:] = []
    AFTERS[:] = []
    LOG[:] = []
    LABELS[:] = []
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(settings, f)
    try:
        S.launch_gui()
    except SystemExit:
        pass
    convert = [b for b in BUTTONS if b.kw.get("text") == "Convert"]
    assert convert, "no Convert button was built"
    cmd = convert[0].kw.get("command")
    assert cmd, "the Convert button has no command bound"
    cmd()                                     # <- the click
    errs = [m for kind, m in SAID if kind == "error"]
    if errs:
        print("  %-22s REFUSED: %s" % (label, errs[0].replace("\n", " ")[:70]))
        return False
    beats = []
    for _ in range(1200):                     # up to 120s
        # Drive the main loop the way Tk would: run whatever was scheduled.
        due, AFTERS[:] = list(AFTERS), []
        for fn in due:
            try:
                fn()
            except Exception:
                pass
        for lb in LABELS:
            t = lb.kw.get("text") or ""
            if "·" in t and any(c in t for c in "|/-\\"):
                if not beats or beats[-1] != t:
                    beats.append(t)
        if glob.glob(expect_glob, recursive=True):
            break
        time.sleep(0.1)
    if beats:
        print("    heartbeat said:")
        for t in beats[:4] + (["      ..."] if len(beats) > 6 else []) + beats[-2:]:
            print("      %s" % t)
    else:
        print("    NO HEARTBEAT SEEN")
    got = sorted(glob.glob(expect_glob, recursive=True))
    ok = bool(got)
    print("  %-22s %s  (%d file(s), first: %s)"
          % (label, "WORKS" if ok else "NOTHING CAME OUT", len(got),
             os.path.basename(got[0]) if got else "-"))
    if not ok:
        print("    log said:", " | ".join(x.strip() for x in LOG if x.strip())[:400])
    return ok


# Two tabs: Convert(0) and Wallpaper(1). The Convert tab is one flow, with
# the source auto-detected or forced, so the cases below drive every pipeline
# THROUGH that one tab, which is exactly what shipped. The Library tab was
# removed with the rest of the non-converting jobs.

# There is no device picker any more: this tool writes 480x800 .tbk and
# nothing else, so every Convert case below comes out .tbk. What still
# varies is the SOURCE, and that is what these cases exercise.
AUTO = "auto — let the scan decide"


def conv(**kw):
    d = {"cv.in": "src", "cv.out": "convout",
         "cv.src": "webtoon — long strip",
         "cv.w": "480", "cv.h": "800", "cv.fmt": "tbk", "cv.ext": "jpg",
         "cv.q": 90, "cv.group": "auto", "cv.redo": True,
         "cv.vol_on": False, "cv.vol_mode": "count", "cv.per_vol": 10,
         "cv.ranges": "", "cv.series": "", "cv.cover": "", "cv.cover_page": 1,
         "cv.cover_dir": "", "cv.sidecar": True,
         "cv.bpp": "2-bit (4 levels)", "cv.dither": "Floyd\u2013Steinberg",
         "cv.smart": True, "cv.tol": 35, "cv.fit": "none",
         "cv.upscale": False, "cv.trim": False, "cv.blank": 60,
         "cv.mtrim": "uniform \u2014 same crop on every page",
         "cv.spread": "split into two pages", "cv.sp_over": 6,
         "cv.sp_turn": False, "cv.rtl": False,
         "cv.art_stretch": False, "cv.art_trim": True, "cv.art_turn": True,
         "cv.art_dither": "photo dither (Floyd\u2013Steinberg)",
         "wp.in": "edtest/in", "wp.out": "convout_wallf", "wp.url": "",
         "wp.redo": True,
         "wp.wfmt": ".tbi wallpaper \u2014 1-bit, dithered here",
         "wp.wfit": "fill the panel \u2014 crop the overflow",
         "wp.wdither": "photo dither (Floyd\u2013Steinberg)",
         "ask_first": False}
    d.update(kw)
    return d


if os.path.isfile(SETTINGS):
    shutil.copy(SETTINGS, BACKUP)
try:
    print("pressing Convert on each tab:")
    results = []
    results.append(run_tab(0, conv(), "convout", "convout/**/*.tbk",
                           "Webtoon -> .tbk"))
    results.append(run_tab(0, conv(**{"cv.in": "manga_src",
                                      "cv.out": "convout_tbk",
                                      "cv.src": "manga \u2014 page scans",
                                      "cv.group": "each"}),
                           "convout_tbk", "convout_tbk/**/*.tbk",
                           "Manga -> .tbk"))
    results.append(run_tab(0, conv(**{"cv.in": "epub_src",
                                      "cv.out": "convout_epub",
                                      "cv.src": "epub books"}),
                           "convout_epub", "convout_epub/*.epub",
                           "Epub -> device copy"))
    # Source on AUTO: the scan decides. src/ holds webtoon slices, so the
    # detection must route this through the strip pipeline unasked.
    results.append(run_tab(0, conv(**{"cv.src": AUTO,
                                      "cv.out": "convout_auto"}),
                           "convout_auto", "convout_auto/**/*.tbk",
                           "AUTO-detected webtoon"))
    results.append(run_tab(1, conv(**{"wp.in": "edtest/in/pic1.png",
                                      "wp.out": "convout_wall"}),
                           "convout_wall", "convout_wall/*.tbi",
                           "Wallpaper, one picture"))
    results.append(run_tab(1, conv(), "convout_wallf", "convout_wallf/*.tbi",
                           "Wallpaper, legacy folder"))
    results.append(run_tab(1, conv(**{
        "wp.in": "edtest/in/pic2.png",
        "wp.wfmt": ".bmp sleep art \u2014 grey, dithered on the device",
        "wp.out": "convout_sleep"}),
                           "convout_sleep", "convout_sleep/*.bmp",
                           "Sleep art, one picture"))

    # A settings file from the tab-per-kind era: only wt./mg./ep. keys. The
    # one-time migration must seed the Convert tab from it — folders and
    # pipeline settings — or an update quietly loses someone's setup. The
    # FORMAT is the exception and deliberately so: mg.fmt says cbz, and this
    # build writes .tbk whatever an old file asks for, because the Sticky
    # cannot open a .cbz. Coming out .tbk here IS the assertion.
    old = {"mg.in": "manga_src", "mg.out": "convout_mig",
           "mg.fmt": "cbz", "mg.ext": "jpg", "mg.q": 90, "mg.group": "each",
           "mg.redo": True,
           "mg.mtrim": "uniform \u2014 same crop on every page",
           "mg.spread": "split into two pages",
           "wt.smart": True, "wt.tol": 35,
           "ep.art_trim": True, "ask_first": False}
    results.append(run_tab(0, old, "convout_mig", "convout_mig/**/*.tbk",
                           "MIGRATED old settings"))

    print("\nCONVERT WORKS ON EVERY TAB" if all(results) else "\nCONVERT IS BROKEN")
    sys.exit(0 if all(results) else 1)
finally:
    if os.path.isfile(BACKUP):
        shutil.move(BACKUP, SETTINGS)
    elif os.path.isfile(SETTINGS):
        os.remove(SETTINGS)
