// Guard: the weekly KG re-export workflow reads with the public key only, never builds a page with
// the internal records or raises the baseline, pushes nothing but kg/reexport, and measures before it exports.
//
// WHY (#583). .github/workflows/kg-reexport.yml runs unattended every week with a token that can
// push and open PRs. What it commits is the export, its round-trip and quality JSON, and the
// committed Inspector page, and the page embeds every fact it is given: one non-empty SUPABASE_KEY
// would commit what only a stronger key can read, and one meeting-records flag would commit the
// working-group notes. The baseline (kg/quality_baseline.json) is how the `kg` gate catches data
// drift, so a bot that raised it would silence the very signal the PR exists to carry. The token
// can push anywhere the bot may, so the only branch it touches is the fixed kg/reexport. And the
// Sync figure has to measure the export dev already had: measured after the overwrite, a fresh
// export is trivially in sync and the PR would always report nothing behind.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
// KG_REEXPORT_WORKFLOW lets the RED proof point this guard at a broken copy.
const FILE = process.env.KG_REEXPORT_WORKFLOW || ROOT + ".github/workflows/kg-reexport.yml";
const src = readFileSync(FILE, "utf8").replace(/\r\n/g, "\n");
// Comment lines dropped, for the checks that read what runs rather than what is said about it.
const code = src.split("\n").filter((l) => !/^\s*#/.test(l)).join("\n");

test("it never sets a non-empty SUPABASE_KEY", () => {
  const sets = [...code.matchAll(/\bSUPABASE_KEY\b\s*[:=]\s*([^\n]*)/g)].map((m) => m[1].replace(/\s+#.*$/, "").trim());
  assert.ok(sets.length >= 1, "the job must pin SUPABASE_KEY to \"\" (publish.yml does): an inherited key would be used");
  for (const v of sets) assert.match(v, /^(""|'')$/, `SUPABASE_KEY is set to ${v}: public-key reads only`);
  assert.doesNotMatch(code, /secrets\.SUPABASE|SERVICE_ROLE/i, "the workflow reaches for a stronger Supabase key");
});

test("it never builds a page with the internal records or raises the baseline", () => {
  // The whole file, comments included, as inspector-internal-data does: a flag in a comment is one edit from running.
  assert.doesNotMatch(src, /--internal\b/, "kg-reexport.yml passes the meeting-records flag to kg/quality.py");
  assert.doesNotMatch(src, /--update-baseline\b/, "kg-reexport.yml raises kg/quality_baseline.json; that stays a human change");
  assert.doesNotMatch(code, /quality_baseline\.json/, "kg-reexport.yml touches kg/quality_baseline.json");
});

test("it pushes only the fixed kg/reexport branch, and its own token cannot write", () => {
  const pushes = [...code.matchAll(/\bgit\s+push\b[^\n]*/g)].map((m) => m[0].trim());
  assert.ok(pushes.length >= 1, "no git push found: the workflow no longer opens its PR");
  for (const p of pushes) {
    assert.match(p, /^git push (--force|-f|--force-with-lease) origin kg\/reexport$/, `unexpected push: ${p}`);
  }
  for (const m of code.matchAll(/\bBRANCH:\s*(\S+)/g)) assert.equal(m[1], "kg/reexport", "BRANCH must be kg/reexport");
  assert.doesNotMatch(code, /\bgit\s+switch\b(?![^\n]*"\$BRANCH")/, "git switch to something other than $BRANCH");
  const perms = code.match(/^permissions:\n((?:[ \t]+\S[^\n]*\n)+)/m);
  assert.ok(perms, "top-level permissions block missing");
  assert.deepEqual(perms[1].trim().split(/\n\s*/), ["contents: read"],
    "GITHUB_TOKEN gets contents: read only; every write goes through KG_REEXPORT_TOKEN");
});

test("it measures the committed export before the export overwrites it", () => {
  const measure = code.search(/kg\/sync\.py kg\/export\/bbqs\.ttl\b/);
  const exp = code.search(/kg\/export\.py\b/);
  assert.ok(measure >= 0, "kg/sync.py must measure the committed kg/export/bbqs.ttl");
  assert.ok(exp >= 0, "kg/export.py is not run");
  assert.ok(measure < exp, "kg/sync.py runs after kg/export.py: it would measure the new export, trivially in sync");
});
