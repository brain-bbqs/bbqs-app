// Guard: a secondary species never reaches the species page or list_species, and is never primary (#595).
//
// WHY (2026-12-17). The owner decided that brain-bbqs.org/species and list_species list a project's
// PRIMARY species only (projects.study_species, read through project_species), and that a species its
// experiments use or measure without studying it (R34DA059512 feeds its mice crickets) is a SECONDARY
// species, kept in the knowledge graph. The two sit one word apart in every layer (a column, a view, a
// predicate), so the likely slip is a reader that picks up the other one, or a write path that "adds a
// species" to study_species. This holds each layer to the decision: the definitions in force (the
// last in apply order) in the migrations, the page, the shared species list, BBQS-MCP, and the KG.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");

/** Migrations in apply order, with -- comments blanked so a commented-out definition does not count. */
const MIGRATIONS = readdirSync(ROOT + "supabase/migrations").filter((f) => f.endsWith(".sql")).sort()
  .map((file) => ({ file, sql: read(`supabase/migrations/${file}`).replace(/--[^\n]*/g, "") }));

function last(re) {
  let found = null;
  for (const { file, sql } of MIGRATIONS) for (const m of sql.matchAll(re)) found = { file, m };
  return found;
}

/** The body of the last CREATE [OR REPLACE] FUNCTION public.<name>. */
function lastFunction(name) {
  const f = last(new RegExp(String.raw`CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+public\.${name}\s*\([\s\S]*?\bAS\s+(\$\w*\$)([\s\S]*?)\1`, "gi"));
  return f && { file: f.file, body: f.m[2] };
}

/** The select of the last CREATE [OR REPLACE] VIEW public.<name>. */
function lastView(name) {
  const f = last(new RegExp(String.raw`CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+public\.${name}\b([\s\S]*?);`, "gi"));
  return f && { file: f.file, body: f.m[1] };
}

/** Code with // and /* comments removed ("https://" is not a comment). */
const code = (src) => src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:\\"'`])\/\/[^\n]*/g, "$1");

/** The text of one T("<tool>", { ... }) registration in bbqs-mcp, up to the next T( call. */
function mcpTool(name) {
  const src = read("supabase/functions/bbqs-mcp/index.ts");
  const at = src.indexOf(`T("${name}", {`);
  if (at === -1) return null;
  const next = src.indexOf('\n  T("', at + 1);
  return src.slice(at, next === -1 ? undefined : next);
}

/** The body of an exported function in a TS file, up to the next top-level export. */
function tsFunction(path, name) {
  const src = read(path);
  const at = src.indexOf(`export async function ${name}(`);
  if (at === -1) return null;
  const next = src.indexOf("\nexport ", at + 1);
  return src.slice(at, next === -1 ? undefined : next);
}

// The column the owner's decision names, as the migration adds it.
const ADDED = last(/ALTER\s+TABLE\s+public\.projects\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(secondary_species)\s+text\[\]\s+NOT\s+NULL\s+DEFAULT\s+'\{\}'/gi);
const COLUMN = ADDED?.m[1];

test("projects.secondary_species is its own column, with its own view; project_species stays primary", () => {
  assert.ok(COLUMN, "no migration adds projects.secondary_species text[] NOT NULL DEFAULT '{}'");
  const view = lastView("project_secondary_species");
  assert.ok(view, "project_secondary_species is never defined");
  assert.match(view.body, /unnest\(\s*p\.secondary_species\s*\)/, `${view.file}: project_secondary_species must read projects.secondary_species`);
  assert.doesNotMatch(view.body, /study_species/, `${view.file}: project_secondary_species must not read study_species`);
  const primary = lastView("project_species");
  assert.ok(primary, "project_species is never defined");
  assert.doesNotMatch(primary.body, /secondary/i, `${primary.file}: project_species, which /species reads, must not read secondary species`);
  assert.match(primary.body, /p\.study_species/, `${primary.file}: project_species must read study_species`);
});

test("add_secondary_species is for curators, appends, never writes study_species, refuses a primary species, and records why", () => {
  const fn = lastFunction("add_secondary_species");
  assert.ok(fn, "add_secondary_species is never defined");
  const { file, body } = fn;
  assert.match(body, /has_role\(\s*auth\.uid\(\)\s*,\s*'admin'\s*\)/, `${file}: add_secondary_species must check the admin role`);
  assert.match(body, /has_role\(\s*auth\.uid\(\)\s*,\s*'curator'\s*\)/, `${file}: add_secondary_species must check the curator role`);

  const sets = [...body.matchAll(/UPDATE\s+public\.projects\s+SET\s+([\s\S]*?)\s+WHERE\b/gi)].map((m) => m[1]);
  assert.ok(sets.length > 0, `${file}: add_secondary_species writes no projects row`);
  for (const s of sets) {
    assert.doesNotMatch(s, /study_species/, `${file}: add_secondary_species must never write study_species (SET ${s})`);
    assert.match(s, /^secondary_species\s*=\s*_new$/, `${file}: add_secondary_species must set secondary_species alone (SET ${s})`);
  }
  assert.doesNotMatch(body, /\bstudy_species\s*:=/, `${file}: add_secondary_species must not assign study_species`);
  assert.match(body, /_new\s*:=\s*_proj\.secondary_species\s*\|\|/, `${file}: the new value must be the current secondary_species with the species appended`);

  assert.match(body, /unnest\(\s*_proj\.study_species\s*\)[^;]*species_canonical_key[^;]*\)\s*THEN\s+RAISE\s+EXCEPTION\s+'[^']*primary species/i,
    `${file}: add_secondary_species must refuse a species that is already the project's primary species`);
  assert.match(body, /record_field_provenance\(\s*'projects'\s*,\s*_proj\.id\s*,\s*'secondary_species'/,
    `${file}: add_secondary_species must record provenance for secondary_species`);
  assert.match(body, /_quote\s+IS\s+NULL\s+THEN\s+RAISE\s+EXCEPTION/i, `${file}: add_secondary_species must refuse a write with no evidence`);

  const sig = String.raw`public\.add_secondary_species\(text,\s*text,\s*text\)`;
  const owner = MIGRATIONS.find((m) => m.file === file).sql;
  assert.match(owner, new RegExp(String.raw`REVOKE\s+ALL\s+ON\s+FUNCTION\s+${sig}\s+FROM\s+PUBLIC,\s*anon;`, "i"), `${file}: revoke add_secondary_species from PUBLIC and anon`);
  assert.match(owner, new RegExp(String.raw`GRANT\s+EXECUTE\s+ON\s+FUNCTION\s+${sig}\s+TO\s+authenticated;`, "i"), `${file}: grant add_secondary_species to authenticated`);
  for (const { file: f, sql } of MIGRATIONS.filter((m) => m.file > file)) {
    assert.doesNotMatch(sql, new RegExp(String.raw`GRANT[^;]*${sig}[^;]*\b(anon|PUBLIC)\b`, "i"), `${f}: grants add_secondary_species to anon`);
  }
});

test("a write that leaves one species in both study_species and secondary_species is refused", () => {
  const trg = last(/\b(CREATE(?:\s+OR\s+REPLACE)?|DROP)\s+TRIGGER\s+(?:IF\s+EXISTS\s+)?trg_projects_secondary_species_guard\b[^;]*;/gi);
  assert.ok(trg, "trg_projects_secondary_species_guard is never created");
  const text = trg.m[0].replace(/\s+/g, " ");
  assert.ok(/^CREATE/i.test(trg.m[1]), `${trg.file}: trg_projects_secondary_species_guard is dropped`);
  assert.match(text, /BEFORE INSERT OR UPDATE OF (study_species, secondary_species|secondary_species, study_species) ON public\.projects FOR EACH ROW EXECUTE FUNCTION public\.projects_secondary_species_guard\(\)/i,
    `${trg.file}: the guard must run before every write of either column`);
  const fn = lastFunction("projects_secondary_species_guard");
  assert.ok(fn, "projects_secondary_species_guard is never defined");
  assert.match(fn.body, /unnest\([^)]*NEW\.secondary_species[\s\S]*species_canonical_key[\s\S]*unnest\([^)]*NEW\.study_species[\s\S]*RAISE\s+EXCEPTION/i,
    `${fn.file}: projects_secondary_species_guard must compare the two columns by canonical name and refuse a match`);
  const key = lastFunction("species_canonical_key");
  assert.ok(key, "species_canonical_key is never defined");
  assert.match(key.body, /public\.species_aliases/, `${key.file}: species_canonical_key must resolve through species_aliases, as project_species does`);
});

// A secondary species by any spelling the code uses: the column, the view, a camelCase field. (Not the
// word alone: the page draws its counts with a Badge variant="secondary".)
const SECONDARY = /secondary_?species/i;

test("the species page and the species list read primary species only", () => {
  const page = code(read("src/pages/Species.tsx"));
  assert.doesNotMatch(page, SECONDARY, "src/pages/Species.tsx must not read secondary species");
  assert.match(page, /\.from\("project_species"/, "src/pages/Species.tsx must read project_species");
  const list = code(read("supabase/functions/_shared/species-list.ts"));
  assert.doesNotMatch(list, SECONDARY, "supabase/functions/_shared/species-list.ts must not handle secondary species");
  const fn = tsFunction("supabase/functions/_shared/kg.ts", "listSpecies");
  assert.ok(fn, "listSpecies is not in supabase/functions/_shared/kg.ts");
  assert.doesNotMatch(code(fn), SECONDARY, "listSpecies must not read secondary species");
  assert.match(fn, /"project_species\?select=/, "listSpecies must read project_species");
});

test("list_species, run, gives no secondary species even when one exists", async () => {
  const tablesRead = new Set();
  globalThis.Deno = { env: { get: () => "http://kg.test" } };
  globalThis.fetch = async (url) => {
    const table = new URL(String(url)).pathname.replace("/rest/v1/", "");
    tablesRead.add(table);
    const rows = {
      project_species: [{ project_id: "p1", grant_number: "R34DA059512", recorded_value: "Mus musculus",
        canonical_name: "Mus musculus", kind: "taxon", common_name: "house mouse", note: null }],
      project_secondary_species: [{ project_id: "p1", grant_number: "R34DA059512", recorded_value: "Cricket",
        canonical_name: "Cricket", kind: "unmapped", common_name: null, note: null }],
      projects: [{ grant_number: "R34DA059512", grants: { title: "Prey capture" },
        study_species: ["Mus musculus"], secondary_species: ["Cricket"] }],
    }[table] ?? [];
    return new Response(JSON.stringify(rows), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  const { listSpecies } = await import(new URL("../../supabase/functions/_shared/kg.ts", import.meta.url).href);
  const result = await listSpecies({ anon: true });
  assert.deepEqual(result.species.map((s) => s.scientificName), ["Mus musculus"]);
  assert.equal(JSON.stringify(result).includes("Cricket"), false, "a secondary species reached list_species");
  assert.equal([...tablesRead].some((t) => /secondary/.test(t)), false, `list_species read ${[...tablesRead].join(", ")}`);
});

test("BBQS-MCP: list_species says it is primary-only; add_secondary_species is a curator tool calling the function", () => {
  const list = mcpTool("list_species");
  assert.ok(list, "list_species is not registered");
  assert.match(list, /handler:\s*async\s*\(\)\s*=>\s*text\(await listSpecies\(ANON\)\)/, "list_species must return listSpecies, the page's list");
  assert.match(list, /Primary species only/, "list_species must tell clients it lists primary species only");
  const add = mcpTool("add_secondary_species");
  assert.ok(add, "add_secondary_species is not registered");
  const handler = add.slice(add.indexOf("handler:"));
  assert.match(handler, /rpcC\("add_secondary_species",\s*\{\s*_grant_number:[^}]*_species:[^}]*_evidence:/, "add_secondary_species must call the add_secondary_species function");
  assert.doesNotMatch(handler, /study_species|confirm_species_candidate/, "add_secondary_species must not write primary species");
  assert.match(add, /do not write SQL/, "add_secondary_species must tell clients not to write SQL");
  const src = read("supabase/functions/bbqs-mcp/index.ts");
  const curators = src.split("const CURATOR_TOOLS = new Set([")[1].split("]);")[0];
  assert.match(curators, /"add_secondary_species"/, "add_secondary_species must be a curator tool");
});

test("the KG carries secondary species as their own slot, named like the column, never as studies_species", () => {
  assert.ok(COLUMN, "no migration adds projects.secondary_species");
  const schema = read("kg/bbqs.linkml.yaml");
  const project = schema.slice(schema.indexOf("\n  Project:"), schema.indexOf("\n  Algorithm:"));
  for (const slot of [COLUMN, `${COLUMN}_unresolved`]) {
    assert.match(project, new RegExp(String.raw`\n      - ${slot}\b`), `the LinkML Project class has no ${slot} slot`);
  }
  const def = schema.match(new RegExp(String.raw`\n  ${COLUMN}:\s*\{([^\n]*)\}`));
  assert.ok(def, `kg/bbqs.linkml.yaml defines no ${COLUMN} slot`);
  assert.match(def[1], /\brange:\s*Species\b/, `${COLUMN} must link to Species nodes`);
  const studied = schema.match(/\n  studies_species:\s*\{[^\n]*slot_uri:\s*([\w:]+)/)?.[1];
  const own = def[1].match(/slot_uri:\s*([\w:]+)/)?.[1];
  assert.notEqual(own ?? `bbqs:${COLUMN}`, studied, `${COLUMN} must not share studies_species' predicate`);

  const py = read("kg/bbqs_kg.py");
  assert.match(py.match(/^PUBLIC_COLUMNS = \{[\s\S]*?^\}/m)?.[0] ?? "", new RegExp(String.raw`"projects":[^}]*\b${COLUMN}\b`),
    `kg/bbqs_kg.py PUBLIC_COLUMNS["projects"] must ask for ${COLUMN}`);
  const loop = py.match(new RegExp(String.raw`for name in p\.get\("${COLUMN}"\) or \[\]:\n([\s\S]*?)\n\n`));
  assert.ok(loop, `kg/bbqs_kg.py does not export projects.${COLUMN}`);
  assert.match(loop[1], new RegExp(String.raw`BBQS\["${COLUMN}"\]`), `the exporter must link ${COLUMN} by its own predicate`);
  assert.doesNotMatch(loop[1], /studies_species/, `the exporter must not write ${COLUMN} as studies_species`);
  assert.equal([...py.matchAll(/p\.get\("study_species"\)/g)].length, 1, "only one exporter loop may read study_species");

  assert.match(read("kg/bbqs.owl.ttl"), new RegExp(String.raw`\nbbqs:${COLUMN} a owl:ObjectProperty ;`), `kg/bbqs.owl.ttl does not declare bbqs:${COLUMN}`);
  assert.match(read("kg/bbqs.shapes.gen.ttl"), new RegExp(String.raw`sh:path bbqs:${COLUMN} \]`), `kg/bbqs.shapes.gen.ttl has no property shape for bbqs:${COLUMN}`);
  const shapes = read("kg/shapes/validation.shapes.ttl");
  const never = shapes.slice(shapes.indexOf("bbqs:SecondaryIsNeverPrimaryShape\n"));
  assert.ok(shapes.includes("bbqs:SecondaryIsNeverPrimaryShape\n"), "kg/shapes/validation.shapes.ttl has no SecondaryIsNeverPrimaryShape");
  assert.match(never, /\$this bbqs:secondary_species \?value ; bbqs:studies_species \?value/,
    "SecondaryIsNeverPrimaryShape must report a Species node that is both a secondary and a studied species");
});
