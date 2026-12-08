// Guard: the boundaries of PI team management (#549).
//
// WHY. PIs add and remove members of their own grant's team through pi_onboard_team_member and
// pi_offboard_team_member, which reuse the admin-only onboard_member / offboard_member by setting
// app.pi_team_grant for the call. Three things keep that from becoming a way around the BBQS team:
//   1. "PI" means one role set everywhere. is_pi_role is the same set as role_owns_questionnaire
//      (and pi@); if they drift, someone gains or loses team control on a grant without anyone
//      deciding it. That kind of duplicated vocabulary drifting is how #283 happened.
//   2. No role a PI can give is a PI role, and the dashboard offers exactly the roles SQL accepts.
//   3. Only the pi_* wrappers turn the flag on, and the admin functions honour it only for a grant.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const MIG = "supabase/migrations/";
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");
const migrations = readdirSync(ROOT + MIG).filter((f) => f.endsWith(".sql")).sort();

/** Body of the newest migration that (re)defines public.<fn>, up to its closing dollar quote. */
function latest(fn) {
  const re = new RegExp(`CREATE OR REPLACE FUNCTION public\\.${fn}\\(([\\s\\S]*?)\\n\\$(\\w*)\\$;`);
  for (const f of [...migrations].reverse()) {
    const m = read(MIG + f).match(re);
    if (m) return { file: f, body: m[1] };
  }
  return null;
}
const quoted = (s) => [...s.matchAll(/'([a-z_-]+)'/g)].map((m) => m[1]);
const inList = (body, label) => {
  const m = body.match(/\)\s*IN\s*\(([^)]*)\)/);
  assert.ok(m, `no IN (...) list in ${label}`);
  return new Set(quoted(m[1]));
};

test("is_pi_role is the same role set as role_owns_questionnaire", () => {
  const pi = latest("is_pi_role");
  const q = latest("role_owns_questionnaire");
  assert.ok(pi, "no definition of public.is_pi_role");
  assert.ok(q, "no definition of public.role_owns_questionnaire");
  assert.deepEqual([...inList(pi.body, pi.file)].sort(), [...inList(q.body, q.file)].sort(),
    `${pi.file} is_pi_role and ${q.file} role_owns_questionnaire disagree on who is a PI`);
});

test("a PI can give only non-PI roles, and the dashboard offers exactly those", () => {
  const pi = [...inList(latest("is_pi_role").body, "is_pi_role")];
  const onb = latest("pi_onboard_team_member");
  assert.ok(onb, "no definition of public.pi_onboard_team_member");
  const m = onb.body.match(/_role_n NOT IN \(([^)]*)\)/);
  assert.ok(m, "pi_onboard_team_member has no allowed-role list");
  const allowed = quoted(m[1]);
  assert.deepEqual(allowed.filter((r) => pi.includes(r)), [], "a PI could give a PI role");

  const ui = read("src/components/dashboard/MyTeamPanel.tsx");
  const offered = [...ui.matchAll(/\{ value: "([a-z_-]+)", label:/g)].map((x) => x[1]);
  assert.deepEqual([...offered].sort(), [...allowed].sort(),
    "MyTeamPanel TEAM_ROLES and pi_onboard_team_member's allowed roles differ");
});

test("only the pi_* wrappers set app.pi_team_grant, and admin functions honour it per grant", () => {
  for (const f of migrations) {
    const sql = read(MIG + f);
    for (const hit of sql.matchAll(/set_config\('app\.pi_team_grant',\s*_grant_id/g)) {
      const before = sql.slice(0, hit.index);
      const fn = [...before.matchAll(/CREATE OR REPLACE FUNCTION public\.(\w+)\(/g)].pop()?.[1];
      assert.ok(fn?.startsWith("pi_"), `${f}: app.pi_team_grant is set inside ${fn ?? "no function"}`);
    }
  }
  for (const fn of ["onboard_member", "offboard_member"]) {
    const d = latest(fn);
    assert.ok(d, `no definition of public.${fn}`);
    assert.match(d.body, /has_role\(_uid, 'admin'\) OR public\.has_role\(_uid, 'curator'\)/,
      `${d.file}: ${fn} no longer checks for admin/curator`);
    if (d.body.includes("app.pi_team_grant")) {
      assert.match(d.body, /_grant_id IS NOT NULL[\s\S]{0,120}current_setting\('app\.pi_team_grant', true\) = _grant_id::text/,
        `${d.file}: ${fn} must honour app.pi_team_grant only for a non-null grant matching it`);
    }
  }
});
