"""Cover scope: one per series for a webtoon, one per volume for a manga.

Reads the cover bytes back out of the finished .tbk files rather than
trusting the log, because "the cover was set" and "the cover the device
reads is the one you meant" are different claims.
"""
# Lives in tests/; the app and the test fixtures live one level up.
import os as _os, sys as _sys
_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _root not in _sys.path:
    _sys.path.insert(0, _root)
_os.chdir(_root)

import os, shutil, glob, subprocess, sys
from PIL import Image
import toybox_slicer as S

OUT = "covscope"
shutil.rmtree(OUT, ignore_errors=True)


def cover_of(path):
    """The 48,000 raw bytes the device would draw, from inside the book."""
    with open(path, "rb") as f:
        head = f.read(S.TBK_HEADER)
        assert head[:4] == S.TBK_MAGIC, path
        flags = head[9]
        off = int.from_bytes(head[20:24], "little")
        if not (flags & 2) or off != S.COVER_DATA_OFFSET:
            return None
        return f.read(S.COVER_BYTES)


def run(mode, out, **extra):
    opts = dict(S.DEFAULTS)
    opts.update(mode=mode, format="tbk", width=S.TBK_W, height=S.TBK_H,
                volumes="count", per_volume=2, redo=True,
                group=("auto" if mode == "strip" else "each"),
                cover_scope="series" if mode == "strip" else "volume")
    opts.update(extra)
    src = "src" if mode == "strip" else "manga_src"
    S.run_batch(src, out, opts, log=lambda *_a: None)
    return sorted(glob.glob(os.path.join(out, "*", "*.tbk")))


# 1. webtoon: every part carries the same cover
books = run("strip", os.path.join(OUT, "wt"))
covers = [cover_of(b) for b in books]
print("webtoon: %d part(s)" % len(books))
assert len(books) >= 2, "need at least two parts to prove sharing"
assert all(c is not None for c in covers), "a part came out with no cover"
shared = len(set(covers)) == 1
print("  all parts share one cover:", shared)
assert shared, "webtoon parts got different covers"

# 2. manga: each volume gets its own, taken from its own first page
books = run("page", os.path.join(OUT, "mg"))
covers = [cover_of(b) for b in books]
print("manga: %d volume(s)" % len(books))
assert len(books) >= 2
own = len(set(covers)) == len(covers)
print("  every volume has its own cover:", own)
assert own, "two volumes share a cover with scope=volume"


# 3. a folder of covers, matched by volume number
cdir = os.path.join(OUT, "covers")
os.makedirs(cdir, exist_ok=True)
flat = Image.new("L", (600, 900), 0)
flat.save(os.path.join(cdir, "2.png"))          # volume 2 only
books = run("page", os.path.join(OUT, "mgdir"), cover_dir=cdir)
covers = [cover_of(b) for b in books]
picked = S.cover_block(flat)
print("volume 2 took the numbered cover:", covers[1] == picked)
print("volume 1 kept its own page 1:", covers[0] != picked)
assert covers[1] == picked and covers[0] != picked

# 4. find_volume_cover reads the shapes a person actually types
for name, want in (("1.jpg", 1), ("01.png", 1), ("Volume 3.jpg", 3),
                   ("vol.03.webp", 3), ("cover 12.png", 12)):
    p = os.path.join(OUT, "names")
    os.makedirs(p, exist_ok=True)
    Image.new("L", (8, 8), 255).save(os.path.join(p, name))
    got = S.find_volume_cover(p, want)
    assert got and os.path.basename(got) == name, (name, want, got)
    os.remove(os.path.join(p, name))
print("cover filenames matched by number: OK")

# 5. a webtoon left as one book per chapter still shares one cover
books = run("strip", os.path.join(OUT, "wt_flat"), volumes="off")
books = sorted(glob.glob(os.path.join(OUT, "wt_flat", "*", "*.tbk")))
covers = [cover_of(b) for b in books]
print("webtoon without volumes: %d book(s), one cover: %s"
      % (len(books), len(set(covers)) == 1))
assert len(books) >= 2 and len(set(covers)) == 1

print("\nCOVER SCOPE CHECKS PASSED")
