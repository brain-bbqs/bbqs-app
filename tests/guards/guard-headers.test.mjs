// Guard: every guard opens with a line that says what it guards, and the comment under that line
// says why it exists.
//
// WHY (2026-12-08). The Graph Inspector's Guards tab is built from the guards themselves
// (kg/guards.py reads this directory): the "// Guard: ..." line at the top of a file is what the
// tab says that guard is for, and the comment block under it, up to the first line of code, is why
// it exists. Seven guards opened with something else: a preamble for the whole suite, a comment
// below the imports, or no header at all. The tab had to list them as "does not say what it guards",
// and someone opening the file had to read the code to find out. A file check is free.
//
// It also checks what the tab cannot see for itself. The tab reads a byte that is not UTF-8 as
// U+FFFD and drops a byte-order mark, so a badly saved guard would still show, garbled; here it
// fails. And a guard kg/guards.py files under an area (AREA_OF) by a name that no longer exists
// is an entry nobody sees, while the renamed guard quietly loses its area.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const DIR = fileURLToPath(new URL(".", import.meta.url));
const REPO = join(DIR, "..", "..");
const guards = readdirSync(DIR).filter((f) => f.endsWith(".test.mjs")).sort();

// The tab reads a file that is not UTF-8 as best it can (a bad byte becomes U+FFFD) and drops a
// byte-order mark, so one badly saved file cannot take it down; this guard is where both fail.
// ignoreBOM keeps the mark in the text, where the check below can see it.
const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
function decode(bytes) {
  try {
    return utf8.decode(bytes);
  } catch {
    return null;
  }
}
const read = (f) => (decode(readFileSync(join(DIR, f))) ?? "").replace(/\r\n/g, "\n");

/** The comment lines a file opens with, up to the first line that is not a comment. Indentation
 *  is spaces and tabs only, as kg/guards.py's comment_header reads it: JavaScript's \s would also
 *  take a no-break space or a byte-order mark, which the tab does not. */
function header(src) {
  const lines = [];
  for (const line of src.split("\n")) {
    if (!/^[ \t]*\/\//.test(line)) break;
    lines.push(line.replace(/^[ \t]*\/\/ ?/, ""));
  }
  return lines;
}

test("the header reader stops at the first line of code", () => {
  assert.deepEqual(header("// Guard: a.\n//\n// why\nimport x from 'y';\n// later\n"), ["Guard: a.", "", "why"]);
  assert.deepEqual(header("import x from 'y';\n// Guard: too late\n"), []);
  assert.deepEqual(header("\t  // Guard: indented\n"), ["Guard: indented"]);
  assert.deepEqual(header("\u00a0// Guard: after a no-break space\n"), []);
  assert.deepEqual(header("\ufeff// Guard: after a byte-order mark\n"), []);
});

test("the decoder refuses a byte that is not UTF-8 and keeps a byte-order mark", () => {
  assert.equal(decode(Buffer.from([0x2f, 0x2f, 0x20, 0x63, 0x61, 0x66, 0xe9])), null);   // "// caf" + Latin-1 e-acute
  assert.equal(decode(Buffer.from([0xef, 0xbb, 0xbf, 0x2f, 0x2f])), "\ufeff//");
});

test("every guard is UTF-8, without a byte-order mark", () => {
  const bad = guards.flatMap((f) => {
    const src = decode(readFileSync(join(DIR, f)));
    if (src === null) return [`${f} (not UTF-8)`];
    return src.startsWith("\ufeff") ? [`${f} (starts with a byte-order mark)`] : [];
  });
  assert.deepEqual(bad, [], `save these guards as UTF-8 without a byte-order mark: ${bad.join(", ")}`);
});

test("every guard's first line says what it guards", () => {
  const bad = guards.filter((f) => !/^Guard: \S/.test((header(read(f))[0] || "").trim()));
  assert.deepEqual(bad, [], `these guards do not open with "// Guard: <what it guards>": ${bad.join(", ")}`);
});

test("every guard says why it exists, under that line", () => {
  // The first line may wrap; the "why" is any non-empty comment line after the first paragraph,
  // which ends at the first blank comment line (kg/guards.py's split_header).
  const bad = guards.filter((f) => {
    const h = header(read(f));
    const gap = h.findIndex((line) => !line.trim());
    return gap === -1 || !h.slice(gap + 1).some((line) => line.trim());
  });
  assert.deepEqual(bad, [], `these guards say what they guard but not why they exist: ${bad.join(", ")}`);
});

/** The name -> area pairs of a Python dict literal `NAME = { ... }` in kg/guards.py. */
function pyDict(src, name) {
  const start = src.indexOf(`\n${name} = {`);
  assert.notEqual(start, -1, `kg/guards.py no longer defines ${name}`);
  const body = src.slice(start, src.indexOf("\n}", start));
  return [...body.matchAll(/"([^"\n]+)":\s*"([^"\n]*)"/g)].map((m) => [m[1], m[2]]);
}

test("every guard the tab files under an area exists, and so does the area", () => {
  // The tab files each guard under an area by its name (kg/guards.py's AREA_OF). A guard with no
  // entry is listed under "Not filed under an area yet", which is honest; an entry whose guard was
  // renamed or removed is not seen by anyone, and the renamed guard quietly loses its area.
  const src = readFileSync(join(REPO, "kg", "guards.py"), "utf8");
  const areas = new Set(pyDict(src, "AREAS").map(([key]) => key));
  const filed = pyDict(src, "AREA_OF");
  assert.ok(filed.length > 0, "found no entries in AREA_OF: has its form changed?");
  const names = new Set(guards.map((f) => f.replace(/\.test\.mjs$/, "")));
  const gone = filed.filter(([guard]) => !names.has(guard)).map(([guard]) => guard);
  assert.deepEqual(gone, [], `AREA_OF in kg/guards.py files guards that do not exist: ${gone.join(", ")}`);
  const unknown = filed.filter(([, area]) => !areas.has(area)).map(([guard, area]) => `${guard}: ${area}`);
  assert.deepEqual(unknown, [], `AREA_OF in kg/guards.py names areas that AREAS does not have: ${unknown.join(", ")}`);
});
