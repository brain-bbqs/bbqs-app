// Guard: delete_grant refuses a grant that anything hangs from.
//
// WHY. projects and grant_dandisets reference grants ON DELETE CASCADE, so deleting a grant takes
// their rows with it, silently. delete_grant (added for a test grant left in production, #549) must
// look in every table that references grants before it deletes, including one added later.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = (...p) => readFileSync(join(ROOT, ...p), "utf8").replace(/\r\n/g, "\n");
const sqlCode = (s) => s.replace(/^\s*--.*$/gm, "");

const migrations = readdirSync(join(ROOT, "supabase", "migrations"))
  .filter((f) => f.endsWith(".sql")).sort()
  .map((f) => sqlCode(read("supabase", "migrations", f)));

function latestDeleteGrant() {
  const defs = migrations.flatMap((sql) =>
    [...sql.matchAll(/CREATE OR REPLACE FUNCTION public\.delete_grant\([\s\S]*?\$fn\$([\s\S]*?)\$fn\$/gi)].map((m) => m[1]));
  assert.ok(defs.length, "no migration defines public.delete_grant");
  return defs.at(-1);
}

function tablesReferencingGrants() {
  const found = new Set();
  const types = read("src", "integrations", "supabase", "types.ts");
  let table = null;
  for (const line of types.split("\n")) {
    const t = line.match(/^ {6}(\w+): \{$/);
    if (t) table = t[1];
    if (/referencedRelation: "grants"/.test(line)) found.add(table);
  }
  for (const sql of migrations) {
    for (const m of sql.matchAll(/CREATE TABLE (?:IF NOT EXISTS )?(?:public\.)?(\w+)\s*\(([\s\S]*?)\n\);/gi)) {
      if (/REFERENCES\s+(?:public\.)?grants\b/i.test(m[2])) found.add(m[1]);
    }
    for (const m of sql.matchAll(/ALTER TABLE (?:ONLY )?(?:IF EXISTS )?(?:public\.)?(\w+)[^;]*?REFERENCES\s+(?:public\.)?grants\b/gi)) found.add(m[1]);
  }
  return [...found].sort();
}

test("every table that references grants is checked before the delete", () => {
  const tables = tablesReferencingGrants();
  assert.ok(tables.length >= 3, `expected projects, grant_investigators and grant_dandisets at least, found: ${tables.join(", ")}`);
  const body = latestDeleteGrant();
  const beforeDelete = body.slice(0, body.search(/DELETE FROM public\.grants\b/i));
  const unchecked = tables.filter((t) => !new RegExp(`FROM public\\.${t}\\b`, "i").test(beforeDelete));
  assert.deepEqual(unchecked, [], `delete_grant does not look in: ${unchecked.join(", ")}`);
});

test("a grant with a graph node or a RePORTER record is refused", () => {
  const body = latestDeleteGrant();
  const beforeDelete = body.slice(0, body.search(/DELETE FROM public\.grants\b/i));
  for (const col of ["resource_id", "reporter_project_num", "nih_link"]) {
    assert.match(beforeDelete, new RegExp(`_g\\.${col} IS NOT NULL`, "i"), `delete_grant does not check ${col}`);
  }
});

test("only an admin can delete a grant, and the MCP tool is not public", () => {
  assert.match(latestDeleteGrant(), /has_role\(auth\.uid\(\), 'admin'\) IS NOT TRUE/i);
  assert.ok(migrations.some((sql) => /REVOKE ALL ON FUNCTION public\.delete_grant\(text\) FROM PUBLIC, anon/i.test(sql)),
    "delete_grant is callable by anon");
  const mcp = read("supabase", "functions", "bbqs-mcp", "index.ts");
  assert.match(mcp, /T\("delete_grant"/, "bbqs-mcp has no delete_grant tool");
  // A tool in no tier set is served as public.
  const curator = mcp.match(/const CURATOR_TOOLS = new Set\(\[([\s\S]*?)\]\)/);
  assert.ok(curator && /"delete_grant"/.test(curator[1]), "delete_grant is not in CURATOR_TOOLS");
});
