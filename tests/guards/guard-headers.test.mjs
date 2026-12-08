// Guard: every guard opens with a line that says what it guards, and the comment under that line
// says why it exists.
//
// WHY (2026-12-08). The Graph Inspector's Guards tab is built from the guards themselves
// (kg/guards.py reads this directory): the "// Guard: ..." line at the top of a file is what the
// tab says that guard is for, and the comment block under it, up to the first line of code, is why
// it exists. Seven guards opened with something else: a preamble for the whole suite, a comment
// below the imports, or no header at all. The tab had to list them as "does not say what it guards",
// and someone opening the file had to read the code to find out. A file check is free.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const DIR = fileURLToPath(new URL(".", import.meta.url));
const guards = readdirSync(DIR).filter((f) => f.endsWith(".test.mjs")).sort();
const read = (f) => readFileSync(join(DIR, f), "utf8").replace(/\r\n/g, "\n");

/** The comment lines a file opens with, up to the first line that is not a comment. */
function header(src) {
  const lines = [];
  for (const line of src.split("\n")) {
    if (!/^\s*\/\//.test(line)) break;
    lines.push(line.replace(/^\s*\/\/ ?/, ""));
  }
  return lines;
}

test("the header reader stops at the first line of code", () => {
  assert.deepEqual(header("// Guard: a.\n//\n// why\nimport x from 'y';\n// later\n"), ["Guard: a.", "", "why"]);
  assert.deepEqual(header("import x from 'y';\n// Guard: too late\n"), []);
});

test("every guard's first line says what it guards", () => {
  const bad = guards.filter((f) => !/^Guard: \S/.test(header(read(f))[0] || ""));
  assert.deepEqual(bad, [], `these guards do not open with "// Guard: <what it guards>": ${bad.join(", ")}`);
});

test("every guard says why it exists, under that line", () => {
  // The first line may wrap; the "why" is any non-empty comment line after the first paragraph.
  const bad = guards.filter((f) => {
    const h = header(read(f));
    const gap = h.indexOf("");
    return gap === -1 || !h.slice(gap).some((line) => line.trim());
  });
  assert.deepEqual(bad, [], `these guards say what they guard but not why they exist: ${bad.join(", ")}`);
});
