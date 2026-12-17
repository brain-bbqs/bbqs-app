// Guard: the Graph Inspector's page and kg/sync.py give every database value the same fingerprint.
//
// WHY (2026-12-15). The Sync tab finds what changed in the database since the graph was exported.
// kg/sync.py (Python) records a fingerprint of every database value it read; the page
// (kg/browser/template.html, JavaScript) reads the rows again, fingerprints them and compares.
// That is one set of rules written twice, in languages that part ways wherever they are left to
// themselves: how a number prints (1e-07, 1e-7), what a string's length counts, how text sorts.
// If the two sides ever encode a value differently, every such value reads as changed, or a real
// change reads as unchanged, and nothing else would notice: each side still runs on its own.
//
// The fixture is what kg/sync.py gives for each value, and kg/test_sync.py holds the Python side to
// the same file, so the two sides are held equal through it. Its values reach every rule. The ones
// that look odd are each there for one way the two sides could part:
//   1e400, -1e400, the 310-digit integer     past a double: both sides write "inf", without a sign
//   [U+FFFF U+FFFF, an emoji]                orders one way by UTF-16 unit, the other by code point
//   ["a", "B"], the keys a, "a b", ab, B     capitals first, and a key before the keys it starts
// Both sides also name the scheme, checked here, so that a change to either has to touch the name
// on both.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");

const SCHEME = "enc1/fnv1a32-utf16";
const TEMPLATE = "kg/browser/template.html";
const VECTORS = JSON.parse(read("tests/guards/fixtures/kg-sync-vectors.json"));

/** The page's fingerprint functions: the block between the two markers, run with nothing else of
 *  the page around it, so it cannot lean on anything outside itself. */
function page() {
  const src = read(TEMPLATE);
  const marks = [...src.matchAll(/^\/\/ <\/?sync-fingerprint>$/gm)];
  assert.deepEqual(marks.map((m) => m[0]), ["// <sync-fingerprint>", "// </sync-fingerprint>"],
    `${TEMPLATE} must hold these two marker lines, once each, in this order`);
  const block = src.slice(marks[0].index + marks[0][0].length, marks[1].index);
  return vm.runInNewContext(`${block}\n({ SYNC_SCHEME, syncEnc, syncPrint, syncEmpty });`);
}

test("the page fingerprints every vector as kg/sync.py does", () => {
  const { syncEnc, syncPrint, syncEmpty } = page();
  // A vector dropped is a rule nobody checks, and an empty fixture would pass.
  assert.ok(VECTORS.length >= 101, `the fixture is down to ${VECTORS.length} vectors`);
  const bad = VECTORS.flatMap((v, i) => {
    const got = { enc: syncEnc(v.value), print: syncPrint(v.value), empty: syncEmpty(v.value) };
    return Object.keys(got).filter((k) => got[k] !== v[k]).map((k) =>
      `vector ${i} ${JSON.stringify(v.enc)}: ${k} is ${JSON.stringify(got[k])} on the page, ${JSON.stringify(v[k])} in the fixture`);
  });
  assert.deepEqual(bad, [], `the block in ${TEMPLATE} and kg/sync.py no longer fingerprint these values alike`);
});

test("the page and kg/sync.py name the same scheme", () => {
  assert.equal(page().SYNC_SCHEME, SCHEME, `the block in ${TEMPLATE} must declare SYNC_SCHEME as "${SCHEME}"`);
  assert.ok(read("kg/sync.py").split("\n").includes(`SCHEME = "${SCHEME}"`),
    `kg/sync.py must hold the line SCHEME = "${SCHEME}": when the rules change, the page's block, its SYNC_SCHEME and the fixture change with them`);
});
