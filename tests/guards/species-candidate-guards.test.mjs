// Guard: three rules around project species stay in the migrations that hold them (#453).
//
// WHY (2026-11-03). A species candidate whose evidence was a curator's own sentence was stored with
// the grant abstract as its source and "strong" confidence, confirmed three minutes later by the
// curator who wrote it, and so put Homo sapiens on a project marked study_human = false. Nothing
// refused any of the three. 20261210120000_species_candidate_guards makes the database refuse each;
// this reads the definitions in force (the last in apply order) so that a later CREATE OR REPLACE
// copied from older text, or a dropped trigger, fails here instead of in production.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, extname, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const MIGRATIONS = join(ROOT, "supabase", "migrations");
const ABSTRACT = "grant abstract (NIH RePORTER)";

/** Migrations in apply order, with -- comments blanked so a commented-out rule does not count. */
export function migrations(dir = MIGRATIONS) {
  return readdirSync(dir).filter((f) => f.endsWith(".sql")).sort().map((file) => ({
    file,
    sql: readFileSync(join(dir, file), "utf8").replace(/\r\n/g, "\n").replace(/--[^\n]*/g, ""),
  }));
}

/** The body of the last CREATE [OR REPLACE] FUNCTION public.<name>, with its file. */
export function lastFunction(files, name) {
  const re = new RegExp(String.raw`CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.${name}\s*\([\s\S]*?\bAS\s+(\$\w*\$)([\s\S]*?)\1`, "gi");
  let found = null;
  for (const { file, sql } of files) for (const m of sql.matchAll(re)) found = { file, body: m[2] };
  return found;
}

/** The last CREATE or DROP of a trigger: { file, op, text }. */
export function lastTrigger(files, name) {
  const re = new RegExp(String.raw`\b(CREATE(?:\s+OR\s+REPLACE)?|DROP)\s+TRIGGER\s+(?:IF\s+EXISTS\s+)?${name}\b[^;]*;`, "gi");
  let found = null;
  for (const { file, sql } of files) {
    for (const m of sql.matchAll(re)) found = { file, op: /^DROP/i.test(m[1]) ? "DROP" : "CREATE", text: m[0].replace(/\s+/g, " ") };
  }
  return found;
}

/** The text inside the parentheses that open at `start`, quotes respected. */
function balanced(sql, start) {
  let depth = 0;
  let quoted = false;
  for (let i = start; i < sql.length; i += 1) {
    const ch = sql[i];
    if (ch === "'") quoted = !quoted;
    else if (!quoted && ch === "(") depth += 1;
    else if (!quoted && ch === ")" && --depth === 0) return sql.slice(start + 1, i);
  }
  return null;
}

/** The last ADD CONSTRAINT <name> CHECK (...) expression, or a DROP of it: { file, op, expr }. */
export function lastCheck(files, name) {
  const re = new RegExp(String.raw`\b(ADD|DROP)\s+CONSTRAINT\s+(?:IF\s+EXISTS\s+)?${name}\b(\s+CHECK\s*)?`, "gi");
  let found = null;
  for (const { file, sql } of files) {
    for (const m of sql.matchAll(re)) {
      found = /^DROP/i.test(m[1]) ? { file, op: "DROP" }
        : { file, op: "ADD", expr: m[2] ? balanced(sql, m.index + m[0].length) : null };
    }
  }
  return found;
}

/** An expression's top-level OR branches. */
export function orBranches(expr) {
  const out = [];
  let depth = 0;
  let quoted = false;
  let from = 0;
  for (let i = 0; i < expr.length; i += 1) {
    const ch = expr[i];
    if (ch === "'") quoted = !quoted;
    else if (!quoted && ch === "(") depth += 1;
    else if (!quoted && ch === ")") depth -= 1;
    else if (!quoted && depth === 0 && /^\sOR\s/i.test(expr.slice(i, i + 4))) {
      out.push(expr.slice(from, i));
      from = i + 4;
    }
  }
  out.push(expr.slice(from));
  return out.map((b) => b.trim().replace(/^\(([\s\S]*)\)$/, "$1").trim());
}

/** Rule 1: evidence labeled as the abstract is in the abstract, and 'strong' needs that quote. */
export function evidenceProblems(files) {
  const problems = [];
  const helper = lastFunction(files, "species_evidence_in_abstract");
  if (!helper) problems.push("species_evidence_in_abstract is never defined");
  else {
    if (!/FROM\s+public\.grants\b/i.test(helper.body) || !/\babstract\b/.test(helper.body)) {
      problems.push(`${helper.file}: species_evidence_in_abstract no longer reads grants.abstract`);
    }
    if ((helper.body.match(/lower\(\s*regexp_replace\(/gi) ?? []).length < 2) {
      problems.push(`${helper.file}: species_evidence_in_abstract must fold case and whitespace on both the abstract and the evidence`);
    }
  }
  const fn = lastFunction(files, "species_candidate_guard");
  if (!fn) problems.push("species_candidate_guard is never defined");
  else if (!/NEW\.source\b[^;]*abstract[\s\S]*?species_evidence_in_abstract\(\s*NEW\.grant_number\s*,\s*NEW\.evidence\s*\)[\s\S]*?RAISE\s+EXCEPTION/i.test(fn.body)) {
    problems.push(`${fn.file}: species_candidate_guard no longer refuses abstract-labeled evidence that is not in the abstract`);
  }
  const trg = lastTrigger(files, "trg_aa_species_candidate_guard");
  if (!trg || trg.op !== "CREATE") problems.push(`trg_aa_species_candidate_guard is ${trg ? `dropped in ${trg.file}` : "never created"}`);
  else if (!/BEFORE\s+INSERT\s+OR\s+UPDATE\s+ON\s+public\.species_candidates\b[\s\S]*EXECUTE\s+FUNCTION\s+public\.species_candidate_guard\(\)/i.test(trg.text)) {
    problems.push(`${trg.file}: trg_aa_species_candidate_guard must run species_candidate_guard() before every insert and update of species_candidates`);
  }
  const check = lastCheck(files, "species_candidates_source_confidence_check");
  if (!check || check.op !== "ADD" || !check.expr) {
    problems.push(`species_candidates_source_confidence_check is ${check ? `dropped in ${check.file}` : "never added"}`);
  } else {
    const branches = orBranches(check.expr);
    for (const b of branches) {
      const abstract = b.includes(`source = '${ABSTRACT}'`);
      const notStrong = /\bconfidence\s*(?:=|IN\b)/i.test(b) && !/'strong'/.test(b);
      if (!abstract && !notStrong) problems.push(`${check.file}: the CHECK lets a source other than the abstract be 'strong': ${b.replace(/\s+/g, " ")}`);
    }
    if (!branches.some((b) => /source\s*=\s*'curator review'/i.test(b))) {
      problems.push(`${check.file}: the CHECK has no branch for a curator's own reading (source 'curator review')`);
    }
  }
  const old = lastCheck(files, "species_candidates_confidence_check");
  if (old && old.op !== "DROP") problems.push(`${old.file}: species_candidates_confidence_check, which has no 'judgment', is back`);
  return problems;
}

/** Rule 2: the curator who proposed a candidate does not confirm it. */
export function selfConfirmProblems(files) {
  const problems = [];
  const fn = lastFunction(files, "confirm_species_candidate");
  if (!fn) return ["confirm_species_candidate is never defined"];
  if (!/IF\s[^;]*?\.created_by\s*=\s*auth\.uid\(\)[\s\S]*?\.created_via[\s\S]*?THEN\s+RAISE\s+EXCEPTION/i.test(fn.body)) {
    problems.push(`${fn.file}: confirm_species_candidate no longer refuses the candidate's creator (by created_by, or by the created_via label naming the caller)`);
  }
  if (!/species_evidence_in_abstract\(/.test(fn.body)) {
    problems.push(`${fn.file}: confirm_species_candidate no longer re-checks abstract-labeled evidence against the abstract`);
  }
  const all = files.map((f) => f.sql).join("\n");
  for (const [col, def] of [["created_by", String.raw`auth\.uid\(\)`], ["created_via", String.raw`public\.current_actor_via\(\)`]]) {
    if (!new RegExp(String.raw`ALTER\s+TABLE\s+public\.species_candidates\s[^;]*ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+${col}\b`, "i").test(all)) {
      problems.push(`species_candidates.${col} is never added`);
    }
    if (!new RegExp(String.raw`ALTER\s+COLUMN\s+${col}\s+SET\s+DEFAULT\s+${def}`, "i").test(all)) {
      problems.push(`species_candidates.${col} has no default of ${def.replace(/\\/g, "")}`);
    }
  }
  const guard = lastFunction(files, "species_candidate_guard");
  if (guard && !(/NEW\.created_by\s*:=\s*coalesce\(\s*auth\.uid\(\)/i.test(guard.body) && /NEW\.created_by\s*:=\s*OLD\.created_by/i.test(guard.body))) {
    problems.push(`${guard.file}: species_candidate_guard must record a signed-in creator as themselves, and never change the creator later`);
  }
  return problems;
}

/** Rule 3: a project marked study_human = false lists no species that resolves to Homo sapiens. */
export function humanSpeciesProblems(files) {
  const problems = [];
  const fn = lastFunction(files, "projects_human_species_guard");
  if (!fn) problems.push("projects_human_species_guard is never defined");
  else {
    if (!/public\.project_species\b[\s\S]*canonical_name\s*=\s*'Homo sapiens'/i.test(fn.body)) {
      problems.push(`${fn.file}: projects_human_species_guard must resolve species through the project_species view, as /species does`);
    }
    if (/I?LIKE\s+'%human/i.test(fn.body)) problems.push(`${fn.file}: projects_human_species_guard matches "human" as a string`);
    if (!/study_human\s+IS\s+FALSE[\s\S]*?RAISE\s+EXCEPTION/i.test(fn.body)) {
      problems.push(`${fn.file}: projects_human_species_guard no longer refuses a write when study_human is false`);
    }
  }
  const trg = lastTrigger(files, "trg_projects_human_species_guard");
  if (!trg || trg.op !== "CREATE") problems.push(`trg_projects_human_species_guard is ${trg ? `dropped in ${trg.file}` : "never created"}`);
  else if (!/AFTER\s+INSERT\s+OR\s+UPDATE\s+OF\s+study_species\s*,\s*study_human\s+ON\s+public\.projects\b[\s\S]*EXECUTE\s+FUNCTION\s+public\.projects_human_species_guard\(\)/i.test(trg.text)) {
    problems.push(`${trg.file}: trg_projects_human_species_guard must run after a write of study_species or study_human (after, so the view sees the new row)`);
  }
  return problems;
}

/** created_by is an auth user id: anon reads species_candidates column by column, never these two. */
export function anonProblems(files) {
  const problems = [];
  let revoked = null;
  for (const { file, sql } of files) {
    if (/REVOKE\s+SELECT\s+ON\s+(?:TABLE\s+)?public\.species_candidates\s+FROM\s+[^;]*\banon\b/i.test(sql)) revoked = file;
    for (const m of sql.matchAll(/GRANT\s+(SELECT|ALL)(?:\s+PRIVILEGES)?\s*(\([^)]*\))?\s+ON\s+(?:TABLE\s+)?public\.species_candidates\s+TO\s+([^;]*);/gi)) {
      if (!/\banon\b|\bpublic\b/i.test(m[3])) continue;
      if (!m[2] && revoked && file >= revoked) problems.push(`${file}: grants anon every column of species_candidates again`);
      else if (/\bcreated_(?:by|via)\b/.test(m[2] ?? "")) problems.push(`${file}: grants anon ${m[2]} of species_candidates`);
    }
  }
  if (!revoked) problems.push("no migration takes table-wide SELECT on species_candidates from anon");
  const grant = files.find((f) => f.file === revoked);
  if (grant && !/attname\s+NOT\s+IN\s*\(\s*'created_(?:by|via)'\s*,\s*'created_(?:by|via)'\s*\)/i.test(grant.sql)) {
    problems.push(`${revoked}: the column grant to anon must leave out created_by and created_via`);
  }
  return problems;
}

const walk = (dir, exts) => readdirSync(dir).flatMap((n) => {
  const p = join(dir, n);
  if (statSync(p).isDirectory()) return n === "node_modules" ? [] : walk(p, exts);
  return exts.includes(extname(p)) ? [p] : [];
});

/** Reads of species_candidates in the site and the edge functions name their columns, none private. */
export function readerProblems(src, where = "x") {
  const problems = [];
  const lists = [
    ...[...src.matchAll(/\.from\(\s*["'`]species_candidates["'`][^)]*\)\s*\.select\(\s*(?:(["'`])([^"'`]*)\1)?/g)].map((m) => m[2] ?? ""),
    ...[...src.matchAll(/species_candidates\?(?:[^"'`\s]*&)?select=([^&"'`\s]*)/g)].map((m) => decodeURIComponent(m[1])),
  ];
  for (const cols of lists) {
    const named = cols.split(",").map((c) => c.trim());
    if (cols.trim() === "" || named.includes("*")) problems.push(`${where}: reads every column of species_candidates, which anon may not`);
    for (const c of named) if (/^created_(?:by|via)$/.test(c)) problems.push(`${where}: reads species_candidates.${c}, which anon may not`);
  }
  return problems;
}

test("rule 1: evidence labeled as the grant abstract must be in the abstract, and only that is 'strong'", () => {
  assert.deepEqual(evidenceProblems(migrations()), []);
});

test("rule 2: confirm_species_candidate refuses the candidate's creator", () => {
  assert.deepEqual(selfConfirmProblems(migrations()), []);
});

test("rule 3: a project marked study_human = false cannot list a species that resolves to Homo sapiens", () => {
  assert.deepEqual(humanSpeciesProblems(migrations()), []);
});

test("anon cannot read who proposed a candidate", () => {
  assert.deepEqual(anonProblems(migrations()), []);
  const problems = [];
  for (const p of [...walk(join(ROOT, "src"), [".ts", ".tsx"]), ...walk(join(ROOT, "supabase", "functions"), [".ts"])]) {
    if (p.endsWith(join("supabase", "types.ts"))) continue;
    const src = readFileSync(p, "utf8");
    if (src.includes("species_candidates")) problems.push(...readerProblems(src, relative(ROOT, p)));
  }
  assert.deepEqual(problems, []);
});

test("each check fails when a later migration undoes its rule", () => {
  const later = (sql) => [...migrations(), { file: "29991231000000_later.sql", sql }];
  const body = (name, text) => `CREATE OR REPLACE FUNCTION public.${name}() RETURNS trigger LANGUAGE plpgsql AS $fn$ BEGIN ${text} RETURN NEW; END $fn$;`;
  const bites = [
    [evidenceProblems, body("species_candidate_guard", "NEW.created_by := coalesce(auth.uid(), NEW.created_by); NEW.created_by := OLD.created_by;")],
    [evidenceProblems, "DROP TRIGGER IF EXISTS trg_aa_species_candidate_guard ON public.species_candidates;"],
    [evidenceProblems, body("species_evidence_in_abstract", "SELECT true;")],
    [evidenceProblems, "ALTER TABLE public.species_candidates DROP CONSTRAINT IF EXISTS species_candidates_source_confidence_check, "
      + "ADD CONSTRAINT species_candidates_source_confidence_check CHECK ((source = 'grant abstract (NIH RePORTER)' AND confidence IN ('strong', 'needs_choice')) "
      + "OR (source = 'curator review' AND confidence IN ('strong', 'judgment')));"],
    [evidenceProblems, "ALTER TABLE public.species_candidates ADD CONSTRAINT species_candidates_confidence_check CHECK (confidence IN ('strong', 'needs_choice'));"],
    [selfConfirmProblems, "CREATE OR REPLACE FUNCTION public.confirm_species_candidate(_g text, _c text, _r boolean DEFAULT true) "
      + "RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER AS $fn$ BEGIN PERFORM public.species_evidence_in_abstract(_g, _c); RETURN NULL; END $fn$;"],
    [humanSpeciesProblems, body("projects_human_species_guard", "IF NEW.study_human IS FALSE AND array_to_string(NEW.study_species, ',') ILIKE '%human%' THEN RAISE EXCEPTION 'no'; END IF;")],
    [humanSpeciesProblems, "DROP TRIGGER IF EXISTS trg_projects_human_species_guard ON public.projects;"],
    [anonProblems, "GRANT SELECT ON public.species_candidates TO anon, authenticated;"],
    [anonProblems, "GRANT SELECT (grant_number, created_by) ON public.species_candidates TO anon;"],
  ];
  for (const [check, sql] of bites) {
    assert.notDeepEqual(check(later(sql)), [], `${check.name} missed: ${sql.slice(0, 120)}`);
  }
  assert.notDeepEqual(readerProblems(`supabase.from("species_candidates").select("grant_number, created_by")`), []);
  assert.notDeepEqual(readerProblems(`supabase.from("species_candidates" as any).select("*")`), []);
  assert.notDeepEqual(readerProblems(`kgGet("species_candidates?select=*&limit=10")`), []);
  assert.deepEqual(readerProblems(`supabase.from("species_candidates" as any).select("grant_number, source")`), []);
});
