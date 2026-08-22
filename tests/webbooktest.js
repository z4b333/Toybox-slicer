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

const OPTS = { trim: true, turn: true, dither: "fs" };

// --- the reference: the desktop app, on the same file ----------------------
function pythonRef(book) {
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
print(json.dumps(h))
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
  const label = path.basename(book);
  console.log(`\n${label}`);
  const ref = pythonRef(book);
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
    return { hashes, prepared: r.prepared, failed: r.failed, total: r.total, problems: r.problems };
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
  for (const p of got.problems) console.log(`        note: ${p}`);
}

await browser.close();
console.log(`\n${pass} passed, ${fail} failed\n`);
process.exit(fail ? 1 : 0);
