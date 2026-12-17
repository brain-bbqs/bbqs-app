// Guard: a questionnaire import closes its onboarding step, and migrations stay ASCII.
//
// WHY. U01MH144347's response was imported on 2026-08-26, but the onboarding step is decided from
// questionnaire_submitted_by, which that import never wrote. The contact PI stayed "stuck" and was
// sent reminders for 130 days. The same import also reached the database through a clipboard that
// decoded UTF-8 as Windows-1252 (PowerShell 5.1 Get-Content without -Encoding), so an em dash in the
// PI's answer was stored as three characters.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const MIG = "supabase/migrations/";
const migrations = readdirSync(ROOT + MIG).filter((f) => f.endsWith(".sql")).sort();
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");

function latestDefinition(fn) {
  const re = new RegExp(`CREATE OR REPLACE FUNCTION public\\.${fn}\\(([\\s\\S]*?)\\n\\$(?:\\w*)\\$;`);
  for (const f of [...migrations].reverse()) {
    const m = read(MIG + f).match(re);
    if (m) return { file: f, body: m[1] };
  }
  return null;
}

test("import_questionnaire_response closes the questionnaire step itself", () => {
  const imp = latestDefinition("import_questionnaire_response");
  assert.ok(imp, "no definition of public.import_questionnaire_response");
  assert.match(imp.body, /reconcile_onboarding_steps\(/,
    `${imp.file}: an import must close the step it satisfies, not leave it to set_onboarding_step`);
});

test("re-importing a response already on record can attribute it", () => {
  const imp = latestDefinition("import_questionnaire_response");
  assert.match(imp.body, /'questionnaire_submitted_by', _resp/, `${imp.file}: no write of questionnaire_submitted_by`);
  // 20261028120000 nested the attribution inside "the call filled an empty field".
  const onlyWhenWriting = /IF coalesce\(array_length\(_written, 1\), 0\) > 0 THEN\s+IF NOT public\.jsonb_is_answered\(_current -> 'questionnaire_submitted_by'\)/;
  assert.ok(!onlyWhenWriting.test(imp.body),
    `${imp.file}: attribution is written only when the call fills an empty field, so a response ` +
    "imported before attribution existed can never be attributed");
});

test("migrations from 2026-12-17 on are pure ASCII", () => {
  const bad = migrations
    .filter((f) => f >= "20261217")
    .flatMap((f) => read(MIG + f).split("\n").map((line, i) => ({ f, n: i + 1, line })))
    .filter(({ line }) => /[^\x00-\x7F]/.test(line))
    .map(({ f, n }) => `${f}:${n}`);
  assert.deepEqual(bad, [],
    "non-ASCII in a migration is mangled by any clipboard that guesses the encoding; " +
    "write it as E'\\u2014' and keep the file ASCII");
});
