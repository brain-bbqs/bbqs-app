// Guard: the administrative_assistant grant role behaves the same on every surface.
//
// WHY. Decided 2026-12-17: an administrative assistant answers a grant's BBQS email. They are copied on
// the PIs' onboarding and questionnaire reminders, a PI may add them from My team, and they join no
// mailing list unless the PI adds them. That spans SQL, two group-sync functions, pi-team and the
// reminder; if one surface forgets the role, the assistant is silently put on consortium@ by one
// function and flagged for removal by another, or the PI's reminders stop copying them.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");
const POLICY = "supabase/functions/_shared/group-policy.ts";
const migrations = readdirSync(ROOT + "supabase/migrations/").filter((f) => f.endsWith(".sql")).sort();

function latestDefinition(fn) {
  const re = new RegExp(`CREATE OR REPLACE FUNCTION public\\.${fn}\\(([\\s\\S]*?)\\n\\$(?:\\w*)\\$;`);
  for (const f of [...migrations].reverse()) {
    const m = read("supabase/migrations/" + f).match(re);
    if (m) return { file: f, body: m[1] };
  }
  return null;
}

test("consortium@ is everyone's default except an assistant-only roster", async () => {
  const { consortiumByDefault, ADMIN_ASSISTANT_ROLE } = await import(new URL(`../../${POLICY}`, import.meta.url).href);
  assert.equal(ADMIN_ASSISTANT_ROLE, "administrative_assistant");
  assert.equal(consortiumByDefault([]), true, "no roster rows (NIH staff, unlinked members) keeps the default");
  assert.equal(consortiumByDefault(["administrative_assistant"]), false);
  assert.equal(consortiumByDefault(["Administrative_Assistant ", "administrative_assistant"]), false);
  assert.equal(consortiumByDefault(["administrative_assistant", "postdoc"]), true, "another role on any grant keeps the default");
});

test("both group-sync surfaces decide consortium@ through the shared rule", () => {
  for (const f of ["supabase/functions/sync-member-groups/index.ts", "supabase/functions/group-audit/index.ts"]) {
    const src = read(f);
    assert.match(src, /import \{[^}]*consortiumByDefault[^}]*\} from "\.\.\/_shared\/group-policy\.ts"/, `${f} must import the shared rule`);
    assert.match(src, /consortiumByDefault\(/, `${f} must use it`);
  }
  const sync = read("supabase/functions/sync-member-groups/index.ts");
  assert.doesNotMatch(sync, /^\s*await addMember\(email, GROUPS\.consortium, token\);/m,
    "sync-member-groups adds everyone to consortium@ unconditionally");
  const audit = read("supabase/functions/group-audit/index.ts");
  assert.match(audit, /group === CONSORTIUM && consortiumOptional\.has\(e\)/,
    "group-audit must neither expect nor propose removing an assistant a PI put on consortium@");
});

test("onboard_member gives an assistant no list or Slack step, and a PI may add one", () => {
  const onboard = latestDefinition("onboard_member");
  assert.match(onboard.body, /WHEN 'administrative_assistant' THEN 'administrative_assistant'/);
  assert.match(onboard.body, /_role_n = 'administrative_assistant' THEN _seed := _seed - 'consortium_group' - 'slack'/,
    `${onboard.file}: an assistant's checklist would wait on a mailing list they are not meant to join`);
  const pi = latestDefinition("pi_onboard_team_member");
  assert.match(pi.body, /_role_n NOT IN \([^)]*'administrative_assistant'/, `${pi.file}: a PI cannot add an assistant`);
});

test("a PI's reminders copy the grant's assistants, found from the roster", () => {
  const fn = latestDefinition("admin_assistants_for");
  assert.ok(fn, "no definition of public.admin_assistants_for");
  assert.match(fn.body, /public\.is_pi_role\(pi\.role\)/, "only a PI's grants count");
  assert.match(fn.body, /aa\.role = 'administrative_assistant'/);
  const grants = migrations.map((f) => read("supabase/migrations/" + f)).join("\n");
  assert.match(grants, /REVOKE ALL ON FUNCTION public\.admin_assistants_for\(text\) FROM PUBLIC, anon, authenticated;/,
    "it returns other people's addresses, so only the service role may call it");

  const reminder = read("supabase/functions/send-onboarding-reminder/index.ts");
  assert.match(reminder, /rpc\/admin_assistants_for/);
  assert.match(reminder, /\.\.\.\(cc\.length \? \{ cc \} : \{\}\)/, "the reminder must pass the assistants as cc");
});

test("pi-team changes consortium@ only for an assistant on the caller's own grant", () => {
  const fn = read("supabase/functions/pi-team/index.ts");
  const branch = fn.match(/if \(action === "lists" \|\| action === "set_list"\) \{([\s\S]*?)\n    \}\n/);
  assert.ok(branch, "pi-team has no lists/set_list branch");
  const body = branch[1];
  assert.ok(body.indexOf("await teams()") >= 0 && body.indexOf("await teams()") < body.indexOf("addGroupMember("),
    "the caller's PI teams must be read before any list change");
  assert.match(body, /m\.role === ADMIN_ASSISTANT_ROLE/, "only administrative assistants may be changed here");
  assert.match(body, /CONSORTIUM_GROUP/);
});
