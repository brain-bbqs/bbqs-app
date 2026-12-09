// Guard: a PI removing a team member also takes away the Google Groups that removal un-justifies
// (#549 amendment, 2026-12-09), and the removal stays removed.
//
// WHY. offboard_member only REPORTS groups_to_remove; until this change nothing acted on it, so a
// removed member kept consortium@ and their wg-*@ lists (a test record offboarded 2026-09-11 was
// still in both three months later). Three rules keep the automatic removal safe:
//   1. young-investigators@ is additive-only (policy 2026-08-10): never removed automatically.
//   2. BBQS staff (admin/curator) keep their groups: their access comes from the staff role, not
//      the grant. Three of them sit as non-PI members on U24DA064429, their only grant.
//   3. group-audit no longer EXPECTS offboarded non-staff in any group, or Repair would add a
//      removed member straight back.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");
const POLICY = "supabase/functions/_shared/group-policy.ts";

test("the exit plan removes lapsed groups, keeps additive-only lists and staff access", async () => {
  assert.ok(existsSync(ROOT + POLICY), `${POLICY} must exist`);
  const { teamExitGroups } = await import(new URL(`../../${POLICY}`, import.meta.url).href);
  const lapsed = ["consortium@brain-bbqs.org", "pi@brain-bbqs.org",
    "young-investigators@brain-bbqs.org", "wg-devices@brain-bbqs.org"];

  const member = teamExitGroups(lapsed, { staff: false });
  assert.deepEqual(member.remove.sort(),
    ["consortium@brain-bbqs.org", "pi@brain-bbqs.org", "wg-devices@brain-bbqs.org"]);
  assert.deepEqual(member.keep.map((k) => k.group), ["young-investigators@brain-bbqs.org"]);

  const staff = teamExitGroups(lapsed, { staff: true });
  assert.deepEqual(staff.remove, []);
  assert.equal(staff.keep.length, lapsed.length);
});

test("group-audit takes its additive-only list from the shared policy", () => {
  const audit = read("supabase/functions/group-audit/index.ts");
  assert.match(audit, /import \{[^}]*ADDITIVE_ONLY_GROUPS[^}]*\} from "\.\.\/_shared\/group-policy\.ts"/);
  assert.doesNotMatch(audit, /const ADDITIVE_ONLY_GROUPS\s*=/, "a second copy of the policy can drift");
});

test("group-audit does not expect offboarded non-staff in any group", () => {
  const audit = read("supabase/functions/group-audit/index.ts");
  const builder = audit.match(/const expect: Record<string, Set<string>> = \{\};([\s\S]*?)\n    \/\/ Every address the KG knows/);
  assert.ok(builder, "expected-membership builder not found");
  assert.match(builder[1], /lapsed\(p\)[\s\S]*continue/, "offboarded non-staff must be skipped before add()");
  assert.match(audit, /onboarding_checklist/, "the audit must read the offboarded mark");
});

test("pi-team carries the plan out only after the offboard RPC succeeded", () => {
  const fn = read("supabase/functions/pi-team/index.ts");
  const offboard = fn.match(/if \(action === "offboard"\) \{([\s\S]*?)\n    \}\n/);
  assert.ok(offboard, "offboard branch not found");
  const body = offboard[1];
  const rpc = body.indexOf('rpc("pi_offboard_team_member"');
  const removal = body.indexOf("removeLapsedGroups(");
  assert.ok(rpc >= 0 && removal > rpc, "group removal must follow the PI-authorized RPC");
  assert.match(fn, /teamExitGroups\(/, "pi-team must decide removals through the shared plan");
});
