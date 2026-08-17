"""Drive the picture editor against a stub tkinter: build it, move every
control, step through pictures, and check the edits that come out."""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import sys, types, io, zipfile, os
from PIL import Image

class W:
    def __init__(self, *a, **k):
        self.kw = k
        self.calls = []
    def __getattr__(self, name):
        def f(*a, **k):
            self.calls.append((name, a, k))
            return W()
        return f

class Canvas(W):
    def __init__(self, *a, **k):
        W.__init__(self, *a, **k)
        self.items = []
        self.binds = {}
    def bind(self, ev, fn): self.binds[ev] = fn
    def delete(self, tag): self.items = [i for i in self.items if tag == "all" or tag not in i]
    def create_image(self, *a, **k): self.items.append("image")
    def create_rectangle(self, *a, **k): self.items.append(k.get("tags", "rect"))

class Var:
    def __init__(self, value=None, **k):
        self._v = self._default if value is None else value
        self._cbs = []
    def get(self): return self._v
    def set(self, v):
        self._v = v
        for cb in list(self._cbs): cb()
    def trace_add(self, mode, cb): self._cbs.append(lambda *a: cb())

class StringVar(Var): _default = ""
class BooleanVar(Var): _default = False
class IntVar(Var): _default = 0

class Scale(W):
    def __init__(self, *a, **k):
        W.__init__(self, *a, **k)
        self.cmd = k.get("command")
    def set(self, v):
        if self.cmd: self.cmd(v)

class Root(W):
    def __init__(self, *a, **k):
        self.calls = []
        self._geo = "780x620+0+0"
    def after(self, ms, fn=None):
        if fn: fn()          # fire straight away; render() never re-schedules
        return None
    def after_cancel(self, i): pass
    def update_idletasks(self): pass
    def protocol(self, n, f): self._onclose = f
    def destroy(self): self.destroyed = True
    def geometry(self, g=None):
        if g is None: return self._geo
        self._geo = g
    def mainloop(self): raise SystemExit("GUI built OK")

tk = types.ModuleType("tkinter")
tk.Tk = Root; tk.Toplevel = Root; tk.Canvas = Canvas; tk.Text = W
tk.StringVar = StringVar; tk.BooleanVar = BooleanVar; tk.IntVar = IntVar
ttk = types.ModuleType("tkinter.ttk")
for n in ("Frame", "Label", "Entry", "Button", "Separator", "Checkbutton",
          "Radiobutton", "Combobox", "Spinbox", "LabelFrame", "Progressbar",
          "Scrollbar", "Notebook"):
    setattr(ttk, n, W)
ttk.Scale = Scale
fd = types.ModuleType("tkinter.filedialog")
fd.askdirectory = fd.askopenfilename = lambda **k: ""
mb = types.ModuleType("tkinter.messagebox")
errs = []
mb.showinfo = lambda *a, **k: None
mb.showerror = lambda *a, **k: errs.append(a[1])
mb.askyesno = lambda *a, **k: True
tk.ttk = ttk; tk.filedialog = fd; tk.messagebox = mb
sys.modules["tkinter"] = tk; sys.modules["tkinter.ttk"] = ttk
sys.modules["tkinter.filedialog"] = fd; sys.modules["tkinter.messagebox"] = mb

# PIL.ImageTk needs a real tkinter; stand in for it.
itk = types.ModuleType("PIL.ImageTk")
class PhotoImage:
    def __init__(self, im, **k): self.size = im.size
itk.PhotoImage = PhotoImage
sys.modules["PIL.ImageTk"] = itk
import PIL
PIL.ImageTk = itk

import toybox_slicer as S


def sample_pictures(n=3):
    z = zipfile.ZipFile("manga_src/Volume 01.cbz")
    names = [x for x in sorted(z.namelist()) if x.lower().endswith((".jpg", ".png"))][:n]
    return [Image.open(io.BytesIO(z.read(x))).convert("L") for x in names]


pics = sample_pictures(3)
entries = [("pic%d" % i, "key%d" % i, (lambda p: (lambda: p))(p))
           for i, p in enumerate(pics, 1)]
store = {}
box = {"adj": {}}
fit = StringVar(value="fill the panel — crop the overflow")
dit = StringVar(value="photo dither (Floyd–Steinberg)")

root = Root()
ed = S.open_image_editor(root, entries, adj_store=store, global_store=box,
                         fit_var=fit, dither_var=dit, title="test")
assert ed is not None, "editor refused to open: %s" % errs
print("editor built, showing", ed["state"]["i"] + 1, "of", len(entries))

def ink(handle):
    import numpy as np
    return 100.0 * (1.0 - float(np.asarray(handle["state"]["full"], dtype=bool).mean()))

base = ink(ed)
print("baseline ink %.1f%%" % base)

# 1. every tone control must move the dithered result, in the direction claimed
def try_val(key, v):
    ed["vals"][key].set("%.2f" % v)
    ed["render"]()
    return ink(ed)

checks = []
for key, v, expect in (("brightness", 1.6, "less"), ("brightness", 0.6, "more"),
                       ("contrast", 2.0, None), ("gamma", 2.0, "less"),
                       ("gamma", 0.5, "more"), ("sharpen", 1.5, None)):
    got = try_val(key, v)
    ed["vals"][key].set("1.00" if key != "sharpen" else "0.00")
    ok = abs(got - base) > 0.05
    if expect == "less": ok = ok and got < base
    if expect == "more": ok = ok and got > base
    checks.append((key, v, expect, round(got, 1), ok))
    print("  %-10s %.2f -> %5.1f%% ink   %s" % (key, v, got, "OK" if ok else "FAIL"))

ed["vals"]["auto"].set(True); ed["render"]()
print("  auto-levels     -> %5.1f%% ink   %s" % (ink(ed), "OK" if abs(ink(ed)-base) > 0.05 else "no change"))
ed["vals"]["auto"].set(False); ed["render"]()

# 2. rotation swaps the framing
ed["turn"](90)
print("rotate 90 redrew source:", ed["state"]["shown"].size)
ed["turn"](-90)

# 3. a dragged crop box lands in the store as fractions
class E: pass
e = E(); e.x, e.y = 60, 60
ed["press"](e)
e2 = E(); e2.x, e2.y = 240, 400
ed["drag"](e2)
ed["release"](e2)
c = ed["vals"]["crop"][0]
print("crop after drag:", None if not c else tuple(round(x, 3) for x in c))
assert c and 0 <= c[0] < c[2] <= 1 and 0 <= c[1] < c[3] <= 1, "crop box is not sane"
ox, oy, dw, dh = ed["state"]["box"]
ar = ((c[2]-c[0])*dw) / (((c[3]-c[1])*dh) or 1)
print("locked aspect %.3f (want %.3f)" % (ar, 480/800.0))
assert abs(ar - 0.6) < 0.02, "aspect lock is off"

# 4. stepping saves the current picture's edit and loads the next
ed["vals"]["contrast"].set("1.70")
ed["step"](1)
print("store after stepping:", {k: S.adjust_summary(v) for k, v in store.items()})
assert "key1" in store, "stepping did not save the edit"
assert ed["state"]["i"] == 1

# 5. global scope drops the crop and writes to the shared box
ed["scope"].set("all")
ed["vals"]["gamma"].set("1.40")
ed["vals"]["crop"][0] = (0.1, 0.1, 0.4, 0.6)
ed["commit"]()
print("global:", S.adjust_summary(box["adj"]), "| crop kept:", box["adj"].get("crop"))
assert box["adj"].get("crop") is None, "a crop leaked into the every-picture adjustment"

# 6. forgetting an edit clears it
ed["scope"].set("one")
ed["state"]["i"] = 0
ed["forget"]()
print("store after forget:", sorted(store))
assert "key1" not in store

# 7. plain settings must not create an entry
ed["reset"](); ed["commit"]()
print("store after reset+commit:", sorted(store))
assert not store, "an untouched picture was filed as edited"

print("\nALL EDITOR CHECKS PASSED" if all(c[-1] for c in checks) else "\nSOME TONE CHECKS FAILED")


# ---- cover scope: one entry, crop allowed, framing forced to fit ------------
import numpy as np
cov_store = {}
ed2 = S.open_image_editor(root, [("cover.jpg", "cover", lambda: pics[0])],
                          adj_store=cov_store, global_store=None,
                          fixed_fit=True, fixed_dither="fs",
                          allow_scope=False, title="book cover")
assert ed2 is not None, errs
print("\ncover editor built; scope =", ed2["state"]["scope"])
assert ed2["state"]["scope"] == "one", "cover editor must allow a crop"
e = E(); e.x, e.y = 40, 40; ed2["press"](e)
e2 = E(); e2.x, e2.y = 300, 460; ed2["drag"](e2); ed2["release"](e2)
ed2["vals"]["contrast"].set("1.50"); ed2["render"](); ed2["commit"]()
print("cover edit stored:", S.adjust_summary(cov_store.get("cover")))
assert "crop" in S.adjust_summary(cov_store["cover"])

# the cover really is fitted whole, never cropped to fill, whatever fit_var says
w, h = pics[0].size
tall = pics[0].resize((w // 3, h))          # a deliberately wrong aspect
whole = S.cover_block(tall)
edge = np.asarray(whole and S.TbkFile.__init__ and 0) if False else None
bits = np.frombuffer(whole, dtype=np.uint8).reshape(800, 60)
left_col_white = bool((bits[:, 0] == 0xFF).mean() > 0.9)
print("narrow cover keeps white bars (fitted, not cropped):", left_col_white)
assert left_col_white

# ---- settings round-trip ---------------------------------------------------
import json, tempfile
snap = {"adjust": {"contrast": 1.4}, "adjust_map": cov_store,
        "cover_adjust": {"gamma": 1.2}}
back = json.loads(json.dumps(snap))
r = S.clean_adjust(back["adjust_map"]["cover"])
print("round-tripped crop:", None if not r["crop"] else tuple(round(x, 3) for x in r["crop"]))
assert r["crop"] and abs(r["contrast"] - 1.5) < 1e-6

print("\nCOVER + PERSISTENCE CHECKS PASSED")


# ---- grey (sleep-art) mode: the DEVICE dithers, the editor must say so -----
# The bug this guards: with .bmp sleep art selected the editor kept a live
# Dithering box and previewed 1-bit Floyd-Steinberg — a file nobody writes.
grey_on = [True]
dit3 = StringVar(value="photo dither (Floyd–Steinberg)")
fit3 = StringVar(value="fit the whole picture — bars at the edges")
ed3 = S.open_image_editor(root, [("sleep.png", "sleep", lambda: pics[0])],
                          adj_store={}, global_store=None,
                          fit_var=fit3, dither_var=dit3,
                          grey_fn=lambda: grey_on[0], title="wallpaper")
assert ed3 is not None, errs

full = ed3["state"]["full"]
lv = sorted(set(np.asarray(full.convert("L")).reshape(-1).tolist()))
print("\ngrey-mode preview levels:", lv)
assert len(lv) <= 4, "grey preview must be the device's four levels, got %r" % lv

# Byte-identical to the device's own algorithm on the same canvas: the
# preview IS sleep_preview, not a lookalike.
# The editor renders from its speed-downscaled working copy, so the
# comparison starts from that copy, not the full-size source.
tone3 = S.tbi_canvas(ed3["state"]["work"], fit=True, adjust=S.clean_adjust({}))
assert np.array_equal(np.asarray(full.convert("L")),
                      np.asarray(S.sleep_preview(tone3).convert("L"))), \
    "grey preview must be sleep_preview of the identical canvas"
print("grey preview == sleep_preview(canvas): True")

# The dither box: full label table (serpentine included), and disabled in grey
box3 = ed3["dither_box"]
assert box3 is not None
assert list(box3.kw["values"]) == [t for t, _v in S.WALL_DITHER_CHOICES], \
    "editor dither list must be WALL_DITHER_CHOICES, not a hardcoded subset"
states = [k.get("state") for n, a, k in box3.calls if n == "config"]
assert states and states[-1] == "disabled", \
    "dither box must be disabled while the device owns the dither: %r" % states

# Flip back to 1-bit: preview becomes a real dither again, box re-enables
grey_on[0] = False
ed3["render"]()
assert ed3["state"]["full"].mode == "1", "1-bit mode must preview 1-bit"
states = [k.get("state") for n, a, k in box3.calls if n == "config"]
assert states[-1] == "readonly", "dither box must come back in 1-bit mode"
print("1-bit mode restores dither box:", states[-1])

print("\nGREY (SLEEP-ART) MODE CHECKS PASSED")
