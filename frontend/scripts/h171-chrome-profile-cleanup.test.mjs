// H171: every script that launches Chrome with --user-data-dir must remove that profile dir,
// so browser gates cannot leak one profile directory per run into /tmp again.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export function findLeaks(files) {
  const leaks = [];
  for (const [name, src] of files) {
    const m = src.match(/--user-data-dir=\$\{(\w+)\}/);
    if (!m) continue;
    const v = m[1];
    const removes = new RegExp(`\\b(?:rm|rmSync)\\(\\s*${v}\\b`).test(src);
    const finalOrClose = /finally\s*\{|const close\s*=/.test(src);
    const exitHook = /process\.once?\("exit"/.test(src);
    if (!removes || !finalOrClose || !exitHook) leaks.push(`${name}: profile "${v}" is not removed (needs rm in finally/close plus a process exit hook)`);
  }
  return leaks;
}

const here = path.dirname(fileURLToPath(import.meta.url));
const files = readdirSync(here).filter(f => f.endsWith(".mjs") && f !== path.basename(fileURLToPath(import.meta.url)))
  .map(f => [f, readFileSync(path.join(here, f), "utf8")]);
assert.ok(files.some(([, s]) => s.includes("--user-data-dir")), "scan found no Chrome launchers, the gate is blind");
assert.deepEqual(findLeaks(files), []);
// Self-check: a launcher with no rm must be reported.
assert.equal(findLeaks([["x.mjs", 'spawn("c",[`--user-data-dir=${profile}`]);']]).length, 1);
console.log("h171 chrome profile cleanup gate passed");
