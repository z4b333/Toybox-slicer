"""Build the GUI against a stub tkinter to catch wiring errors without a display."""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import sys, types

class W:  # generic widget: any method call is fine, returns a new widget
    def __init__(self, *a, **k): self.kw = k
    def __getattr__(self, name):
        def f(*a, **k): return W()
        return f

class Var:
    def __init__(self, value=None, **k):
        self._v = value if value is not None else self._default
        self._cbs = []
    def get(self): return self._v
    def set(self, v):
        self._v = v
        for cb in self._cbs: cb()
    def trace_add(self, mode, cb): self._cbs.append(lambda *a: cb())

class StringVar(Var): _default = ""
class BooleanVar(Var): _default = False
class IntVar(Var): _default = 0

class Root(W):
    def winfo_rootx(self): return 0
    def winfo_rooty(self): return 0
    def winfo_height(self): return 10
    def wm_overrideredirect(self, v): pass
    def wm_geometry(self, g): pass
    def __init__(self, *a, **k): self._geo="760x780+0+0"
    def winfo_screenwidth(self): return 1366
    def winfo_screenheight(self): return 768
    def after(self, ms, fn=None): return None
    def protocol(self, name, fn): self._onclose=fn
    def geometry(self, g=None):
        if g is None: return self._geo
        self._geo=g
    def mainloop(self): raise SystemExit("GUI built OK")

tk = types.ModuleType("tkinter")
tk.Tk = Root
tk.Toplevel = Root; tk.StringVar = StringVar; tk.BooleanVar = BooleanVar; tk.IntVar = IntVar
tk.Text = W; tk.Canvas = W
ttk = types.ModuleType("tkinter.ttk")
for n in ("Frame","Label","Entry","Button","Separator","Checkbutton","Scale",
          "Radiobutton","Combobox","Spinbox","LabelFrame","Progressbar","Scrollbar"):
    setattr(ttk, n, W)

class Notebook(W):
    def __init__(self, *a, **k): self.tabs = []
    def add(self, child, **k): self.tabs.append(k.get("text",""))
    def select(self): return 0
    def index(self, x): return 0
ttk.Notebook = Notebook
fd = types.ModuleType("tkinter.filedialog"); fd.askdirectory = lambda **k: ""
fd.askopenfilename = lambda **k: ""
mb = types.ModuleType("tkinter.messagebox")
mb.showinfo = lambda *a, **k: None
mb.showerror = lambda *a, **k: print("  showerror:", a[1][:70]); mb.askyesno = lambda *a, **k: True
tk.ttk = ttk; tk.filedialog = fd; tk.messagebox = mb
sys.modules["tkinter"] = tk; sys.modules["tkinter.ttk"] = ttk
sys.modules["tkinter.filedialog"] = fd; sys.modules["tkinter.messagebox"] = mb

import toybox_slicer
try:
    toybox_slicer.launch_gui()
except SystemExit as e:
    print(e)
