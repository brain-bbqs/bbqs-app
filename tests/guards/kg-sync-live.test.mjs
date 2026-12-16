// Guard: the Graph Inspector's live check reads what kg/sync.py records, and reports each change as that change.
//
// WHY (2026-12-16). Opened in the claude.ai artifact viewer, the Sync tab can read the database again
// through a curator's connector and say what changed since the graph was measured. It does so by
// comparing the rows it reads with the fingerprints kg/sync.py recorded (`live`). The two sides are
// written in two languages and nothing at run time checks one against the other: a column read in
// another order, a status read from the wrong place or a row counted on the wrong side would show a
// curator changes that never happened, or hide real ones, and the page would still look fine.
//
// The fixture is what kg/sync.py writes for a small invented database, and kg/test_sync.py holds the
// Python side to the same file. This guard runs the page's <sync-live> block, with the fingerprint
// block it uses and nothing else, on those rows read again unchanged and then with one change at a
// time, and checks that each is reported as exactly that change and nothing more.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");

const TEMPLATE = "kg/browser/template.html";
const FIX = JSON.parse(read("tests/guards/fixtures/kg-sync-live.json"));
const SINCE = Date.parse(FIX.measured_at);

/** The two marked blocks of the page, run with nothing else of the page around them. */
function page() {
  const src = read(TEMPLATE);
  const block = (name) => {
    const marks = [...src.matchAll(new RegExp(`^// </?${name}>$`, "gm"))];
    assert.deepEqual(marks.map((m) => m[0]), [`// <${name}>`, `// </${name}>`],
      `${TEMPLATE} must hold these two marker lines, once each, in this order`);
    return src.slice(marks[0].index + marks[0][0].length, marks[1].index);
  };
  return vm.runInNewContext(`${block("sync-fingerprint")}\n${block("sync-live")}\n({ syncCompare, syncReaches, syncFed, syncMayChange });`);
}
const P = page();

const rows = (name) => structuredClone(FIX.rows[name]);
const byKey = (list, key) => list.find((r) => r.id === key);
/** What a comparison reports, in a form two can be compared in (and out of the block's realm). */
const what = (d) => JSON.parse(JSON.stringify({
  added: d.added.map((e) => e.key), removed: d.removed.map((e) => e.key),
  hidden: d.hidden.map((e) => e.key), unhidden: d.unhidden.map((e) => e.key),
  cells: d.cells.map((c) => `${c.key}.${c.col}`), notPublic: d.notPublic,
}));
const NOTHING = { added: [], removed: [], hidden: [], unhidden: [], cells: [], notPublic: 0 };
const compare = (name, list) => P.syncCompare(FIX.tables[name], list, SINCE);

// A row of each kind, picked from the fixture by what the build recorded for it.
const JOBS = FIX.tables.public_jobs, DS = FIX.tables.dandisets;
const statusOf = (t, key, col) => t.rows[key].split("|")[1][t.cols.indexOf(col)];
const IN_SYNC_JOB = Object.keys(JOBS.rows).find((k) => statusOf(JOBS, k, "job_type") === "i");
const HIDDEN_DS = FIX.rows.dandisets.find((r) => r.hidden === true).id;
const SHOWN_DS = FIX.rows.dandisets.find((r) => r.hidden !== true && statusOf(DS, r.id, "name") === "i").id;
// A job whose kind the database emptied while the graph still holds one: behind, with nothing in it.
const EMPTIED_JOB = FIX.rows.public_jobs.find((r) => r.job_type == null && statusOf(JOBS, r.id, "job_type") === "s").id;

test("the fixture still has every kind of row the guard needs", () => {
  assert.ok(IN_SYNC_JOB && HIDDEN_DS && SHOWN_DS && EMPTIED_JOB,
    "kg-sync-live.json lost a job in sync, a hidden dataset, a shown one or an emptied cell");
  assert.equal(JOBS.created, "created_at");
  assert.equal(FIX.tables.species_aliases.key, null);
  assert.ok(FIX.lines.public_jobs.columns.description.not_exported > 0, "public_jobs.description should be a column the graph never carries");
});

test("the rows read again unchanged are no change, and the figures are the build's", () => {
  for (const name of Object.keys(FIX.tables)) {
    const d = compare(name, rows(name)), line = FIX.lines[name];
    assert.deepEqual(what(d), NOTHING, `${name}: the same rows read as a change`);
    if (line.cells != null) assert.deepEqual([d.total, d.inSync], [line.cells, line.in_sync], `${name}: the figures differ from the build's`);
  }
});

test("a changed fact cell is that cell, reaches the graph, and is no longer in sync", () => {
  const now = rows("public_jobs");
  byKey(now, IN_SYNC_JOB).job_type = "faculty-changed";
  const d = compare("public_jobs", now);
  assert.deepEqual(what(d), { ...NOTHING, cells: [`${IN_SYNC_JOB}.job_type`] });
  assert.equal(d.cells[0].value, "faculty-changed");
  assert.equal(P.syncReaches(FIX.lines.public_jobs, d.cells[0]), true);
  assert.deepEqual([d.total, d.inSync], [FIX.lines.public_jobs.cells, FIX.lines.public_jobs.in_sync - 1]);
  assert.deepEqual([...P.syncFed(FIX.lines.public_jobs, d)], FIX.lines.public_jobs.columns.job_type.slots);
});

test("a changed structural column is that column and reaches the graph", () => {
  const now = rows("public_jobs");
  byKey(now, IN_SYNC_JOB).organization_id = "00000000-0000-4000-8000-0000000009ff";
  const d = compare("public_jobs", now);
  assert.deepEqual(what(d), { ...NOTHING, cells: [`${IN_SYNC_JOB}.organization_id`] });
  assert.equal(P.syncReaches(FIX.lines.public_jobs, d.cells[0]), true);
  assert.deepEqual([d.total, d.inSync], [FIX.lines.public_jobs.cells, FIX.lines.public_jobs.in_sync]);
});

test("a column the graph never carries is neither read nor fingerprinted, and its facts count as they were", () => {
  // Its fingerprint would keep its value; so a change in it cannot be seen, and the page must not claim one.
  assert.ok(!JOBS.cols.includes("description") && !JOBS.path.includes("description"));
  const now = rows("public_jobs");
  byKey(now, IN_SYNC_JOB).description = "Rewritten since";
  const d = compare("public_jobs", now);
  assert.deepEqual(what(d), NOTHING);
  assert.deepEqual([d.total, d.inSync], [FIX.lines.public_jobs.cells, FIX.lines.public_jobs.in_sync]);
});

test("a cell the database emptied stays behind while it is empty, and a value back in it is still behind", () => {
  const now = rows("public_jobs");
  byKey(now, EMPTIED_JOB).job_type = "engineer";
  const d = compare("public_jobs", now);
  assert.deepEqual(what(d), { ...NOTHING, cells: [`${EMPTIED_JOB}.job_type`] });
  assert.deepEqual([d.total, d.inSync], [FIX.lines.public_jobs.cells, FIX.lines.public_jobs.in_sync]);
});

test("a row created after the measurement is added; one created before is one the public key could not read", () => {
  const fresh = { ...rows("public_jobs")[0], id: "10000000-0000-4000-8000-0000000009a1", created_at: new Date(SINCE + 3600e3).toISOString() };
  let d = compare("public_jobs", [...rows("public_jobs"), fresh]);
  assert.deepEqual(what(d), { ...NOTHING, added: [fresh.id] });
  assert.ok(d.total > FIX.lines.public_jobs.cells && d.inSync === FIX.lines.public_jobs.in_sync, "an added row's facts count, none in sync");
  assert.deepEqual([...P.syncFed(FIX.lines.public_jobs, d)].sort(),
    [...FIX.lines.public_jobs.feeds.slots, ...FIX.lines.public_jobs.classes].sort());

  const old = { ...fresh, created_at: new Date(SINCE - 86400e3).toISOString() };
  d = compare("public_jobs", [...rows("public_jobs"), old]);
  assert.deepEqual(what(d), { ...NOTHING, notPublic: 1 });
  assert.deepEqual([d.total, d.inSync], [FIX.lines.public_jobs.cells, FIX.lines.public_jobs.in_sync]);
});

test("a row gone from the database is removed", () => {
  const d = compare("public_jobs", rows("public_jobs").filter((r) => r.id !== IN_SYNC_JOB));
  assert.deepEqual(what(d), { ...NOTHING, removed: [IN_SYNC_JOB] });
  assert.ok(d.total < FIX.lines.public_jobs.cells);
});

test("a row hidden since is now hidden, and its facts leave the figures", () => {
  const now = rows("dandisets");
  byKey(now, SHOWN_DS).hidden = true;
  const d = compare("dandisets", now);
  assert.deepEqual(what(d), { ...NOTHING, hidden: [SHOWN_DS] });
  assert.ok(d.total < FIX.lines.dandisets.cells && d.inSync < FIX.lines.dandisets.in_sync);
});

test("a row no longer hidden is reported as such", () => {
  const now = rows("dandisets");
  byKey(now, HIDDEN_DS).hidden = false;
  assert.deepEqual(what(compare("dandisets", now)), { ...NOTHING, unhidden: [HIDDEN_DS] });
});

test("a row hidden then and now is left out, whatever changed in it", () => {
  const now = rows("dandisets");
  byKey(now, HIDDEN_DS).name = "Renamed while hidden";
  const d = compare("dandisets", now);
  assert.deepEqual(what(d), NOTHING);
  assert.deepEqual([d.total, d.inSync], [FIX.lines.dandisets.cells, FIX.lines.dandisets.in_sync]);
  assert.deepEqual(what(compare("dandisets", rows("dandisets").filter((r) => r.id !== HIDDEN_DS))), NOTHING,
    "a hidden row was never in the graph, so its removal is no change");
});

test("a table with no key: a row added and a row removed are counted as such", () => {
  const now = rows("species_aliases");
  const extra = { ...now[0], alias: "m. musculus" };
  assert.deepEqual(what(compare("species_aliases", [...now, extra])), { ...NOTHING, added: [null] });
  assert.deepEqual(what(compare("species_aliases", now.slice(1))), { ...NOTHING, removed: [null] });
});

test("a question may change when its terms meet what a change feeds", () => {
  const qs = [{ id: "A", terms: ["Job", "job_type"] }, { id: "B", terms: ["Dataset", "name"] }];
  assert.deepEqual([...P.syncMayChange(new Set(["job_type"]), qs)].map((q) => q.id), ["A"]);
  assert.equal(P.syncMayChange(new Set(), qs).length, 0);
});
