// ---------------------------------------------------------------------------
// webtest.js — the web port produces the desktop app's bytes, or it fails.
//
//     python tests/webref.py     # writes tests/_webref/, run this first
//     node tests/webtest.js
//
// This is the whole reason the code in web/pil.js is written the awkward way
// it is. A resize that is "close" and a dither that is "equivalent" both pass
// a visual check and fail here on tens of thousands of pixels.
// ---------------------------------------------------------------------------

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REF = path.join(HERE, "_webref");
// SLICER_WEB lets this run against a copy of the modules that lives in
// another repository — the sticky-toybox site, say — so there is one copy of
// the code and the test still reaches it.
const WEB = process.env.SLICER_WEB
  ? path.resolve(process.env.SLICER_WEB)
  : path.join(HERE, "..", "web");

const { resizeLanczos, ditherFS, ditherSerpentine, ditherNone, rgbaToL } =
  await import(path.join(WEB, "pil.js"));
const { trimBorder, rotate90ccw, tbiCanvas, makeTbi, gray, artEntryName } =
  await import(path.join(WEB, "tbi.js"));
const { normpath, unquote } = await import(path.join(WEB, "epub.js"));

let pass = 0, fail = 0;
function check(name, ok, detail) {
  if (ok) { pass++; console.log(`  ok    ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${detail ? "  — " + detail : ""}`); }
}
function sameBytes(a, b) {
  if (a.length !== b.length) return `length ${a.length} vs ${b.length}`;
  let n = 0, first = -1;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) { n++; if (first < 0) first = i; }
  return n ? `${n} of ${a.length} bytes differ, first at ${first} (${a[first]} vs ${b[first]})` : null;
}
const read = (f) => new Uint8Array(fs.readFileSync(path.join(REF, f)));

if (!fs.existsSync(path.join(REF, "index.json"))) {
  console.error("no reference data — run:  python tests/webref.py");
  process.exit(2);
}
const index = JSON.parse(fs.readFileSync(path.join(REF, "index.json"), "utf8"));

console.log("\nweb port vs toybox_slicer.py\n");

for (const c of index) {
  const src = gray(read(`${c.name}.raw`), c.w, c.h);

  // --- geometry -----------------------------------------------------------
  const cut = trimBorder(src);
  const trimmed = cut !== src;
  check(`${c.name}: trim decision`, trimmed === c.trimmed,
        `js ${trimmed}, python ${c.trimmed}`);
  let pic = cut;
  const turned = pic.w > pic.h * 1.15;
  check(`${c.name}: turn decision`, turned === c.turned,
        `js ${turned}, python ${c.turned}`);
  if (turned) pic = rotate90ccw(pic);
  check(`${c.name}: prepared size`, pic.w === c.pw && pic.h === c.ph,
        `js ${pic.w}x${pic.h}, python ${c.pw}x${c.ph}`);
  check(`${c.name}: prepared pixels`, !sameBytes(pic.data, read(`${c.name}.prepared`)),
        sameBytes(pic.data, read(`${c.name}.prepared`)));

  // --- the resize on its own, before any dither can hide a difference -----
  const canvas = tbiCanvas(src, true);
  check(`${c.name}: LANCZOS canvas`, !sameBytes(canvas.data, read(`${c.name}.canvas`)),
        sameBytes(canvas.data, read(`${c.name}.canvas`)));

  // --- each dither, as the real 48,008 bytes ------------------------------
  for (const d of ["fs", "serpentine", "none"]) {
    const mine = makeTbi(src, { fit: true, dither: d });
    const ref = read(`${c.name}.${d}.tbi`);
    check(`${c.name}: .tbi ${d}`, !sameBytes(mine, ref), sameBytes(mine, ref));
  }
}

// --- the small pure functions ---------------------------------------------
console.log("");
check("rgbaToL: 601-2 luma", (() => {
  const rgba = new Uint8Array([255, 255, 255, 255, 0, 0, 0, 255, 128, 64, 32, 255]);
  const l = rgbaToL(rgba, 3, 1);
  // (128*19595 + 64*38470 + 32*7471 + 32768) >> 16 == 79, and Pillow agrees:
  // Image.new("RGB").putdata([(128,64,32)]).convert("L") is 79.
  return l[0] === 255 && l[1] === 0 && l[2] === 79;
})(), "luma coefficients");

check("rgbaToL: grey in, same grey out", (() => {
  const rgba = new Uint8Array(256 * 4);
  for (let v = 0; v < 256; v++) { rgba[v * 4] = rgba[v * 4 + 1] = rgba[v * 4 + 2] = v; rgba[v * 4 + 3] = 255; }
  const l = rgbaToL(rgba, 256, 1);
  for (let v = 0; v < 256; v++) if (l[v] !== v) return false;
  return true;
})(), "a greyscale JPEG must survive the RGBA round trip untouched");

check("artEntryName: last extension only",
  artEntryName("OEBPS/Images/a.b.jpg") === "toybox/OEBPS/Images/a.b.tbi");
check("artEntryName: no extension",
  artEntryName("OEBPS/pic") === "toybox/OEBPS/pic.tbi");
check("normpath: dot-dot", normpath("OEBPS/text/../images/a.jpg") === "OEBPS/images/a.jpg");
check("normpath: same dir", normpath("images/a.jpg") === "images/a.jpg");
check("unquote: percent escapes", unquote("a%20b%2Fc.jpg") === "a b/c.jpg");

console.log(`\n${pass} passed, ${fail} failed\n`);
process.exit(fail ? 1 : 0);
