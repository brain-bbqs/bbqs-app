// Guard: kg/table_map.yaml lists every table, view and in-graph column the migrations create, and the
// committed anon export carries no column the manifest calls members- or curators-only (#522).
//
// The manifest is built from the live catalog (`python kg/table_map.py refresh`); this guard is the
// part a PR can't skip: a migration that adds a table, a view or a column to an in-graph table fails
// here until the manifest says where it goes in the graph and who may read it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const MIGRATIONS = join(ROOT, "supabase", "migrations");
const read = (p) => readFileSync(join(ROOT, p), "utf8").replace(/\r\n/g, "\n");
const IN_GRAPH = new Set(["class", "attributes", "link"]);
const MAPPED = new Set([...IN_GRAPH, "provenance"]);   // provenance: mapped, its form still open (#522 OQ1)
const TIERS = new Set(["public", "members", "curators"]);

/** Split a flow-map / flow-list body on top-level commas, quotes respected. */
function splitTop(s) {
  const out = [];
  let depth = 0, quote = null, cur = "";
  for (let i = 0; i < s.length; i += 1) {
    const ch = s[i];
    if (quote) { cur += ch; if (ch === "\\") { cur += s[++i]; } else if (ch === quote) quote = null; continue; }
    if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
    if ("{[".includes(ch)) depth += 1;
    if ("}]".includes(ch)) depth -= 1;
    if (ch === "," && depth === 0) { out.push(cur.trim()); cur = ""; continue; }
    cur += ch;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

function scalar(v) {
  v = v.trim();
  if (v.startsWith('"')) return JSON.parse(v);
  if (v.startsWith("{")) return Object.fromEntries(splitTop(v.slice(1, -1)).map((kv) => {
    const i = kv.indexOf(":");
    return [kv.slice(0, i).trim(), scalar(kv.slice(i + 1))];
  }));
  if (v.startsWith("[")) return splitTop(v.slice(1, -1)).map(scalar);
  if (v === "null") return null;
  if (v === "true" || v === "false") return v === "true";
  return v;
}

/** kg/table_map.yaml in the one-line-per-column form table_map.py writes. */
export function parseManifest(text) {
  const doc = { tables: {}, views: {} };
  let section = null, rel = null, inCols = false;
  for (const line of text.replace(/\r\n/g, "\n").split("\n")) {
    if (/^\s*(#|$)/.test(line)) continue;
    let m;
    if ((m = line.match(/^(tables|views):$/))) { section = m[1]; rel = null; continue; }
    if ((m = line.match(/^ {2}([a-z0-9_]+):$/))) { rel = doc[section][m[1]] = { columns: {} }; inCols = false; continue; }
    if (/^ {4}columns:$/.test(line)) { inCols = true; continue; }
    if ((m = line.match(/^ {4}([a-z_]+): (.+)$/))) { rel[m[1]] = scalar(m[2]); inCols = false; continue; }
    if (inCols && (m = line.match(/^ {6}([a-z0-9_]+):\s+(\{.*\})$/))) { rel.columns[m[1]] = scalar(m[2]); continue; }
    throw new Error(`kg/table_map.yaml: cannot read line ${JSON.stringify(line)}`);
  }
  return doc;
}

/** SQL with comments blanked, split into statements on semicolons outside single quotes. Dollar-quoted
 *  bodies are left open on purpose: a DO block's ALTER TABLE ... ADD COLUMN is a real one. */
export function statements(sql) {
  const code = sql.replace(/\/\*[\s\S]*?\*\//g, " ").replace(/--[^\n]*/g, " ");
  const out = [];
  let cur = "", quote = false;
  for (const ch of code) {
    if (ch === "'") quote = !quote;
    if (ch === ";" && !quote) { out.push(cur.replace(/\s+/g, " ").trim()); cur = ""; continue; }
    cur += ch;
  }
  if (cur.trim()) out.push(cur.replace(/\s+/g, " ").trim());
  return out.filter(Boolean);
}

const NAME = String.raw`(?:public\.)?"?([a-z0-9_]+)"?`;
const OTHER_SCHEMA = /^(?:"?(?!public\b)[a-z0-9_]+"?\.)/i;
const NOT_A_COLUMN = /^(constraint|primary|unique|foreign|check|exclude|like)\b/i;

/** Columns of a CREATE TABLE body: each top-level item that is not a table constraint. */
function createColumns(body) {
  return splitTop(body).filter((it) => !NOT_A_COLUMN.test(it))
    .map((it) => it.match(/^"?([a-z0-9_]+)"?/i)?.[1]?.toLowerCase()).filter(Boolean);
}

/** {tables: Map(name -> Set(columns)), views: Set} that the migrations leave behind, in file order. */
export function schemaFromMigrations(files) {
  const tables = new Map();
  const views = new Set();
  const list = (s) => s.split(",").map((x) => x.trim().replace(/^public\./i, "").replace(/"/g, "").toLowerCase())
    .filter((x) => !x.includes("."));
  const DDL = /\b(?:create (?:or replace )?(?:unlogged )?(?:materialized )?(?:table|view)|alter (?:materialized )?(?:table|view)|drop (?:materialized )?(?:table|view))\b/i;
  for (const [, sql] of files) {
    for (const whole of statements(sql)) {
      const at = whole.search(DDL);                 // inside DO $$ BEGIN ... IF ... THEN <ddl>
      if (at < 0) continue;
      const st = whole.slice(at);
      let m;
      if ((m = st.match(new RegExp(String.raw`^create (?:unlogged )?table (?:if not exists )?(\S+)`, "i")))) {
        if (OTHER_SCHEMA.test(m[1])) continue;
        const t = st.match(new RegExp(String.raw`^create (?:unlogged )?table (?:if not exists )?${NAME}`, "i"))[1].toLowerCase();
        const open = st.indexOf("(");
        const cols = !/ as select /i.test(st) && open > 0 && !/ partition of /i.test(st)
          ? createColumns(st.slice(open + 1, st.lastIndexOf(")"))) : [];
        if (!tables.has(t)) tables.set(t, new Set());
        cols.forEach((c) => tables.get(t).add(c));
      } else if ((m = st.match(/^alter table (?:if exists )?(?:only )?(\S+) (.*)$/i))) {
        if (OTHER_SCHEMA.test(m[1])) continue;
        const t = m[1].replace(/^public\./i, "").replace(/"/g, "").toLowerCase();
        if (!/^[a-z0-9_]+$/.test(t)) continue;           // EXECUTE format('ALTER TABLE %I ...'): not readable here
        for (const action of splitTop(m[2])) {
          let a;
          if ((a = action.match(/^rename to "?([a-z0-9_]+)"?/i))) {
            if (tables.has(t)) { tables.set(a[1].toLowerCase(), tables.get(t)); tables.delete(t); }
          } else if ((a = action.match(/^rename (?:column )?"?([a-z0-9_]+)"? to "?([a-z0-9_]+)"?/i))) {
            if (tables.has(t) && !/^constraint$/i.test(a[1])) { tables.get(t).delete(a[1].toLowerCase()); tables.get(t).add(a[2].toLowerCase()); }
          } else if ((a = action.match(/^add (?:column )?(?:if not exists )?"?([a-z0-9_]+)"?/i))) {
            if (NOT_A_COLUMN.test(action.slice(4).trim())) continue;
            if (!tables.has(t)) tables.set(t, new Set());
            tables.get(t).add(a[1].toLowerCase());
          } else if ((a = action.match(/^drop (?:column )?(?:if exists )?"?([a-z0-9_]+)"?/i))) {
            if (/^drop (constraint|not null|default|expression|identity)\b/i.test(action)) continue;
            if (tables.has(t)) tables.get(t).delete(a[1].toLowerCase());
          }
        }
      } else if ((m = st.match(/^drop table (?:if exists )?(.+?)(?: cascade| restrict)?$/i))) {
        list(m[1]).forEach((t) => tables.delete(t));
      } else if ((m = st.match(new RegExp(String.raw`^create (?:or replace )?(?:materialized )?view (?:if not exists )?(\S+)`, "i")))) {
        if (!OTHER_SCHEMA.test(m[1])) views.add(m[1].replace(/^public\./i, "").replace(/"/g, "").toLowerCase());
      } else if ((m = st.match(/^drop (?:materialized )?view (?:if exists )?(.+?)(?: cascade| restrict)?$/i))) {
        list(m[1]).forEach((v) => views.delete(v));
      } else if ((m = st.match(/^alter (?:materialized )?view (?:if exists )?(\S+) rename to "?([a-z0-9_]+)"?/i))) {
        const v = m[1].replace(/^public\./i, "").replace(/"/g, "").toLowerCase();
        if (views.delete(v)) views.add(m[2].toLowerCase());
      }
    }
  }
  return { tables, views };
}

/** What the migrations create that the manifest does not say, as messages. */
export function manifestGaps(schema, doc) {
  const out = [];
  for (const [t, cols] of schema.tables) {
    const spec = doc.tables[t] ?? doc.views[t];
    if (!spec) { out.push(`table ${t} is created by a migration but is not in kg/table_map.yaml`); continue; }
    if (!MAPPED.has(spec.graph)) continue;
    for (const c of cols) if (!spec.columns[c]) out.push(`${t}.${c} is added by a migration but is not in kg/table_map.yaml`);
  }
  for (const v of schema.views) if (!doc.views[v] && !doc.tables[v]) out.push(`view ${v} is created by a migration but is not in kg/table_map.yaml`);
  return out;
}

/** What is malformed in the manifest itself. */
export function manifestProblems(doc) {
  const out = [];
  for (const [section, rels] of Object.entries(doc)) {
    for (const [t, spec] of Object.entries(rels)) {
      const kinds = section === "tables" ? ["class", "attributes", "link", "provenance", "out"] : ["class", "provenance", "view"];
      if (!kinds.includes(spec.graph)) out.push(`${t}: graph is ${JSON.stringify(spec.graph)}, not one of ${kinds.join("/")}`);
      if (spec.graph === "out" && !spec.reason) out.push(`${t}: out of the graph with no reason`);
      if (spec.graph === "provenance" && !spec.decision) out.push(`${t}: provenance with no decision recorded`);
      if (!MAPPED.has(spec.graph)) continue;
      if (!spec.node) out.push(`${t}: in the graph with no node template`);
      if (!Object.keys(spec.columns).length) out.push(`${t}: in the graph with no columns`);
      for (const [c, col] of Object.entries(spec.columns)) {
        if (!col.slot) out.push(`${t}.${c}: no slot`);
        if (!TIERS.has(col.vis)) out.push(`${t}.${c}: vis is ${JSON.stringify(col.vis)}`);
      }
      for (const key of (spec.node ?? "").matchAll(/\{([a-z0-9_]+)\}/g)) {
        if (!spec.columns[key[1]]) out.push(`${t}: node template names ${key[1]}, which is not a column`);
      }
    }
  }
  return out;
}

// Slots the anon exporter derives rather than copies: each from the columns that feed it.
const DERIVED = {
  mechanism: [["grants", "grant_number"]],
  studies_species: [["projects", "study_species"]],
  study_scope: [["projects", "study_species"]],
  member_of_group: [["investigators", "working_groups"]],
  aliases: [["species_aliases", "alias"], ["species_aliases", "canonical"], ["species_aliases", "common_name"], ["device_manufacturers", "aliases"], ["device_models", "aliases"]],
  device_category: [["device_models", "device_class"]],
  dataset_species: [["dandisets", "species"]],
  uses_device_category: [["grant_methods_evidence", "device_class"], ["device_class_crosswalk", "category_key"]],
  uses_software: [["project_software_tools", "relation"]],
};

/** bbqs: slots an anon export uses that only members- or curators-only columns feed. `dynamic` lists the
 *  slots a link whose predicate is a column value ("{predicate}") may write, from the exporter. */
export function privateSlotsInExport(ttl, doc, dynamic = []) {
  const feeds = new Map();
  const add = (slot, t, c, vis) => { if (!feeds.has(slot)) feeds.set(slot, []); feeds.get(slot).push({ t, c, vis }); };
  for (const rels of Object.values(doc)) {
    for (const [t, spec] of Object.entries(rels)) {
      if (!MAPPED.has(spec.graph)) continue;
      for (const [c, col] of Object.entries(spec.columns)) {
        if (!col.slot.startsWith("@") && !col.slot.startsWith("{")) add(col.slot, t, c, col.vis);
      }
      if (spec.graph === "link") {
        const col = spec.link.slot.match(/^\{(\w+)\}$/)?.[1];
        for (const slot of col ? dynamic : [spec.link.slot]) add(slot, t, col ?? spec.link.from, spec.columns[col ?? spec.link.from].vis);
      }
    }
  }
  for (const [slot, cols] of Object.entries(DERIVED)) {
    for (const [t, c] of cols) add(slot, t, c, (doc.tables[t] ?? doc.views[t])?.columns?.[c]?.vis ?? "curators");
  }
  const used = new Set([...ttl.matchAll(/\bbbqs:([a-z][a-z0-9_]*)\b/g)].map((m) => m[1]));
  const out = [];
  for (const slot of used) {
    const from = feeds.get(slot);
    if (!from) out.push(`bbqs:${slot}: no column in kg/table_map.yaml feeds it`);
    else if (!from.some((f) => f.vis === "public")) {
      out.push(`bbqs:${slot}: fed only by ${from.map((f) => `${f.t}.${f.c} (${f.vis})`).join(", ")}`);
    }
  }
  return out.sort();
}

const MANIFEST = parseManifest(read("kg/table_map.yaml"));
const migrationFiles = () => readdirSync(MIGRATIONS).filter((f) => f.endsWith(".sql")).sort()
  .map((f) => [f, readFileSync(join(MIGRATIONS, f), "utf8")]);

test("the migration reader follows create, add, rename and drop", () => {
  const s = schemaFromMigrations([
    ["a.sql", `CREATE TABLE public.foo (id uuid primary key, name text, CONSTRAINT x UNIQUE (name));
               create table if not exists "bar" (id int); create temp table tmp (x int);
               CREATE TABLE sandbox.zed (id int);
               ALTER TABLE public.foo ADD COLUMN IF NOT EXISTS email text, ADD CONSTRAINT y CHECK (true);
               -- ALTER TABLE foo ADD COLUMN commented_out text;
               DO $$ BEGIN ALTER TABLE foo ADD COLUMN inner_col int; END $$;
               ALTER TABLE foo RENAME COLUMN name TO full_name; ALTER TABLE bar RENAME TO baz;
               ALTER TABLE foo DROP COLUMN IF EXISTS email; ALTER TABLE foo DROP CONSTRAINT x;
               CREATE OR REPLACE VIEW public.v1 AS SELECT 1; CREATE VIEW v2 AS SELECT 2; DROP VIEW IF EXISTS v2;`],
    ["b.sql", "DROP TABLE IF EXISTS public.gone; CREATE TABLE gone (id int); DROP TABLE gone CASCADE;"],
  ]);
  assert.deepEqual([...s.tables.keys()].sort(), ["baz", "foo"]);
  assert.deepEqual([...s.tables.get("foo")].sort(), ["full_name", "id", "inner_col"]);
  assert.deepEqual([...s.views], ["v1"]);
});

test("the guard goes RED on a manifest that misses a table, a column or a view", () => {
  const schema = { tables: new Map([["foo", new Set(["id", "new_col"])], ["bar", new Set(["id"])], ["off", new Set(["x"])]]), views: new Set(["v1"]) };
  const doc = { tables: { foo: { graph: "class", columns: { id: {} } }, off: { graph: "out", columns: {} } }, views: {} };
  assert.deepEqual(manifestGaps(schema, doc), [
    "foo.new_col is added by a migration but is not in kg/table_map.yaml",
    "table bar is created by a migration but is not in kg/table_map.yaml",
    "view v1 is created by a migration but is not in kg/table_map.yaml",
  ]);
});

test("every table, view and in-graph column the migrations create is in kg/table_map.yaml", () => {
  const schema = schemaFromMigrations(migrationFiles());
  assert.ok(schema.tables.size > 40, `the migration reader found only ${schema.tables.size} tables`);
  assert.deepEqual(manifestGaps(schema, MANIFEST), [],
    "Add it to kg/table_map.yaml: run `python kg/table_map.py refresh` once the migration is applied, then "
    + "give each new in-graph column its slot (and an out-of-graph table its reason).");
});

test("kg/table_map.yaml is well formed: every in-graph column has a slot and a visibility", () => {
  assert.ok(Object.keys(MANIFEST.tables).length >= 78 && Object.keys(MANIFEST.views).length >= 22,
    "the manifest should list every table and view in public");
  assert.deepEqual(manifestProblems(MANIFEST), []);
});

test("the private-slot check flags a slot fed only by non-public columns, and passes a public one", () => {
  const doc = { tables: { people: { graph: "class", columns: {
    id: { slot: "@id", vis: "public" }, name: { slot: "name", vis: "public" }, email: { slot: "email", vis: "curators" } } } }, views: {} };
  assert.deepEqual(privateSlotsInExport("bid:x bbqs:name \"A\" ; bbqs:email \"a@b\" .", doc),
    ["bbqs:email: fed only by people.email (curators)"]);
  assert.deepEqual(privateSlotsInExport("bid:x bbqs:name \"A\" .", doc), []);
});

test("the committed anon export holds no members- or curators-only column (kg/export/bbqs.ttl)", () => {
  const ttl = read("kg/export/bbqs.ttl").replace(/^@prefix[^\n]*\n/gm, "");
  const triples = ttl.replace(/"(?:[^"\\]|\\.)*"/g, '""');   // a slot name inside a literal is not a slot
  const classes = new Set([...triples.matchAll(/\ba bbqs:([A-Z]\w*)/g)].map((m) => m[1]));
  const linkSlots = read("kg/bbqs_kg.py").match(/^RESOURCE_LINK_SLOTS = frozenset\(\{([^}]*)\}\)/m);
  const dynamic = linkSlots ? [...linkSlots[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]) : [];
  const bad = privateSlotsInExport(triples.replace(/\bbbqs:[A-Z]\w*/g, ""), MANIFEST, dynamic);
  assert.ok(classes.size > 5, "kg/export/bbqs.ttl looks empty");
  assert.deepEqual(bad, [], "A slot in the public export that no public column feeds: either the exporter "
    + "reads a column anon may not, or kg/table_map.yaml has the wrong slot for it.");
});

test("the anon exporter's column lists name only public columns", () => {
  const py = read("kg/bbqs_kg.py");
  const block = py.match(/^PUBLIC_COLUMNS = \{([\s\S]*?)^\}/m);
  assert.ok(block, "kg/bbqs_kg.py has no PUBLIC_COLUMNS");
  const bad = [];
  for (const [, obj, body] of block[1].matchAll(/"([a-z_]+)":\s*((?:"[^"]*"\s*)+),?/g)) {
    const spec = MANIFEST.tables[obj] ?? MANIFEST.views[obj];
    const base = spec?.graph === "view" ? MANIFEST.tables[spec.reads?.[0]] : spec;
    for (const c of body.replace(/"\s*"/g, "").replace(/"/g, "").split(",").map((x) => x.trim()).filter(Boolean)) {
      const vis = base?.columns?.[c]?.vis;
      if (vis && vis !== "public") bad.push(`PUBLIC_COLUMNS["${obj}"] names ${c}, which kg/table_map.yaml says is ${vis}`);
    }
  }
  assert.deepEqual(bad, []);
});
