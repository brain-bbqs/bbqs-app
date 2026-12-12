// The species list as brain-bbqs.org/species builds it (src/pages/Species.tsx): rows of the
// project_species view, which resolves each recorded label through species_aliases, grouped by
// canonical name. tests/guards/list-species-matches-page holds the tool and the page together.

export type ProjectSpeciesRow = {
  project_id: string;
  grant_number: string | null;
  recorded_value: string | null;
  canonical_name: string | null;
  kind: string;
  common_name: string | null;
  note: string | null;
};

export type SpeciesCandidate = {
  grant_number: string;
  candidate: string;
  common_name: string | null;
  evidence: string;
  source: string;
  confidence: string;
};

/** The view's kinds that name a species. The others (category, placeholder, unmapped, none) do not. */
export const SPECIES_KINDS: readonly string[] = ["taxon", "taxon_assumed"];

export type SpeciesEntry = {
  species: string;
  scientificName: string;
  commonName: string | null;
  assumed: boolean;
  projectCount: number;
  projects: string[];
  grants: string[];
  labels: { label: string; grants: string[] }[];
};

export type NotSpeciesEntry = {
  grant_number: string | null;
  label: string | null;
  kind: string;
  note: string | null;
  candidates: Omit<SpeciesCandidate, "grant_number">[];
};

export type SpeciesList = { species: SpeciesEntry[]; notSpecies: NotSpeciesEntry[] };

// Same reduction as coreGrantNumber in src/lib/grantNumber.ts; the two tables are compared through it.
const core = (g: string | null | undefined) =>
  (g ?? "").trim().toUpperCase().replace(/-\d+$/, "").replace(/^\d+/, "");

export function aggregateSpecies(
  rows: ProjectSpeciesRow[],
  titleOf: (grantNumber: string) => string | null | undefined = () => null,
  candidates: SpeciesCandidate[] = [],
): SpeciesList {
  type Group = {
    commonName: string | null;
    assumed: boolean;
    grants: Set<string>;
    labels: Map<string, Set<string>>;
  };
  const groups = new Map<string, Group>();
  const notSpecies: NotSpeciesEntry[] = [];

  for (const r of rows) {
    const grant = r.grant_number ?? r.project_id;
    if (!SPECIES_KINDS.includes(r.kind)) {
      notSpecies.push({
        grant_number: r.grant_number,
        label: r.recorded_value,
        kind: r.kind,
        note: r.note,
        candidates: candidates
          .filter((c) => core(c.grant_number) === core(r.grant_number))
          .map(({ candidate, common_name, evidence, source, confidence }) => ({ candidate, common_name, evidence, source, confidence })),
      });
      continue;
    }
    const key = r.canonical_name || r.recorded_value;
    if (!key) continue;
    const g = groups.get(key) ??
      { commonName: null, assumed: false, grants: new Set(), labels: new Map() };
    g.commonName = g.commonName || r.common_name || null;
    g.assumed = g.assumed || r.kind === "taxon_assumed";
    g.grants.add(grant);
    if (r.recorded_value) {
      const label = g.labels.get(r.recorded_value) ?? new Set<string>();
      label.add(grant);
      g.labels.set(r.recorded_value, label);
    }
    groups.set(key, g);
  }

  const species = [...groups.entries()].map(([scientificName, g]): SpeciesEntry => {
    const grants = [...g.grants].sort();
    return {
      species: g.commonName ? g.commonName.charAt(0).toUpperCase() + g.commonName.slice(1) : scientificName,
      scientificName,
      commonName: g.commonName,
      assumed: g.assumed,
      projectCount: grants.length,
      projects: grants.map((gn) => titleOf(gn) || gn),
      grants,
      labels: [...g.labels.entries()]
        .map(([label, gs]) => ({ label, grants: [...gs].sort() }))
        .sort((a, b) => a.label.localeCompare(b.label)),
    };
  }).sort((a, b) => b.projectCount - a.projectCount || a.species.localeCompare(b.species));

  notSpecies.sort((a, b) =>
    a.kind.localeCompare(b.kind) || (a.label ?? "").localeCompare(b.label ?? "") ||
    (a.grant_number ?? "").localeCompare(b.grant_number ?? ""));

  return { species, notSpecies };
}
