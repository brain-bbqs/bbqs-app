// Guard: BBQS-MCP list_species (and bbqs-api GET /species) gives the same species, with the same
// project counts, as brain-bbqs.org/species.
//
// WHY. list_species counted raw projects.study_species strings, so one species appeared under
// several names: Humans 7, Homo sapiens 3, Human 1, Humans (Pediatric) 1, Humans (Epilepsy
// Patients) 1, while /species showed Human 13. The page reads the project_species view, which
// resolves each label through species_aliases. The fixture is that view on 2026-12-10, and PAGE is
// what /species rendered from it that day.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const read = (p) => readFileSync(ROOT + p, "utf8").replace(/\r\n/g, "\n");

const fixture = JSON.parse(read("tests/guards/fixtures/project-species-2026-12-10.json"));
const VIEW = fixture.rows.map((r) => ({
  project_id: `project-${r[0]}`,
  ...Object.fromEntries(fixture.columns.map((c, i) => [c, r[i]])),
}));

const PAGE = {
  "Human": 13, "House mouse": 7, "Mongolian gerbil": 2, "Norway rat": 1, "Panther worm": 1,
  "Zebrafish": 1, "Fruit fly": 1, "Cichlid fish": 1, "Mustela putorius furo": 1,
  "Common marmoset": 1, "Domestic sheep": 1, "Brown-headed cowbird": 1, "White-faced capuchin": 1,
};

// The same rows as the projects table holds them, raw labels included, so code that counts
// study_species directly sees exactly what production has.
const PROJECTS = [...new Set(VIEW.map((r) => r.grant_number))].map((g) => ({
  grant_number: g,
  grant_id: null,
  study_species: VIEW.filter((r) => r.grant_number === g && r.recorded_value).map((r) => r.recorded_value),
  keywords: [],
  website: null,
  grants: { title: `Title of ${g}`, abstract: null },
}));

const tablesRead = new Set();
async function listSpeciesOverFixture() {
  globalThis.Deno = { env: { get: () => "http://kg.test" } };
  globalThis.fetch = async (url) => {
    const table = new URL(String(url)).pathname.replace("/rest/v1/", "");
    tablesRead.add(table);
    const body = table === "project_species" ? VIEW : table === "projects" ? PROJECTS : [];
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  const { listSpecies } = await import(new URL("../../supabase/functions/_shared/kg.ts", import.meta.url).href);
  return listSpecies({ anon: true });
}

const result = await listSpeciesOverFixture();

test("list_species gives the species and project counts that /species shows", () => {
  const got = Object.fromEntries(result.species.map((s) => [s.species, s.projectCount]));
  assert.deepEqual(got, PAGE);
  assert.ok(tablesRead.has("project_species"), "list_species must read the view the page reads");
});

test("a population qualifier stays a label under its species, never a species of its own", () => {
  const human = result.species.find((s) => s.scientificName === "Homo sapiens");
  assert.ok(human, "Homo sapiens missing");
  const labels = Object.fromEntries(human.labels.map((l) => [l.label, l.grants]));
  assert.deepEqual(labels["Humans (Pediatric)"], ["R61MH135114"]);
  assert.deepEqual(labels["Humans (Epilepsy Patients)"], ["R61MH135109"]);
  assert.equal(Object.keys(labels).length, 5, "Humans, Human, Homo sapiens and both cohorts");
});

test("values that are not species are listed apart, never dropped", () => {
  const got = result.notSpecies.map((n) => `${n.kind}:${n.grant_number}:${n.label ?? ""}`).sort();
  assert.deepEqual(got, [
    "none:R61MH142354:", "none:U01MH143789:",
    "placeholder:R24MH136632:All Species", "placeholder:U24DA064429:All Species",
  ]);
});

test("the page still builds its list the way list_species does", async () => {
  const page = read("src/pages/Species.tsx");
  assert.match(page, /\.from\("project_species"/, "/species no longer reads project_species");
  assert.match(page, /c\.kind !== "taxon" && c\.kind !== "taxon_assumed"/,
    "/species changed which kinds count as a species; change SPECIES_KINDS in _shared/species-list.ts with it");
  const { SPECIES_KINDS } = await import(
    new URL("../../supabase/functions/_shared/species-list.ts", import.meta.url).href);
  assert.deepEqual([...SPECIES_KINDS], ["taxon", "taxon_assumed"]);
});
