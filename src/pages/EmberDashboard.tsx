import { Fragment, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { selectWithOptionalColumns } from "@/lib/optionalColumns";
import { formatBytes } from "@/lib/formatBytes";
import { PageMeta } from "@/components/PageMeta";
import emberConfig from "@/config/ember.json";
import "@/styles/ember-dashboard.css";

// EMBER dashboard: what the consortium has deposited in EMBER, from Cody Baker's public daily cache
// (ember-cache/dashboard-summaries), which scripts/ember/build-ember-summaries.mjs reads at build time
// into data/ember-summaries.json. No key or login anywhere: the cache publishes only what an anonymous
// reader can see. Open datasets have a full record; embargoed ones only their ASH status, so they are
// shown as counts, never as cards.
//
// src/config/ember.json `instance` says which archive the cache reads (sandbox now, production once
// ember-cache/dashboard-summaries#2 is done). Our own database supplies what the cache does not:
// grant titles and each project's study species (the fallback when EMBER records none, e.g. the
// Kemere sheep project R34DA059514), and, for production IDs only, curator-hidden test uploads (#506)
// and the grant links ember-dandiset-sync keeps. The sandbox reuses production IDs, so those two
// must not be applied to it.

type Instance = keyof typeof emberConfig.instances;
const INSTANCE = emberConfig.instance as Instance;
const ARCHIVE = emberConfig.instances[INSTANCE].archive;
const PRODUCTION_IDS = emberConfig.instances[INSTANCE].productionIds;
const DATA_URL = `${import.meta.env.BASE_URL}data/ember-summaries.json`;

const SPECIES = ["Human", "Mouse", "Rat", "Gerbil", "Songbird", "Fish", "Fly", "Ferret", "Sheep", "Marmoset", "Other model"] as const;
const NOT_RECORDED = "Not recorded";
const BASE_MODS = [
  { k: "video", label: "Video / pose" }, { k: "audio", label: "Audio / vocal" }, { k: "neural", label: "Neural recording" },
  { k: "imaging", label: "Optical imaging" }, { k: "physio", label: "Physiology" }, { k: "wearable", label: "Wearables / EMA" },
] as const;
const OTHER_MOD = { k: "other", label: "Other" } as const;
type ModKey = (typeof BASE_MODS)[number]["k"] | "other";
const MODL: Record<ModKey, string> = { ...Object.fromEntries(BASE_MODS.map((m) => [m.k, m.label])), other: OTHER_MOD.label } as Record<ModKey, string>;
const STAGES = ["Uncurated", "Curated", "Published"] as const;
type Stage = (typeof STAGES)[number];

// The cache's real data-type fields -> the six columns. NWB modalities are the ones `dandi organize`
// writes into file names; BIDS datatypes are the folder names. Audio and video files also count by
// their media type, since neither NWB nor BIDS has an audio modality. Anything else goes to "Other".
const NWB_MOD: Record<string, ModKey> = { ecephys: "neural", icephys: "neural", ophys: "imaging", image: "video", behavior: "video" };
const BIDS_MOD: Record<string, ModKey> = {
  beh: "video", motion: "video", ieeg: "neural", eeg: "neural", meg: "neural", ecephys: "neural", icephys: "neural",
  micr: "imaging", physio: "physio", nirs: "physio",
};
// Species names as EMBER gives them ("Mus musculus - House mouse") or as our projects table does
// ("Ovis aries"). Only species fields are matched, never titles.
const SPECIES_RE: [string, RegExp][] = [
  ["Human", /\b(homo sapiens|humans?)\b/i],
  ["Mouse", /\b(mus musculus|mouse|mice)\b/i],
  ["Rat", /\b(rattus|rats?)\b/i],
  ["Gerbil", /\b(meriones|gerbils?)\b/i],
  ["Songbird", /\b(taeniopygia|zebra finch|songbird|lonchura|serinus)\b/i],
  ["Fish", /\b(danio|zebrafish|fish|astyanax|oryzias)\b/i],
  ["Fly", /\b(drosophila|fly)\b/i],
  ["Ferret", /\b(mustela|ferrets?)\b/i],
  ["Sheep", /\b(ovis|sheep)\b/i],
  ["Marmoset", /\b(callithrix|marmosets?)\b/i],
];
const speciesRow = (names: string[]) => {
  // Placeholders are not species: "Unidentified" in EMBER, "All Species" on the coordinating grant.
  const real = names.filter((s) => s && !/unidentified|all species|various|multiple|^n\/?a$/i.test(s.trim()));
  if (!real.length) return null;
  return SPECIES_RE.find(([, re]) => real.some((s) => re.test(s)))?.[0] ?? "Other model";
};

// ---------- cache records ----------
type Ash = {
  project: string; role: "incoming" | "standardized" | string; counterpart: string | null;
  // null = unknown: the build's stopgap knows which datasets ASH works on, not how far it has got.
  sessions_converted: number | null; sessions_uploaded: number | null; sessions_pending: number | null; sessions_failed: number | null;
  upload_pending: boolean | null; last_run: string | null;
};
type Issue = { number: number; title: string; state: string; url: string };
type OpenRecord = {
  access: "open"; name: string; url: string; status: string; created: string; modified: string;
  latest_published_version: string | null; contributors: { name: string; roles: string[] }[];
  awards: { funder: string; number: string; nih_project: string | null; nih_serial: string | null }[];
  species: string[]; approaches: string[]; measurement_techniques: string[]; variables_measured: string[]; data_standards: string[];
  files: number; bytes: number; encoding_formats: Record<string, number>; nwb_modalities: string[]; bids_datatypes: string[];
  subjects: number | null; sessions: number | null; sessions_per_subject: { min: number; median: number; max: number } | null;
  ash: Ash[]; issues: Issue[];
};
type EmbargoedRecord = { access: "embargoed"; ash: Ash[]; issues: Issue[] };
type Summaries = {
  instance: string; source: string; format?: string; builtAt: string; error?: string;
  ashGrants?: Record<string, string>; ashSpecies?: Record<string, string>; records?: Record<string, OpenRecord | EmbargoedRecord>;
};

type GrantLink = { grant_number: string; title: string | null };
type Item = {
  id: string; name: string; contact: string | null; files: number; bytes: number;
  n: number | null; sessions: number | null; spp: OpenRecord["sessions_per_subject"]; perSubject: number | null;
  species: string; speciesFromGrant: boolean; speciesFromPeople: boolean; human: boolean;
  mods: ModKey[]; types: string[]; techniques: string[]; standards: string[]; variables: string[]; formats: Record<string, number>;
  stage: Stage; status: string; published: string | null; awards: string[]; meta: number; modified: string | null;
  grants: GrantLink[]; ash: Ash[]; issues: Issue[];
};
/** mods: the data types the grant's project profile declares (produce_data_modality), since EMBER
 *  shares nothing about an embargoed dataset's contents. */
type Embargoed = { id: string; species: string; grants: GrantLink[]; ash: Ash[]; issues: Issue[]; mods: ModKey[]; declared: string[] };

const uniq = <T,>(xs: T[]) => Array.from(new Set(xs));
/** "NANTHIA W SUTHANA", "Suthana, Nanthia" -> lowercase name words, initials dropped. */
const nameTokens = (name: string) => name.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").split(/[^a-z]+/).filter((t) => t.length > 1);
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const techniqueLabel = (s: string) => cap(s.replace(/\s+technique$/i, "").trim());
const standardLabel = (s: string) => s.replace(/^Neurodata Without Borders \(NWB\)$/i, "NWB").replace(/^Brain Imaging Data Structure \(BIDS\)$/i, "BIDS");
const fmt = (n: number) => Math.round(n).toLocaleString("en-US");
const short = (b: number) => formatBytes(b).replace(".0 ", " ");
const plural = (n: number, w: string) => `${fmt(n)} ${w}${n === 1 ? "" : "s"}`;
/** "R34DA059514", "1R34DA059514-01" -> "DA059514": the cache's nih_serial, stable across R61 -> R33. */
const serialOf = (grant: string) => /\d?[A-Z]\d{2}([A-Z]{2}\d{6})/.exec(grant.toUpperCase().replace(/\s+/g, ""))?.[1] ?? null;
const archiveUrl = (id: string) => `${ARCHIVE}/dandiset/${id}`;

function modsOf(r: OpenRecord): ModKey[] {
  const out: ModKey[] = [];
  for (const m of r.nwb_modalities) out.push(NWB_MOD[m] ?? "other");
  for (const b of r.bids_datatypes) out.push(BIDS_MOD[b] ?? "other");
  for (const t of Object.keys(r.encoding_formats || {})) {
    if (t.startsWith("audio/")) out.push("audio");
    if (t.startsWith("video/")) out.push("video");
  }
  return uniq(out);
}

/** A project's own data-modality labels ("Video / Optical (Egocentric)", "Neural (iEEG/single-neuron)",
 *  "Audio-Visual") -> grid columns. Labels about metadata or modeling map to nothing. */
const DECLARED_MOD: [ModKey, RegExp][] = [
  ["video", /video|optical|pose|behavio|camera|kinematic|musculoskeletal|tracking|visual/i],
  ["audio", /audio|acoustic|vocal|sound/i],
  ["neural", /neural|neuron|eeg|ephys|electrophys|spike|\blfp\b/i],
  ["imaging", /calcium|two.photon|imaging|fmri|miniscope|fluoresc/i],
  ["physio", /physio|heart|cardiac|biochem|cortisol|respirat|biophys|\bemg\b/i],
  ["wearable", /wearable|\bema\b|\bgps\b|acceler|\bimu\b|smartphone/i],
];
function declaredMods(labels: string[]): ModKey[] {
  return DECLARED_MOD.filter(([, re]) => labels.some((l) => re.test(l))).map(([k]) => k);
}

type Local = {
  grantBySerial: Map<string, GrantLink>;
  speciesBySerial: Map<string, string[]>;
  modsBySerial: Map<string, string[]>;
  /** Our investigators (name tokens) and the grants each is on, from the grant roster. */
  people: { tokens: Set<string>; grants: string[] }[];
  hidden: Set<string>;
  mirrorLinks: Map<string, GrantLink[]>;
};

// Typed as a plain string: supabase-js's select parser recurses too deep on a JSON path (TS2589).
const PROJECT_MODS_SELECT: string = "mods:metadata->produce_data_modality, grant:grants!inner(grant_number)";

/** Our database: grants and their study species; for production IDs also hidden uploads and grant links. */
async function fetchLocal(): Promise<Local> {
  const [grants, projects, mirror, links, modRows, investigators, roster] = await Promise.all([
    supabase.from("grants").select("grant_number, title"),
    supabase.from("projects").select("study_species, grant:grants!inner(grant_number)"),
    PRODUCTION_IDS
      ? selectWithOptionalColumns<{ id: string; dandiset_id: string; hidden?: boolean }[]>("dandisets", "id, dandiset_id", ["hidden"], (q) => q.eq("instance", "ember"))
      : Promise.resolve({ data: [], error: null }),
    PRODUCTION_IDS
      ? supabase.from("grant_dandisets").select("dandiset_id, grant:grants(grant_number, title)")
      : Promise.resolve({ data: [], error: null }),
    // Separate query so a missing metadata key only loses embargoed data types, not species.
    supabase.from("projects").select(PROJECT_MODS_SELECT),
    supabase.from("investigators_public").select("id, name"),
    supabase.from("grant_investigators").select("investigator_id, grant:grants(grant_number)"),
  ]);
  const grantBySerial = new Map<string, GrantLink>();
  for (const g of (grants.data as GrantLink[] | null) || []) {
    const s = serialOf(g.grant_number);
    if (s) grantBySerial.set(s, g);
  }
  const speciesBySerial = new Map<string, string[]>();
  type ProjectRow = { study_species: string[] | null; grant: { grant_number: string } | null };
  for (const p of (projects.data as unknown as ProjectRow[] | null) || []) {
    const s = p.grant ? serialOf(p.grant.grant_number) : null;
    if (s && p.study_species?.length) speciesBySerial.set(s, uniq([...(speciesBySerial.get(s) || []), ...p.study_species]));
  }
  const modsBySerial = new Map<string, string[]>();
  type ModRow = { mods: unknown; grant: { grant_number: string } | null };
  for (const p of (modRows.data as unknown as ModRow[] | null) || []) {
    const s = p.grant ? serialOf(p.grant.grant_number) : null;
    const list = Array.isArray(p.mods) ? p.mods.map(String) : typeof p.mods === "string" ? p.mods.split(/[;,]/) : [];
    if (s && list.length) modsBySerial.set(s, uniq([...(modsBySerial.get(s) || []), ...list.map((x) => x.trim()).filter(Boolean)]));
  }
  const rows = (mirror.data as { id: string; dandiset_id: string; hidden?: boolean }[] | null) || [];
  const idToDandiset = new Map(rows.map((m) => [m.id, m.dandiset_id]));
  const hidden = new Set(rows.filter((m) => m.hidden === true).map((m) => m.dandiset_id));
  const mirrorLinks = new Map<string, GrantLink[]>();
  type LinkRow = { dandiset_id: string; grant: GrantLink | null };
  for (const l of (links.data as unknown as LinkRow[] | null) || []) {
    const ds = idToDandiset.get(l.dandiset_id);
    if (ds && l.grant?.grant_number) mirrorLinks.set(ds, [...(mirrorLinks.get(ds) || []), l.grant]);
  }
  const grantsOf = new Map<string, string[]>();
  type RosterRow = { investigator_id: string; grant: { grant_number: string } | null };
  for (const r of (roster.data as unknown as RosterRow[] | null) || []) {
    if (r.grant?.grant_number) grantsOf.set(r.investigator_id, [...(grantsOf.get(r.investigator_id) || []), r.grant.grant_number]);
  }
  const people = ((investigators.data as { id: string; name: string | null }[] | null) || [])
    .filter((i) => i.name && grantsOf.has(i.id))
    .map((i) => ({ tokens: new Set(nameTokens(i.name as string)), grants: uniq(grantsOf.get(i.id) as string[]) }));
  return { grantBySerial, speciesBySerial, modsBySerial, people, hidden, mirrorLinks };
}

const noLocal = (): Local => ({ grantBySerial: new Map(), speciesBySerial: new Map(), modsBySerial: new Map(), people: [], hidden: new Set(), mirrorLinks: new Map() });

function build(sum: Summaries, local: Local) {
  const records = sum.records || {};
  // A serial that is not one of our grants shows as the award number EMBER gave (R37NS061963), not the bare serial.
  const linkSerials = (serials: string[], label: Record<string, string> = {}) =>
    uniq(serials).map((s) => local.grantBySerial.get(s) ?? { grant_number: label[s] ?? s, title: null });
  const grantsFor = (id: string, serials: string[], label?: Record<string, string>): GrantLink[] => {
    const all = [...linkSerials(serials, label), ...(local.mirrorLinks.get(id) || [])];
    return all.filter((g, i) => all.findIndex((x) => serialOf(x.grant_number) === serialOf(g.grant_number)) === i);
  };
  const speciesFromGrants = (grants: GrantLink[]) =>
    speciesRow(grants.flatMap((g) => local.speciesBySerial.get(serialOf(g.grant_number) || "") || []));
  // Last resort when EMBER records no species and no award ties the dataset to a BBQS grant: its
  // contributors who are on a BBQS grant roster ("Suthana, Nanthia" -> R61MH135106). Used only when
  // every such grant that records a species records the same one, so a multi-lab dataset
  // (e.g. Days of our Mice, 15 labs) is never labeled from one lab's project.
  const speciesFromPeople = (contributors: OpenRecord["contributors"]) => {
    const grantNumbers = uniq(contributors.flatMap((c) => {
      const [last, rest = ""] = c.name.split(",").map((x) => x.trim());
      const first = nameTokens(rest)[0], lastT = nameTokens(last);
      if (!first || !lastT.length) return [];
      return local.people.filter((p) => p.tokens.has(first) && lastT.every((t) => p.tokens.has(t))).flatMap((p) => p.grants);
    }));
    const found = uniq(grantNumbers.map((g) => speciesRow(local.speciesBySerial.get(serialOf(g) || "") || [])).filter((x): x is string => !!x));
    return found.length === 1 ? found[0] : null;
  };

  const items: Item[] = [];
  for (const [id, rec] of Object.entries(records)) {
    if (rec.access !== "open" || local.hidden.has(id)) continue;
    const serials = rec.awards.map((a) => a.nih_serial).filter((s): s is string => !!s);
    const label = Object.fromEntries(rec.awards.filter((a) => a.nih_serial).map((a) => [a.nih_serial as string, a.nih_project || a.number]));
    const grants = grantsFor(id, serials, label);
    const recorded = speciesRow(rec.species);
    const fallback = recorded ? null : speciesFromGrants(grants);
    const fromPeople = recorded || fallback ? null : speciesFromPeople(rec.contributors);
    const species = recorded ?? fallback ?? fromPeople ?? NOT_RECORDED;
    const mods = modsOf(rec);
    const present = [rec.species.length, rec.approaches.length, rec.measurement_techniques.length, rec.variables_measured.length,
      rec.subjects, rec.sessions, rec.awards.length, rec.data_standards.length, mods.length,
      rec.contributors.some((c) => c.roles.includes("dcite:ContactPerson"))];
    items.push({
      id, name: rec.name || `EMBER ${id}`,
      contact: (rec.contributors.find((c) => c.roles.includes("dcite:ContactPerson")) ?? rec.contributors[0])?.name ?? null,
      files: rec.files, bytes: rec.bytes, n: rec.subjects, sessions: rec.sessions, spp: rec.sessions_per_subject,
      perSubject: rec.subjects ? rec.bytes / rec.subjects : null,
      species, speciesFromGrant: !!fallback, speciesFromPeople: !!fromPeople, human: species === "Human",
      mods, types: uniq([...rec.nwb_modalities.map((m) => `NWB ${m}`), ...rec.bids_datatypes.map((b) => `BIDS ${b}`)]),
      techniques: rec.measurement_techniques.map(techniqueLabel), standards: rec.data_standards.map(standardLabel),
      variables: rec.variables_measured, formats: rec.encoding_formats || {},
      stage: rec.latest_published_version ? "Published" : rec.status === "Valid" || rec.status === "Published" ? "Curated" : "Uncurated",
      status: rec.status, published: rec.latest_published_version,
      awards: uniq(rec.awards.map((a) => a.nih_project || a.number).filter(Boolean)),
      meta: Math.round((present.filter(Boolean).length / present.length) * 100),
      modified: rec.modified || null, grants, ash: rec.ash || [], issues: rec.issues || [],
    });
  }
  // Embargoed: grant through ASH's registry (project -> grant), the open counterpart's awards, or our links.
  const embargoed: Embargoed[] = [];
  for (const [id, rec] of Object.entries(records)) {
    if (rec.access !== "embargoed" || local.hidden.has(id)) continue;
    const serials: string[] = [];
    for (const a of rec.ash || []) {
      const g = sum.ashGrants?.[a.project] ?? sum.ashGrants?.[a.project.split("/")[0]];
      if (g) serials.push(serialOf(g) || "");
      const cp = a.counterpart ? records[a.counterpart] : undefined;
      if (cp?.access === "open") serials.push(...cp.awards.map((x) => x.nih_serial).filter((s): s is string => !!s));
    }
    const grants = grantsFor(id, serials.filter(Boolean));
    const registrySpecies = speciesRow((rec.ash || []).map((a) => sum.ashSpecies?.[a.project] ?? sum.ashSpecies?.[a.project.split("/")[0]] ?? "").filter(Boolean));
    const declared = uniq(grants.flatMap((g) => local.modsBySerial.get(serialOf(g.grant_number) || "") || []));
    embargoed.push({ id, species: registrySpecies ?? speciesFromGrants(grants) ?? NOT_RECORDED, grants, ash: rec.ash || [], issues: rec.issues || [],
      mods: declaredMods(declared), declared });
  }
  return { items, embargoed };
}

function useEmberData() {
  return useQuery({
    queryKey: ["ember-dashboard-cache"],
    staleTime: 10 * 60_000,
    queryFn: async () => {
      const r = await fetch(DATA_URL, { cache: "no-cache" });
      if (!r.ok) throw new Error(r.status === 404 ? "The EMBER summary has not been built for this site yet (data/ember-summaries.json is missing)." : `data/ember-summaries.json: ${r.status}`);
      const sum: Summaries = await r.json();
      if (sum.error) throw new Error(`The EMBER summary could not be read from the cache at its last build: ${sum.error}`);
      const local = await fetchLocal().catch(noLocal);
      // The build reads production EMBER directly while the cache is still on the sandbox (stopgap).
      const stopgap = sum.source !== emberConfig.cache.jsonl;
      return { ...build(sum, local), builtAt: new Date(sum.builtAt), instance: sum.instance, format: sum.format, stopgap };
    },
  });
}

// ---------- filters ----------
type FacetKey = "species" | "mod" | "stage" | "linked";
const FACETS: { key: FacetKey; title: string; opts: { v: string; l: string }[]; get: (d: Item) => string[] }[] = [
  { key: "species", title: "Species", opts: [...SPECIES, NOT_RECORDED].map((s) => ({ v: s, l: s })), get: (d) => [d.species] },
  { key: "mod", title: "Data type", opts: [...BASE_MODS, OTHER_MOD].map((m) => ({ v: m.k, l: m.label })), get: (d) => d.mods },
  { key: "stage", title: "Pipeline stage", opts: STAGES.map((s) => ({ v: s, l: s })), get: (d) => [d.stage] },
  { key: "linked", title: "BBQS project", opts: [{ v: "yes", l: "Linked to a project" }, { v: "no", l: "Not linked" }], get: (d) => [d.grants.length ? "yes" : "no"] },
];
type Sel = Record<FacetKey, Set<string>>;
const emptySel = (): Sel => ({ species: new Set(), mod: new Set(), stage: new Set(), linked: new Set() });
// The mock's log slider: 0..100 -> 0 or 1..~400.
const sliderVal = (v: number) => (v ? Math.round(Math.pow(10, (v / 100) * 2.6)) : 0);

export default function EmberDashboard() {
  const { data, isLoading, error } = useEmberData();
  const [view, setView] = useState<"overview" | "datasets">(() => (location.hash === "#datasets" ? "datasets" : "overview"));
  const [sel, setSel] = useState<Sel>(emptySel);
  const [q, setQ] = useState("");
  const [minN, setMinN] = useState(0);
  const [multi, setMulti] = useState(false);
  const [sort, setSort] = useState<SortKey>("bytes");
  const [railOpen, setRailOpen] = useState(false);
  const all = useMemo(() => data?.items ?? [], [data]);

  const matches = (d: Item, skip?: FacetKey) => {
    for (const f of FACETS) {
      if (f.key === skip || sel[f.key].size === 0) continue;
      if (!f.get(d).some((v) => sel[f.key].has(v))) return false;
    }
    if (minN && (d.n ?? 0) < minN) return false;
    if (multi && d.mods.length < 2) return false;
    if (q) {
      const hay = `${d.name} ${d.id} ${d.contact || ""} ${d.species} ${d.awards.join(" ")} ${d.grants.map((g) => g.grant_number).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  };
  const list = all.filter((d) => matches(d));
  // Embargoed records carry only species (through a grant) and grant links, so only those filters apply.
  const embargoed = (data?.embargoed ?? []).filter((e) =>
    (!sel.species.size || sel.species.has(e.species)) && (!sel.linked.size || sel.linked.has(e.grants.length ? "yes" : "no"))
    && (!sel.mod.size || e.mods.some((m) => sel.mod.has(m))));
  const nActive = FACETS.reduce((n, f) => n + sel[f.key].size, 0) + (q ? 1 : 0) + (minN ? 1 : 0) + (multi ? 1 : 0);

  const show = (v: "overview" | "datasets") => {
    setView(v);
    try { history.replaceState(null, "", `#${v}`); } catch { /* sandboxed */ }
  };
  const toggle = (key: FacetKey, v: string) => setSel((s) => {
    const next = { ...s, [key]: new Set(s[key]) };
    if (next[key].has(v)) next[key].delete(v); else next[key].add(v);
    return next;
  });
  const reset = () => { setSel(emptySel()); setQ(""); setMinN(0); setMulti(false); };
  const showCell = (species: string, mod: string) => {
    const s = emptySel();
    s.species.add(species); s.mod.add(mod);
    setSel(s); show("datasets"); window.scrollTo(0, 0);
  };

  return (
    <div className="ember-dash">
      <PageMeta title="EMBER Dashboard" description="What the BBQS consortium has deposited in the EMBER archive: data types, species, subjects, sessions, storage and standardization progress." />
      <header className="topbar">
        <div className="topbar-in">
          <div className="brand"><h1>EMBER Dashboard</h1><span>Brain Behavior Quantification and Synchronization</span></div>
          <span className="live" title={`ember-cache/dashboard-summaries, ${data?.format ?? ""}`}>
            {INSTANCE === "sandbox" ? "SANDBOX · TEST DATA" : "EMBER"}{data ? ` · updated ${data.builtAt.toLocaleDateString("en-US", { month: "short", day: "numeric" })}` : ""}
          </span>
          <div className="tabs" role="tablist" aria-label="Views">
            <button className="tab" role="tab" aria-selected={view === "overview"} onClick={() => show("overview")}>Overview</button>
            <button className="tab" role="tab" aria-selected={view === "datasets"} onClick={() => show("datasets")}>Datasets</button>
          </div>
        </div>
      </header>

      <div className="shell">
        <button className="rail-toggle" aria-expanded={railOpen} onClick={() => setRailOpen((o) => !o)}>
          Filters <span className="num">{nActive ? `(${nActive})` : ""}</span>
        </button>
        <aside className={`rail${railOpen ? " open" : ""}`} aria-label="Filters">
          <div className="rail-head"><h2>Filters</h2><button className="link" onClick={reset}>Reset all</button></div>
          <input className="search" type="search" placeholder="Search title, contact, ID or grant" aria-label="Search datasets"
            value={q} onChange={(e) => setQ(e.target.value.trim().toLowerCase())} />
          {FACETS.map((f) => {
            const base = all.filter((d) => matches(d, f.key));
            return (
              <div className="facet" role="group" aria-label={f.title} key={f.key}>
                <h3>{f.title}</h3>
                {f.opts.map((o) => {
                  const c = base.filter((d) => f.get(d).includes(o.v)).length;
                  const on = sel[f.key].has(o.v);
                  if ((o.v === NOT_RECORDED || o.v === "other") && !c && !on) return null;
                  return (
                    <label key={o.v} className={`opt${c === 0 && !on ? " zero" : ""}`}>
                      <input type="checkbox" checked={on} onChange={() => toggle(f.key, o.v)} />
                      <span>{o.l}</span><span className="cnt num">{c}</span>
                    </label>
                  );
                })}
              </div>
            );
          })}
          <div className="range">
            <label htmlFor="ember-minN"><span>Participants or animals</span><span className="num">{minN ? `≥ ${minN}` : "any"}</span></label>
            <input id="ember-minN" type="range" min={0} max={100} step={1} defaultValue={0} key={minN ? "set" : "reset"}
              onChange={(e) => setMinN(sliderVal(+e.target.value))} />
          </div>
          <label className="opt" style={{ gridTemplateColumns: "18px 1fr" }}>
            <input type="checkbox" checked={multi} onChange={(e) => setMulti(e.target.checked)} /><span>Synchronized multimodal only</span>
          </label>
        </aside>

        <main>
          {error ? (
            <div className="err" role="alert">{(error as Error).message}</div>
          ) : isLoading || !data ? (
            <section className="view" aria-busy="true">
              <div className="skel" style={{ height: 70 }} /><div className="skel" style={{ height: 90 }} /><div className="skel" style={{ height: 420 }} />
            </section>
          ) : view === "overview" ? (
            <Overview list={list} embargoed={embargoed} total={all.length} filtered={nActive > 0} onCell={showCell} stopgap={data.stopgap} />
          ) : (
            <Datasets list={list} embargoedCount={embargoed.length} sort={sort} setSort={setSort} sel={sel} toggle={toggle}
              chips={{ q, minN, multi }} clear={{ q: () => setQ(""), minN: () => setMinN(0), multi: () => setMulti(false) }} />
          )}
        </main>
      </div>
    </div>
  );
}

// ---------- overview ----------
/** One ASH project's progress, once: its incoming and standardized records both carry it. */
function ashProjects(ash: Ash[]) {
  const by = new Map<string, Ash>();
  for (const a of ash) if (!by.has(a.project)) by.set(a.project, a);
  return [...by.values()];
}

function Overview({ list, embargoed, total, filtered, onCell, stopgap }: { list: Item[]; embargoed: Embargoed[]; total: number; filtered: boolean; onCell: (s: string, m: string) => void; stopgap: boolean }) {
  const bytes = list.reduce((s, d) => s + d.bytes, 0);
  const humans = list.filter((d) => d.human).reduce((s, d) => s + (d.n || 0), 0);
  const humanEmb = embargoed.filter((e) => e.species === "Human").length;
  const animals = list.filter((d) => !d.human && d.species !== NOT_RECORDED).reduce((s, d) => s + (d.n || 0), 0);
  const sessions = list.reduce((s, d) => s + (d.sessions || 0), 0);
  const nsp = new Set([...list.map((d) => d.species), ...embargoed.map((e) => e.species)].filter((s) => s !== NOT_RECORDED)).size;


  return (
    <section className="view">
      <div className="lede">
        <h2>{list.length || embargoed.length
          ? `${short(bytes)} open${embargoed.length ? ` plus ${plural(embargoed.length, "embargoed dataset")}` : ""}, across ${nsp} species`
          : "No datasets match these filters"}</h2>
        <p>
          {filtered
            ? `Showing the filtered selection of ${list.length} of ${total} open datasets. Clear filters to see everything in EMBER.`
            : "A daily snapshot of what the consortium has deposited in EMBER: which data types, from which species, open and under embargo."}
        </p>
      </div>
      <div className="stats">
        <div className="stat"><b>{short(bytes)}</b><span>stored</span></div>
        <div className="stat"><b>{fmt(humans)}</b><span>human participant{humans === 1 ? "" : "s"}{humanEmb ? ` · ${plural(humanEmb, "human dataset")} embargoed` : ""}</span></div>
        <div className="stat"><b>{fmt(animals)}</b><span>animal subjects</span></div>
        <div className="stat"><b>{fmt(sessions)}</b><span>sessions</span></div>
        <div className="stat"><b>{nsp}</b><span>species</span></div>
        <div className="stat"><b>{list.length}</b><span>open datasets{embargoed.length ? ` · ${embargoed.length} embargoed` : ""}</span></div>
      </div>

      <HeatMap list={list} embargoed={embargoed} onCell={onCell} />

      <p className="foot">
        {stopgap
          ? "Open datasets are read from production EMBER's public listing at each daily build, and embargoed ones from ASH's public project registry (counts only), until the EMBER cache (ember-cache/dashboard-summaries) switches from its sandbox to production. "
          : `From ember-cache/dashboard-summaries, which reads ${INSTANCE === "sandbox" ? "the EMBER sandbox (test data)" : "EMBER"} daily and publishes only what an anonymous reader can see. `}
        Species come from EMBER's metadata, or, where it records none, from the study species of the linked BBQS project, or of its contributors' BBQS projects when they all agree (marked * on a dataset).
        Human counts are participants; all other species are counted as animals.
      </p>
    </section>
  );
}

// ---------- species x data type ----------
type Cell = { bytes: number; open: Item[]; emb: Embargoed[] };

function HeatMap({ list, embargoed, onCell }: { list: Item[]; embargoed: Embargoed[]; onCell: (s: string, m: string) => void }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ key: string; left: number; top: number } | null>(null);
  const mods = list.some((d) => d.mods.includes("other")) ? [...BASE_MODS, OTHER_MOD] : [...BASE_MODS];
  const cells = new Map<string, Cell>();
  const at = (k: string) => cells.get(k) ?? (cells.set(k, { bytes: 0, open: [], emb: [] }), cells.get(k)!);
  for (const d of list) for (const m of d.mods) { const c = at(`${d.species}|${m}`); c.bytes += d.bytes; c.open.push(d); }
  for (const e of embargoed) for (const m of e.mods) at(`${e.species}|${m}`).emb.push(e);
  const max = Math.max(1, ...[...cells.values()].map((c) => c.bytes));
  const hasNR = list.some((d) => d.species === NOT_RECORDED) || embargoed.some((e) => e.species === NOT_RECORDED);
  const rows: string[] = [...SPECIES, ...(hasNR ? [NOT_RECORDED] : [])];
  const embNoType = embargoed.filter((e) => !e.mods.length);

  const showTip = (key: string, el: HTMLElement) => {
    const wr = wrap.current?.getBoundingClientRect(), er = el.getBoundingClientRect();
    if (!wr) return;
    let left = er.left - wr.left;
    if (left + 300 > wr.width) left = Math.max(0, er.right - wr.left - 300);
    setTip({ key, left, top: er.bottom - wr.top + 6 });
  };
  const tipCell = tip ? cells.get(tip.key) : undefined;
  const [tipSp, tipMod] = tip ? tip.key.split("|") : ["", ""];

  return (
    <div className="panel">
      <h3>What data, from which species</h3>
      <p className="sub">
        Open data stored by species and data type, from each dataset's NWB modalities, BIDS datatypes and audio or video files.
        Embargoed datasets are marked in a second color and placed by the data types their BBQS project reports, since EMBER does not share their contents yet.
        Hover or focus a cell for its datasets; select it to list the open ones.
      </p>
      <div className="hm-outer" ref={wrap} onMouseLeave={() => setTip(null)}>
      <div className="hm-wrap">
        <div className="hm" style={{ gridTemplateColumns: `minmax(150px, 190px) repeat(${mods.length}, minmax(76px, 1fr))` }}>
          <div />
          {mods.map((m) => <div className="colh" key={m.k}>{m.label}</div>)}
          {rows.map((sp) => {
            const rs = list.filter((d) => d.species === sp), es = embargoed.filter((e) => e.species === sp);
            const n = rs.reduce((s, d) => s + (d.n || 0), 0), b = rs.reduce((s, d) => s + d.bytes, 0);
            const who = sp === "Human" ? (n === 1 ? "person" : "people") : sp === NOT_RECORDED ? "subjects" : "animals";
            const openLine = !rs.length ? "" : n ? `${fmt(n)} ${who} · ${short(b / n)} each` : `${plural(rs.length, "dataset")} · ${short(b)}`;
            return (
              <Fragment key={sp}>
                <div className="rowh">
                  <b>{sp}</b>
                  <span className="num">{openLine || (es.length ? "" : "no data")}</span>
                  {es.length > 0 && <span className="num emb-text">{plural(es.length, "embargoed dataset")}</span>}
                </div>
                {mods.map((m) => {
                  const key = `${sp}|${m.k}`, c = cells.get(key);
                  if (!c) return <button key={m.k} className="cell empty" disabled aria-label={`${sp}, ${m.label}: no data`}>·</button>;
                  const lvl = c.bytes ? Math.min(4, Math.max(1, Math.ceil(Math.sqrt(c.bytes / max) * 4))) : 0;
                  const label = [c.open.length ? `${formatBytes(c.bytes)} open in ${plural(c.open.length, "dataset")}` : "",
                    c.emb.length ? plural(c.emb.length, "embargoed dataset") : ""].filter(Boolean).join(", ");
                  return (
                    <button key={m.k} className={`cell ${lvl ? `l${lvl}` : "emb-only"}${c.emb.length && lvl ? " has-emb" : ""}`}
                      aria-label={`${sp}, ${m.label}: ${label}.${c.open.length ? " Show datasets" : ""}`}
                      onClick={() => c.open.length && onCell(sp, m.k)}
                      onMouseEnter={(e) => showTip(key, e.currentTarget)} onFocus={(e) => showTip(key, e.currentTarget)} onBlur={() => setTip(null)}>
                      {lvl ? short(c.bytes) : ""}
                      {c.emb.length > 0 && <span className="emb-badge">{c.emb.length} embargoed</span>}
                    </button>
                  );
                })}
              </Fragment>
            );
          })}
        </div>
      </div>
        {tip && tipCell && (
          <div className="tip hm-tip" style={{ left: tip.left, top: tip.top }} role="tooltip">
            <b>{tipSp} · {MODL[tipMod as ModKey]}</b>
            {tipCell.open.length > 0 && <div className="tip-h">Open · {short(tipCell.bytes)}</div>}
            {[...tipCell.open].sort((a, b) => b.bytes - a.bytes).slice(0, 3).map((d) => (
              <div key={d.id} className="tip-row">
                <span>{d.name}</span>
                <span className="num">DANDI:{d.id} · {short(d.bytes)}{d.n ? ` · ${fmt(d.n)} ${d.human ? (d.n === 1 ? "person" : "people") : (d.n === 1 ? "subject" : "subjects")}` : ""}{d.sessions ? ` · ${plural(d.sessions, "session")}` : ""}</span>
              </div>
            ))}
            {tipCell.open.length > 3 && <div className="tip-row">and {tipCell.open.length - 3} more (select the cell to list them)</div>}
            {tipCell.emb.length > 0 && <div className="tip-h emb-h">Embargoed · contents not shared yet</div>}
            {groupEmbargoed(tipCell.emb).map((g) => (
              <div key={g.key} className="tip-row">
                <span>{g.grants || g.project}{g.project && g.grants ? ` · ASH ${g.project}` : ""}</span>
                <span className="num">{g.ids.map((id) => `DANDI:${id}`).join(", ")}</span>
                {g.declared.length > 0 && <span>Project reports: {g.declared.join(", ")}</span>}
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="legend">
        <span>Less data</span>{[1, 2, 3, 4].map((i) => <i key={i} style={{ background: `var(--h${i})` }} />)}<span>More data</span>
        <i className="emb-swatch" aria-hidden="true" /><span>Embargoed</span>
      </div>
      {embNoType.length > 0 && (
        <p className="sub" style={{ marginTop: 0 }}>
          {plural(embNoType.length, "embargoed dataset")} not on the grid: {groupEmbargoed(embNoType).map((g) => g.grants || g.project).join(", ")} reports no data types yet.
        </p>
      )}
    </div>
  );
}

function groupEmbargoed(es: Embargoed[]) {
  const by = new Map<string, { key: string; grants: string; project: string; ids: string[]; declared: string[] }>();
  for (const e of es) {
    const grants = e.grants.map((g) => g.grant_number).join(", "), project = uniq(e.ash.map((a) => a.project)).join(", ");
    const key = grants || project || e.id;
    const g = by.get(key) ?? { key, grants, project, ids: [], declared: e.declared };
    g.ids.push(e.id);
    by.set(key, g);
  }
  return [...by.values()];
}

// ---------- datasets ----------
type SortKey = "bytes" | "n" | "sessions" | "meta" | "new";
function Datasets({ list, embargoedCount, sort, setSort, sel, toggle, chips, clear }: {
  list: Item[]; embargoedCount: number; sort: SortKey; setSort: (s: SortKey) => void; sel: Sel; toggle: (k: FacetKey, v: string) => void;
  chips: { q: string; minN: number; multi: boolean }; clear: Record<"q" | "minN" | "multi", () => void>;
}) {
  const key: Record<SortKey, (d: Item) => number | string> = {
    bytes: (d) => d.bytes, n: (d) => d.n || 0, sessions: (d) => d.sessions || 0, meta: (d) => d.meta, new: (d) => d.modified || "",
  };
  const sorted = [...list].sort((a, b) => { const x = key[sort](a), y = key[sort](b); return x < y ? 1 : x > y ? -1 : 0; });
  const bytes = list.reduce((s, d) => s + d.bytes, 0), people = list.reduce((s, d) => s + (d.n || 0), 0);
  return (
    <section className="view">
      <div className="toolbar">
        <p className="sum">
          <b>{list.length}</b> open datasets · <b className="num">{short(bytes)}</b> stored · <b className="num">{fmt(people)}</b> individuals
          {embargoedCount ? <> · <b className="num">{embargoedCount}</b> embargoed (counted on the overview)</> : null}
        </p>
        <label className="sort">Sort by
          <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            <option value="bytes">Total storage</option>
            <option value="n">Participants or animals</option>
            <option value="sessions">Sessions</option>
            <option value="meta">Metadata completeness</option>
            <option value="new">Recently updated</option>
          </select>
        </label>
      </div>
      <div className="chips">
        {FACETS.flatMap((f) => f.opts.filter((o) => sel[f.key].has(o.v)).map((o) => (
          <button className="chip" key={f.key + o.v} onClick={() => toggle(f.key, o.v)}>{f.title}: {o.l} ×</button>
        )))}
        {chips.minN > 0 && <button className="chip" onClick={clear.minN}>At least {chips.minN} individuals ×</button>}
        {chips.multi && <button className="chip" onClick={clear.multi}>Synchronized only ×</button>}
        {chips.q && <button className="chip" onClick={clear.q}>Search: {chips.q} ×</button>}
      </div>
      <div className="cards">
        {sorted.length ? sorted.map((d) => <Card key={d.id} d={d} />)
          : <div className="none" style={{ gridColumn: "1/-1" }}>No datasets match. Remove a filter to widen the results.</div>}
      </div>
    </section>
  );
}

function Card({ d }: { d: Item }) {
  const url = archiveUrl(d.id);
  const unit = d.human ? "participants" : d.species === NOT_RECORDED ? "subjects" : "animals";
  const ash = ashProjects(d.ash);
  return (
    <article className="card">
      <div className="card-top">
        <span className="sp" title={d.speciesFromGrant ? "EMBER records no species; this is the linked BBQS project's study species" : d.speciesFromPeople ? "EMBER records no species; this is the study species of its contributors' BBQS projects" : undefined}>{d.species}{d.speciesFromGrant || d.speciesFromPeople ? " *" : ""}</span>
        <span className="pill"><span className="dot" style={{ background: `var(--s${STAGES.indexOf(d.stage)})` }} />{d.stage}</span>
      </div>
      <h3><a href={url} target="_blank" rel="noreferrer">{d.name}</a></h3>
      {(d.mods.length > 0 || d.standards.length > 0) && (
        <div className="mods">
          {d.mods.map((m) => <span className="mod" key={m}>{MODL[m]}</span>)}
          {d.mods.length > 1 && <span className="mod sync">Synchronized</span>}
          {d.standards.map((s) => <span className="mod" key={s}>{s}</span>)}
        </div>
      )}
      {d.techniques.length > 0 && <p className="ctx">{d.techniques.slice(0, 3).join(" · ")}</p>}
      <div className="trio">
        <div><b>{d.n != null ? fmt(d.n) : "—"}</b><span>{unit}</span></div>
        <div><b>{d.sessions != null ? fmt(d.sessions) : "—"}</b><span>sessions</span></div>
        <div><b>{short(d.bytes)}</b><span>stored</span></div>
      </div>
      <div className="meter">
        <div className="meter-row"><span>Metadata completeness</span><span className="num">{d.meta}%</span></div>
        <div className="meter-track"><div className="meter-fill" style={{ width: `${d.meta}%` }} /></div>
      </div>
      {ash.map((a) => (
        <p className="ctx" key={a.project}>
          ASH {a.project} ({a.role}): {fmt(a.sessions_converted ?? 0)} converted · {fmt(a.sessions_pending ?? 0)} waiting · {fmt(a.sessions_failed ?? 0)} failed
        </p>
      ))}
      <div className="card-foot">
        <span className="num">DANDI:{d.id}{d.contact ? ` · ${d.contact}` : ""}</span>
        <span className="pill">{d.grants.length ? d.grants.map((g) => g.grant_number).join(", ") : "Open access"}</span>
      </div>
      <details className="more">
        <summary>Metadata details</summary>
        <dl>
          <dt>Files</dt><dd className="num">{fmt(d.files)}</dd>
          {Object.keys(d.formats).length > 0 && <><dt>File types</dt><dd>{Object.entries(d.formats).map(([t, n]) => `${t} (${fmt(n)})`).join(", ")}</dd></>}
          {d.types.length > 0 && <><dt>Data types</dt><dd>{d.types.join(", ")}</dd></>}
          {d.spp && <><dt>Sessions / subject</dt><dd className="num">{d.spp.min} to {d.spp.max} (median {d.spp.median})</dd></>}
          {d.variables.length > 0 && <><dt>NWB types</dt><dd>{d.variables.join(", ")}</dd></>}
          <dt>Status</dt><dd>{d.status}{d.published ? ` · published ${d.published}` : ""}</dd>
          {d.awards.length > 0 && <><dt>Awards</dt><dd className="num">{d.awards.join(", ")}</dd></>}
          {d.grants.map((g) => <Fragment key={g.grant_number}><dt>BBQS project</dt><dd><Link to={`/projects/${encodeURIComponent(g.grant_number)}/profile`}>{g.grant_number}</Link>{g.title ? ` · ${g.title}` : ""}</dd></Fragment>)}
          {d.issues.length > 0 && <><dt>ASH issues</dt><dd>{d.issues.map((i, k) => <Fragment key={i.number}>{k > 0 && ", "}<a href={i.url} target="_blank" rel="noreferrer">#{i.number}</a> ({i.state})</Fragment>)}</dd></>}
          <dt>Explore</dt>
          <dd>
            <a href={url} target="_blank" rel="noreferrer">EMBER</a>
            {PRODUCTION_IDS && <> · <a href={`https://neurosift.app/dandiset/${d.id}?dandisetVersion=${d.published ?? "draft"}&staging=ember`} target="_blank" rel="noreferrer">Neurosift</a></>}
          </dd>
          {d.modified && <><dt>Updated</dt><dd>{new Date(d.modified).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}</dd></>}
        </dl>
      </details>
    </article>
  );
}
