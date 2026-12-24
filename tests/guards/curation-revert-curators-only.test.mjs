// Guard: only curators and admins can revert a curation change.
//
// WHY. Any signed-in person can insert their own curation_audit_log rows with any contents, and
// revert_curation_change replays a row with full database rights. When roster members could revert,
// a made-up row let them rewrite any grant's roster.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const DIR = fileURLToPath(new URL("../../supabase/migrations/", import.meta.url));
const FILES = readdirSync(DIR).filter((f) => f.endsWith(".sql")).sort()
  .map((f) => readFileSync(DIR + f, "utf8").replace(/\r\n/g, "\n").replace(/--.*$/gm, ""));

const latest = (name) => FILES.flatMap((s) => [...s.matchAll(new RegExp(
  `CREATE (?:OR REPLACE )?FUNCTION public\\.${name}\\([\\s\\S]*?AS (\\$[a-z_]*\\$)([\\s\\S]*?)\\1`, "gi"))]).at(-1)?.[2];

test("the permission rule is curators and admins, nothing else", () => {
  assert.equal(latest("user_can_revert_audit").trim(), "SELECT public.is_curator_or_admin(_user_id)");
});

test("revert_curation_change asks that rule before it changes anything", () => {
  const body = latest("revert_curation_change");
  const check = body.search(/IF NOT public\.user_can_revert_audit\(auth\.uid\(\), _audit_id\) THEN\s*RAISE EXCEPTION/);
  const write = body.search(/\b(UPDATE|DELETE FROM|INSERT INTO) public\./);
  assert.ok(check > 0 && check < write);
});

test("callers who are not signed in cannot run it", () => {
  const all = FILES.join("\n");
  const revoked = all.lastIndexOf("REVOKE ALL ON FUNCTION public.revert_curation_change(uuid) FROM PUBLIC, anon");
  assert.ok(revoked > 0);
  assert.doesNotMatch(all.slice(revoked), /GRANT EXECUTE ON FUNCTION public\.revert_curation_change[^;]*\b(anon|PUBLIC)\b/i);
});
