"""Volume planning: ranges, the starts shorthand, extras, and orphans.

The shorthand this guards: '1, 6, 13' (two or more bare numbers, no dash)
means volume STARTS -- typing forty ranges for a 200-chapter series is
busywork. '1-5, 6-12, 13-' must plan identically.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import importlib.util
spec = importlib.util.spec_from_file_location("S", "toybox_slicer.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

# ---- parse_ranges: the two spellings ---------------------------------------

assert S.parse_ranges("1-12, 13-25, 26-") == [(1, 12), (13, 25), (26, None)]
assert S.parse_ranges("1, 6, 13") == [(1, 5), (6, 12), (13, None)]
assert S.parse_ranges("1,6,13") == [(1, 5), (6, 12), (13, None)]
assert S.parse_ranges("6, 13") == [(6, 12), (13, None)], \
    "starts need not begin at chapter 1"
print("starts shorthand: '1, 6, 13' ->", S.parse_ranges("1, 6, 13"))

# a SINGLE bare number keeps its old meaning: a one-chapter volume
assert S.parse_ranges("5") == [(5, 5)]
# a dash anywhere keeps full range mode; bare numbers stay one-chapter volumes
assert S.parse_ranges("1-4, 5, 6-") == [(1, 4), (5, 5), (6, None)]

# starts must increase
for bad in ("1, 13, 6", "6, 6"):
    try:
        S.parse_ranges(bad)
    except ValueError as e:
        print("refused %r: %s" % (bad, e))
    else:
        raise AssertionError("parse_ranges accepted %r" % bad)

# ---- plan_volumes: shorthand and longhand plan identically -----------------

names = ["Chapter %s" % n for n in
         ("001", "002", "003", "004", "005", "005.5",
          "006", "007", "012", "013", "200")]
numbers = [1, 2, 3, 4, 5, 5.5, 6, 7, 12, 13, 200]

a = S.plan_volumes(names, "ranges", ranges_text="1, 6, 13",
                   numbers=numbers, log=lambda m: None)
b = S.plan_volumes(names, "ranges", ranges_text="1-5, 6-12, 13-",
                   numbers=numbers, log=lambda m: None)
assert a == b, "starts shorthand must plan exactly like the ranges it means"

order, vols = a
by_vol = {}
for pos, v in zip(order, vols):
    by_vol.setdefault(v, []).append(numbers[pos])
print("volumes:", by_vol)
assert by_vol[1] == [1, 2, 3, 4, 5, 5.5], "5.5 follows chapter 5 into volume 1"
assert by_vol[2] == [6, 7, 12]
assert by_vol[3] == [13, 200], "an open last volume takes everything left"

# chapters before the first start fall outside every range -> extra volume,
# exactly as range mode has always handled orphans
msgs = []
order, vols = S.plan_volumes(names, "ranges", ranges_text="6, 13",
                             numbers=numbers, log=msgs.append)
by_vol = {}
for pos, v in zip(order, vols):
    by_vol.setdefault(v, []).append(numbers[pos])
assert by_vol[3] == [1, 2, 3, 4, 5, 5.5], "pre-start chapters become the extra volume"
assert any("outside every range" in m for m in msgs), "and the log says so"
print("orphans noted:", msgs[0].strip())

print("\nVOLUME PLANNING CHECKS PASSED")
