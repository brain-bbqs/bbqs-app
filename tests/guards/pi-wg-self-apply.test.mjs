// Guard: a PI's own working-group change is applied, not queued (#589).
//
// WHY. member_self_update is how a member changes their own working groups (the profile editor and
// the request_working_groups MCP tool). It wrote only requested_working_groups, for everyone, so a
// PI's change sat at "Pending approval" until an admin ran approve_working_groups, and
// trg_sync_member_groups, which fires on working_groups, never reached the Google Groups.
// A PI's change now goes straight to working_groups; anyone else still files a request, so a non-PI
// still cannot put themselves on a mailing list. "PI" is the grant roster (grant_investigators.role
// through is_pi_role), never the free-text investigators.role: that mistake is #283.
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

/** The right-hand side of `<col> = ...` inside the UPDATE ... SET list, up to the next comma-newline or WHERE. */
function assignment(body, col) {
  const m = body.match(new RegExp(`(?<![\\w.])${col}\\s*=\\s*([\\s\\S]*?)(?:,\\n|\\n\\s*WHERE\\b)`));
  return m ? m[1].replace(/\s+/g, " ").trim() : null;
}

test("member_self_update applies a PI's working groups and clears their request", () => {
  const d = latest("member_self_update");
  assert.ok(d, "no definition of public.member_self_update");
  assert.match(d.body, /public\.is_any_grant_pi\(\)/,
    `${d.file}: member_self_update does not ask whether the caller is a roster PI`);

  const wg = assignment(d.body, "working_groups");
  assert.ok(wg, `${d.file}: member_self_update never writes working_groups, so a PI's change is only queued`);
  assert.match(wg, /\bTHEN _req\b/, `${d.file}: working_groups is not set to the PI's canonical selection`);
  assert.match(wg, /\bELSE working_groups END$/, `${d.file}: working_groups must stay as-is for everyone else`);

  const req = assignment(d.body, "requested_working_groups");
  assert.ok(req, `${d.file}: member_self_update no longer writes requested_working_groups`);
  assert.match(req, /\bTHEN NULL\b/, `${d.file}: a PI's applied change must clear the pending request`);
  assert.match(req, /\bELSE _req END$/, `${d.file}: a non-PI's change must still be filed as a request`);
});

test("is_any_grant_pi decides from the grant roster, not investigators.role", () => {
  const d = latest("is_any_grant_pi");
  assert.ok(d, "no definition of public.is_any_grant_pi");
  assert.match(d.body, /public\.grant_investigators gi/, `${d.file}: is_any_grant_pi must read the roster`);
  assert.match(d.body, /public\.is_pi_role\(gi\.role\)/, `${d.file}: is_any_grant_pi must use is_pi_role on the roster role`);
  assert.match(d.body, /i\.user_id = auth\.uid\(\)/, `${d.file}: is_any_grant_pi must be about the caller`);
  assert.doesNotMatch(d.body, /\bi\.role\b|investigators\.role/,
    `${d.file}: is_any_grant_pi reads the free-text investigators.role (#283)`);
});

test("the profile editor and the MCP tool report what happened instead of always promising approval", () => {
  const ui = read("src/components/profile/MemberProfileEditor.tsx");
  assert.match(ui, /working_groups_applied/, "MemberProfileEditor ignores whether the change was applied");
  assert.match(ui, /"is_any_grant_pi"/, "MemberProfileEditor tells a PI their change needs approval");

  const mcp = read("supabase/functions/bbqs-mcp/index.ts");
  const m = mcp.match(/T\("request_working_groups", \{\s*description: "([^"]*)"/);
  assert.ok(m, "no request_working_groups tool in bbqs-mcp");
  assert.match(m[1], /\bPIs?\b[^.]*\bappl/i, "request_working_groups tells a PI a curator must approve");
});
