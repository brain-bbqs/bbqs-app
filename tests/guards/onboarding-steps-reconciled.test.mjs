// Guard: every onboarding step is closed by live state, or is exempt for a stated reason.
//
// WHY. Each checklist step was a flag only a person could set, so it went stale as soon as the real
// system moved on. On 2026-11-30 all 44 people in the onboarding pipeline were "stuck": 37 of 39
// open Slack steps belonged to people already in Slack, and every open Google Group step belonged to
// someone already in the group. reconcile_onboarding_steps() now closes steps from the systems of
// record. A step onboard_member starts seeding that the reconciler does not know about would go
// stale the same way, so it has to be added to one list or the other.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const MIG = "supabase/migrations/";
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");

/** The newest migration that (re)defines a function, and that definition's body. */
function latestDefinition(fn) {
  const re = new RegExp(`CREATE OR REPLACE FUNCTION public\\.${fn}\\(([\\s\\S]*?)\\n\\$(?:\\w*)\\$;`);
  const files = readdirSync(ROOT + MIG).filter((f) => f.endsWith(".sql")).sort();
  for (const f of files.reverse()) {
    const m = read(MIG + f).match(re);
    if (m) return { file: f, body: m[1] };
  }
  return null;
}

const EXEMPT = {
  pre_check: "metadata: the pre-flight conflict check, done before the record exists",
  kg_created: "done by onboard_member itself when it creates the record",
  wg_groups: "optional: never blocks completion (onboarding_required_open)",
};

test("every step onboard_member seeds is reconciled from live state or exempt", () => {
  const onboard = latestDefinition("onboard_member");
  assert.ok(onboard, "no definition of public.onboard_member found");
  const seeded = new Set(
    [...onboard.body.matchAll(/'([a-z_]+)'\s*,\s*'(?:done|not_started|pending|queued|skipped)'/g)].map((m) => m[1]),
  );
  assert.ok(seeded.size >= 6, `parsed only ${seeded.size} seeded steps from ${onboard.file}`);

  const rec = latestDefinition("reconcile_onboarding_steps");
  assert.ok(rec, "no definition of public.reconcile_onboarding_steps found");
  const reconciled = new Set([
    ...[...rec.body.matchAll(/jsonb_build_object\('([a-z_]+)',\s*'(?:done|skipped)'\)/g)].map((m) => m[1]),
    ...[...(rec.body.match(/FOREACH _k IN ARRAY ARRAY\[([^\]]*)\]/)?.[1] ?? "").matchAll(/'([a-z_]+)'/g)].map((m) => m[1]),
  ]);

  const uncovered = [...seeded].filter((k) => !reconciled.has(k) && !(k in EXEMPT)).sort();
  assert.deepEqual(uncovered, [],
    `onboard_member (${onboard.file}) seeds steps nothing closes from live state: ${uncovered.join(", ")}. ` +
    `Add a rule to reconcile_onboarding_steps or an exemption here.`);
});

// Once the reconciler closed the pending steps, people whose only open step was not_started and who
// had no grant fell out of onboarding_pipeline: never completed, never stuck, invisible. base already
// limits the view to people who began onboarding, so the final SELECT must not filter again.
test("onboarding_pipeline lists everyone whose onboarding is open", () => {
  const files = readdirSync(ROOT + MIG).filter((f) => f.endsWith(".sql")).sort().reverse();
  for (const f of files) {
    const sql = read(MIG + f);
    const at = sql.lastIndexOf("CREATE OR REPLACE VIEW public.onboarding_pipeline");
    if (at < 0) continue;
    const view = sql.slice(at, sql.indexOf(";\n", at));
    const tail = view.slice(view.lastIndexOf("JOIN steps"));
    assert.doesNotMatch(tail, /\bWHERE\b/i,
      `${f}: onboarding_pipeline filters its final SELECT, hiding people with open steps: ${tail.trim()}`);
    return;
  }
  assert.fail("no definition of public.onboarding_pipeline found");
});
