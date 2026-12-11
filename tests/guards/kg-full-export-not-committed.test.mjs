// Guard: the full-access KG export (#522) is never committed. It carries members- and curators-only
// columns (emails, onboarding state, provenance), so it lives in the git-ignored kg/export/full/.
// This fails if anything under that folder is tracked, if the ignore rule goes, or if a tracked file
// anywhere carries the export's marker triple or header (a copy moved somewhere else).
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const MARKERS = ["<https://brain-bbqs.org/id/export/full>", "# BBQS full-access export (#522)"];
const GRAPH_FILE = /\.(nt|nq|ttl|trig|jsonl|jsonld|sql|json)$/i;

/** Tracked files whose text carries a full-export marker. */
export function carriesMarker(files, readText) {
  return files.filter((f) => GRAPH_FILE.test(f)).filter((f) => {
    const text = readText(f);
    return text !== null && MARKERS.some((m) => text.includes(m));
  });
}

const tracked = () => execFileSync("git", ["ls-files", "-z"], { cwd: ROOT, encoding: "utf8", maxBuffer: 64 << 20 })
  .split("\0").filter(Boolean);
const readOrNull = (f) => { try { return readFileSync(join(ROOT, f), "utf8"); } catch { return null; } };

test("the marker check finds a copied full export and passes the anon one", () => {
  const files = { "kg/export/bbqs.ttl": "@prefix bbqs: <x> .", "data/copy.nt": `${MARKERS[0]} <p> "full" .`, "notes.md": MARKERS[1] };
  assert.deepEqual(carriesMarker(Object.keys(files), (f) => files[f]), ["data/copy.nt"]);
});

test("nothing under kg/export/full/ is tracked, and the folder stays ignored", () => {
  assert.deepEqual(tracked().filter((f) => f.startsWith("kg/export/full/")), []);
  assert.match(readFileSync(join(ROOT, ".gitignore"), "utf8"), /^kg\/export\/full\/$/m,
    ".gitignore must keep kg/export/full/ out of git");
});

test("no tracked file is a copy of the full export", () => {
  assert.deepEqual(carriesMarker(tracked(), readOrNull), [],
    "A full-access export is committed: remove it (git rm --cached) and keep it under kg/export/full/.");
});
