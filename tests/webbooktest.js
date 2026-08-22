// ---------------------------------------------------------------------------
// webbooktest.js — the site, in a real browser, on a real book.
//
//     node tests/webbooktest.js [book.epub ...]
//
// Converts each book twice: once with toybox_slicer.py, once with web/ running
// in headless Chromium, then compares every toybox/*.tbi entry byte for byte.
// With no arguments it uses the fixture epubs, so a fresh clone can run it.
//
// This is the test the primitive suite cannot do: it goes through the
// browser's own JPEG decoder, which is the one part of the pipeline that is
// not ours. If Chromium and Pillow ever disagree about a pixel, it shows up
// here and nowhere else.
// ---------------------------------------------------------------------------

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import http from "node:http";
import crypto from "node:crypto";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(HERE, "..");
// SLICER_WEB points at a copy of the modules elsewhere — the staged site
// layout, or the sticky-toybox checkout — so the deployed files are what gets
// tested, not just the ones next to this file.
const WEB = process.env.SLICER_WEB
  ? path.resolve(process.env.SLICER_WEB)
  : path.join(ROOT, "web");

// Normally Playwright finds its own Chromium. CHROME_PATH is for a machine
// where it is installed somewhere Playwright does not look.
const CHROME = process.env.CHROME_PATH || null;

let books = process.argv.slice(2);
if (!books.length) {
  books = [
    path.join(ROOT, "epub_src", "An Illustrated Book.epub"),
    path.join(ROOT, "arttest_src", "Plates.epub"),
    // Written by tests/covertrimtest.py. Worth converting here because it is
    // the only book where the cover rule fires: its cover has a flat border
    // that trim_border would take, so if the two sides ever disagree about
    // which picture is the cover, this is the book that says so.
    path.join(ROOT, "covertrim_src", "Bordered Cover.epub"),
  ].filter((p) => fs.existsSync(p));
}
if (!books.length) {
  console.error("no books — run:  python tests/make_fixtures.py");
  process.exit(2);
}

// Both dithers, every book. The page defaults to serpentine and the desktop
// app to Floyd-Steinberg, so testing one would leave the other unwatched --
// and they are entirely separate code paths in pil.js.
const DITHERS = ["fs", "serpentine"];
const baseOpts = (d) => ({ trim: true, turn: true, dither: d });

// --- the reference: the desktop app, on the same file ----------------------
function pythonRef(book, OPTS) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "webref-"));
  const out = path.join(tmp, "out.epub");
  const py = `
import sys, json, hashlib, zipfile
sys.path.insert(0, ${JSON.stringify(ROOT)})
import toybox_slicer as ts
opts = json.loads(${JSON.stringify(JSON.stringify({ art_trim: OPTS.trim, art_turn: OPTS.turn, art_dither: OPTS.dither, art_stretch: false }))})
ts.add_epub_art(${JSON.stringify(book)}, ${JSON.stringify(out)}, opts, log=lambda *a: None)
h = {}
with zipfile.ZipFile(${JSON.stringify(out)}) as z:
    for n in z.namelist():
        if n.startswith("toybox/"):
            b = z.read(n)
            h[n] = [hashlib.sha256(b).hexdigest(), len(b)]

# The cover sidecar, built the way the page builds it: the FIRST picture in
# reading order, always Floyd-Steinberg. cover_block() takes no dither
# argument and the cover spec names the algorithm outright, so this stays
# Floyd-Steinberg even when the pages are dithered some other way.
side = None
declared = None
with zipfile.ZipFile(${JSON.stringify(book)}) as zin:
    order = ts.epub_image_entries(zin, log=lambda *a: None)
    if order:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(zin.read(order[0]))); im.load()
        b = ts.cover_sidecar(ts.cover_block(im))
        # Page one turns a picture wider than ART_WIDE; the sidecar never
        # does. When that fires, the two are different pictures even on
        # Floyd-Steinberg, so the assertion below has to know.
        wide = im.width > im.height * ts.ART_WIDE
        side = [hashlib.sha256(b).hexdigest(), len(b), order[0], wide]
try:
    declared = ts.epub_declared_cover(${JSON.stringify(book)})
except Exception:
    declared = None
print(json.dumps({"art": h, "sidecar": side, "declared": declared}))
`;
  const stdout = execFileSync("python3", ["-c", py], { encoding: "utf8", maxBuffer: 1 << 28 });
  fs.rmSync(tmp, { recursive: true, force: true });
  return JSON.parse(stdout.trim().split("\n").pop());
}

// --- a static server, because modules and workers need an origin -----------
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".epub": "application/epub+zip" };
function serve(bookPath) {
  const server = http.createServer((req, res) => {
    const url = req.url.split("?")[0];
    let file;
    if (url === "/book.epub") file = bookPath;
    else file = path.join(WEB, url === "/" ? "index.html" : decodeURIComponent(url).replace(/^\//, ""));
    if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); return res.end("no"); }
    res.writeHead(200, { "content-type": TYPES[path.extname(file)] || "application/octet-stream" });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((r) => server.listen(0, "127.0.0.1", () => r(server)));
}

const { chromium } = await import(path.join(ROOT, "node_modules", "playwright", "index.mjs"));

let pass = 0, fail = 0;
const browser = await chromium.launch(CHROME ? { executablePath: CHROME } : {});

for (const book of books) {
 for (const dither of DITHERS) {
  const OPTS = baseOpts(dither);
  const label = path.basename(book);
  console.log(`\n${label}   dither=${dither}`);
  const refAll = pythonRef(book, OPTS);
  const ref = refAll.art;
  const server = await serve(book);
  const port = server.address().port;
  const page = await browser.newPage();
  page.on("console", (m) => { if (m.type() === "error") console.log("    console: " + m.text()); });

  const t0 = Date.now();
  const got = await page.goto(`http://127.0.0.1:${port}/`).then(() => page.evaluate(async (opts) => {
    const { convertEpub } = await import("/convert.js");
    const bytes = new Uint8Array(await (await fetch("/book.epub")).arrayBuffer());
    const r = await convertEpub(bytes, opts, () => {});
    // Read the toybox entries back out of the epub we just wrote, so the zip
    // writer is under test too, not just the pixels.
    const out = new Uint8Array(await r.blob.arrayBuffer());
    const { readZip } = await import("/zip.js");
    const hashes = {};
    for (const e of readZip(out)) {
      if (!e.name.startsWith("toybox/")) continue;
      const d = await crypto.subtle.digest("SHA-256", e.raw);
      hashes[e.name] = [[...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join(""), e.raw.length];
    }
    let coverHash = null;
    if (r.coverTbi) {
      const d = await crypto.subtle.digest("SHA-256", r.coverTbi);
      coverHash = [[...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join(""), r.coverTbi.length];
    }
    return { hashes, coverHash, cover: r.cover, prepared: r.prepared, failed: r.failed, total: r.total, problems: r.problems };
  }, OPTS));
  const secs = ((Date.now() - t0) / 1000).toFixed(1);

  await page.close();
  server.close();

  const refNames = Object.keys(ref).sort();
  const gotNames = Object.keys(got.hashes).sort();
  const same = refNames.length === gotNames.length &&
    refNames.every((n, i) => n === gotNames[i]);
  if (same) { pass++; console.log(`  ok    same ${refNames.length} entries`); }
  else {
    fail++;
    console.log(`  FAIL  entry names differ`);
    console.log(`        only in python: ${refNames.filter((n) => !gotNames.includes(n)).join(", ") || "—"}`);
    console.log(`        only in web:    ${gotNames.filter((n) => !refNames.includes(n)).join(", ") || "—"}`);
  }
  let bad = 0;
  for (const n of refNames) {
    const a = ref[n], b = got.hashes[n];
    if (!b) { bad++; continue; }
    if (a[0] !== b[0] || a[1] !== b[1]) {
      bad++;
      console.log(`  FAIL  ${n}: python ${a[1]}B ${a[0].slice(0, 12)}  web ${b[1]}B ${b[0].slice(0, 12)}`);
    }
  }
  if (!bad) { pass++; console.log(`  ok    every .tbi byte-identical (${refNames.length} pictures, ${secs}s in the browser)`); }
  else { fail++; console.log(`  FAIL  ${bad} of ${refNames.length} pictures differ`); }

  // --- the cover sidecar -------------------------------------------------
  // Always Floyd-Steinberg, whatever the pages were dithered with. When the
  // pages ARE Floyd-Steinberg the sidecar is the same bytes as page one, and
  // when they are not it must NOT be — both directions are worth asserting,
  // because "always FS" and "same as page one" look identical on one run.
  const rs = refAll.sidecar;
  if (!rs) {
    console.log(`        note: no pictures, so no sidecar expected`);
  } else if (!got.coverHash) {
    fail++; console.log(`  FAIL  no sidecar from the page (python built one from ${rs[2]})`);
  } else if (rs[0] !== got.coverHash[0] || rs[1] !== got.coverHash[1]) {
    fail++;
    console.log(`  FAIL  sidecar differs: python ${rs[1]}B ${rs[0].slice(0, 12)}  web ${got.coverHash[1]}B ${got.coverHash[0].slice(0, 12)}`);
  } else {
    pass++;
    console.log(`  ok    .cover.tbi byte-identical (${rs[1]} bytes, from ${rs[2]})`);
    const pageOne = got.hashes["toybox/" + rs[2].replace(/\.[^./]+$/, "") + ".tbi"];
    if (pageOne) {
      const equal = pageOne[0] === got.coverHash[0];
      // The sidecar is page one's bytes exactly when page one used the
      // sidecar's own recipe: Floyd-Steinberg, and not turned sideways.
      const shouldMatch = dither === "fs" && !rs[3];
      if (shouldMatch !== equal) {
        fail++;
        console.log(`  FAIL  sidecar ${equal ? "matches" : "does not match"} page one, but with `
          + `dither=${dither} and turned=${rs[3]} it should ${shouldMatch ? "" : "not "}match`);
      } else {
        pass++;
        console.log(`  ok    sidecar ${equal ? "is" : "is not"} page one's bytes `
          + `(dither=${dither}, page one turned=${rs[3]})`);
      }
    }
  }
  if (refAll.declared && refAll.declared !== got.cover) {
    console.log(`        note: the OPF calls ${refAll.declared} the cover, the book opens on ${got.cover}`);
  }
  for (const p of got.problems) console.log(`        note: ${p}`);
 }
}

await browser.close();
console.log(`\n${pass} passed, ${fail} failed\n`);
process.exit(fail ? 1 : 0);
