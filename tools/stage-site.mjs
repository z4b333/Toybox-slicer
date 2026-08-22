#!/usr/bin/env node
// ---------------------------------------------------------------------------
// stage-site.mjs — lay web/ out the way sticky-toybox/docs serves it.
//
//     node tools/stage-site.mjs <out-dir> [version]
//
// Produces:
//     <out>/slicer.html         the site page, version stamped
//     <out>/slicer/*.js         the modules it imports
//     <out>/slicer/SOURCE.txt   what it was built from
//
// The publish workflow and a local preview both go through this, so what you
// test is the layout that ships. For a local preview, stage into a copy of
// the site's docs/ so site.css and the nav links resolve:
//
//     node tools/stage-site.mjs ../sticky-toybox/docs dev
//     cd ../sticky-toybox/docs && python -m http.server 8000
// ---------------------------------------------------------------------------

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const WEB = path.join(ROOT, "web");

const MODULES = ["pil.js", "tbi.js", "epub.js", "zip.js", "worker.js", "convert.js"];
const PAGE = "slicer.site.html";

const out = process.argv[2];
const version = process.argv[3] || "unversioned";
if (!out) {
  console.error("usage: node tools/stage-site.mjs <out-dir> [version]");
  process.exit(2);
}

const dest = path.join(out, "slicer");
fs.mkdirSync(dest, { recursive: true });

for (const m of MODULES) {
  const src = path.join(WEB, m);
  if (!fs.existsSync(src)) { console.error(`missing ${src}`); process.exit(1); }
  fs.copyFileSync(src, path.join(dest, m));
}

const html = fs.readFileSync(path.join(WEB, PAGE), "utf8")
  .replaceAll("__SLICER_VERSION__", version);
if (html.includes("__SLICER_")) {
  console.error("a placeholder was left unfilled in " + PAGE);
  process.exit(1);
}
fs.writeFileSync(path.join(out, "slicer.html"), html);

// The stamp is the answer to "is the deployed page the current code?" — a
// question that otherwise needs a diff across two repositories.
fs.writeFileSync(path.join(dest, "SOURCE.txt"),
  `Toybox Slicer web build\n` +
  `version: ${version}\n` +
  `commit:  ${process.env.GITHUB_SHA || "(local)"}\n` +
  `repo:    https://github.com/z4b333/Toybox-slicer\n` +
  `\n` +
  `Do not edit these files here. They are copied from web/ in that repo,\n` +
  `where the test that proves they match the desktop app also lives.\n`);

console.log(`staged slicer.html + ${MODULES.length} modules into ${out}  (${version})`);
