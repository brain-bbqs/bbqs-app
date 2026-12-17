import { Fragment, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { selectWithOptionalColumns } from "@/lib/optionalColumns";
import { formatBytes } from "@/lib/formatBytes";
import { PageMeta } from "@/components/PageMeta";
import "@/styles/ember-dashboard.css";

// EMBER dashboard: what the consortium has deposited in EMBER (dandi.emberarchive.org), read live from
// EMBER's public API in the visitor's browser (it answers CORS for any origin). No key is sent: every
// dataset shown is public, and a key would add its owner's embargoed datasets to a public page.
// From our own database come only the two things EMBER does not know: which dandisets a curator has
// hidden as test uploads (set_dandiset_hidden, #506) and which BBQS grant each is linked to.
//
// Layout and styling are the BBQS Metadata Explorer mock's (src/styles/ember-dashboard.css). EMBER's
// metadata has no recording hours, so storage takes the place of hours; it records a data type for
// few datasets, so the six data types and a missing species are inferred from the NWB types,
// techniques, keywords and name, and the page says so.

const EMBER_WEB = "https://dandi.emberarchive.org";
const EMBER_API = "https://api-dandi.emberarchive.org/api";

const SPECIES = ["Human", "Mouse", "Rat", "Gerbil", "Songbird", "Fish", "Fly", "Ferret", "Sheep", "Other model"] as const;
const NOT_RECORDED = "Not recorded";
const MODS = [
  { k: "video", label: "Video / pose" }, { k: "audio", label: "Audio / vocal" }, { k: "neural", label: "Neural recording" },
  { k: "imaging", label: "Optical imaging" }, { k: "physio", label: "Physiology" }, { k: "wearable", label: "Wearables / EMA" },
] as const;
type ModKey = (typeof MODS)[number]["k"];
const MODL = Object.fromEntries(MODS.map((m) => [m.k, m.label])) as Record<ModKey, string>;
const STAGES = ["Uncurated", "Curated", "Published"] as const;
type Stage = (typeof STAGES)[number];

// Species: EMBER's NCBI names first, then the dataset's own words when EMBER records none.
// Animals first: "participating labs" in a mouse dataset's description must not make it human.
const SPECIES_RE: [string, RegExp][] = [
  ["Mouse", /\b(mus musculus|mouse|mice|murine)\b/i],
  ["Rat", /\b(rattus|rats?)\b/i],
  ["Gerbil", /\b(meriones|gerbils?)\b/i],
  ["Songbird", /\b(taeniopygia|songbirds?|zebra finch(es)?|finch(es)?|birds?)\b/i],
  ["Fish", /\b(danio|zebrafish|fish|cichlids?)\b/i],
  ["Fly", /\b(drosophila|fruit fl(y|ies)|flies)\b/i],
  ["Ferret", /\b(mustela|ferrets?)\b/i],
  ["Sheep", /\b(ovis|sheep)\b/i],
  ["Other model", /\b(bees?|apis|octopus|marmoset|macaque|monkeys?|bats?|voles?|cuttlefish)\b/i],
  ["Human", /\b(homo sapiens|humans?|patients?|participants|people|iEEG|ECoG)\b/i],
];
const MOD_RE: Record<ModKey, RegExp> = {
  neural: /ElectricalSeries|\bLFP\b|\bUnits\b|SpikeEventSeries|electrophysiolog|\biEEG\b|\bEEG\b|\bMEG\b|neuropixel|spik(e|ing)|single.unit/i,
  imaging: /ImagingPlane|PlaneSegmentation|TwoPhotonSeries|OnePhotonSeries|Fluorescence|calcium|imaging|miniscope|photometry/i,
  video: /ImageSeries|PoseEstimation|video|\bpose\b|DeepLabCut|SLEAP|tracking|open.field|camera|behavio(u)?r/i,
  audio: /Acoustic|audio|vocali[sz]ation|vocal|ultrasonic|microphone|birdsong/i,
  physio: /\bEMG\b|\bECG\b|\bEKG\b|heart|respirat|breath|sniff|physiolog|body temperature/i,
  wearable: /wearable|\boura\b|apple watch|smartwatch|accelerometer|actigraph|\bEMA\b/i,
};

type Named = Array<{ name?: string }> | undefined;
type ApiVersionRef = { version: string; name: string; asset_count: number; size: number; status: string } | null;
type ApiDandiset = {
  identifier: string; created: string; modified: string; contact_person: string; embargo_status: string;
  draft_version: ApiVersionRef; most_recent_published_version: ApiVersionRef;
};
type ApiVersion = {
  name?: string; description?: string; license?: string[]; keywords?: string[];
  contributor?: Array<{ awardNumber?: string }>;
  assetsSummary?: {
    numberOfFiles?: number; numberOfBytes?: number; numberOfSubjects?: number;
    species?: Named; approach?: Named; measurementTechnique?: Named; dataStandard?: Named;
    variableMeasured?: Array<string | { value?: string }>;
  };
};
type GrantLink = { grant_number: string; title: string | null };
type Item = {
  id: string; name: string; description: string; contact: string | null;
  files: number; bytes: number; n: number | null; perSubject: number | null;
  species: string; speciesInferred: boolean; human: boolean;
  mods: ModKey[]; techniques: string[]; standards: string[]; variables: string[]; keywords: string[];
  stage: Stage; version: string; license: string | null; awards: string[]; meta: number;
  modified: string | null; grants: GrantLink[];
};

const uniq = <T,>(xs: T[]) => Array.from(new Set(xs));
const names = (xs: Named) => uniq((xs || []).map((x) => (x?.name || "").trim()).filter(Boolean));
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const techniqueLabel = (s: string) => cap(s.replace(/\s+technique$/i, "").trim());
const standardLabel = (s: string) => s.replace(/^Neurodata Without Borders \(NWB\)$/i, "NWB").replace(/^Brain Imaging Data Structure \(BIDS\)$/i, "BIDS");
const CORE_AWARD = /\d?([A-Z]\d{2}[A-Z]{2}\d{6})/;   // R34DA059723, as ember-dandiset-sync matches grants
const fmt = (n: number) => Math.round(n).toLocaleString("en-US");
const short = (b: number) => formatBytes(b).replace(".0 ", " ");

async function getJson<T>(url: string): Promise<T> {
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`EMBER API ${r.status} for ${url.replace(EMBER_API, "")}`);
  return r.json();
}

function toItem(d: ApiDandiset, v: ApiVersion, tag: string): Item {
  const a = v.assetsSummary || {};
  const ref = d.most_recent_published_version || d.draft_version;
  const emberSpecies = names(a.species).filter((s) => !/unidentified/i.test(s));
  const variables = uniq((a.variableMeasured || []).map((x) => (typeof x === "string" ? x : x?.value || "")).filter(Boolean));
  const techniques = names(a.measurementTechnique);
  const keywords = (v.keywords || []).map((k) => k.trim()).filter(Boolean);
  const words = [v.name || ref?.name || "", keywords.join(" "), (v.description || "").slice(0, 600)].join(" ");
  const pick = (text: string) => SPECIES_RE.find(([, re]) => re.test(text))?.[0];
  const recorded = emberSpecies.length ? pick(emberSpecies.join(" ")) ?? "Other model" : undefined;
  const species = recorded ?? pick(words) ?? NOT_RECORDED;
  const evidence = [variables.join(" "), techniques.join(" "), names(a.approach).join(" "), words].join(" ");
  const mods = MODS.map((m) => m.k).filter((k) => MOD_RE[k].test(evidence));
  const awards = uniq((v.contributor || []).flatMap((c) => String(c.awardNumber || "").split(/[;,]+/))
    .map((x) => CORE_AWARD.exec(x.toUpperCase().replace(/\s+/g, ""))?.[1]).filter((x): x is string => !!x));
  const bytes = a.numberOfBytes ?? ref?.size ?? 0;
  const n = a.numberOfSubjects ?? null;
  const stage: Stage = d.most_recent_published_version ? "Published" : d.draft_version?.status === "Valid" ? "Curated" : "Uncurated";
  // Metadata completeness: the share of the fields a reuser looks for that EMBER actually has.
  const present = [emberSpecies.length, names(a.approach).length, techniques.length, variables.length, n, keywords.length,
    (v.description || "").length >= 100, v.license?.length, awards.length, names(a.dataStandard).length];
  return {
    id: d.identifier, name: v.name || ref?.name || `EMBER ${d.identifier}`, description: v.description || "",
    contact: d.contact_person || null, files: a.numberOfFiles ?? ref?.asset_count ?? 0, bytes, n,
    perSubject: n ? bytes / n : null, species, speciesInferred: !recorded && species !== NOT_RECORDED,
    human: species === "Human", mods, techniques: techniques.map(techniqueLabel),
    standards: names(a.dataStandard).map(standardLabel), variables, keywords, stage, version: tag,
    license: v.license?.[0]?.replace(/^spdx:/, "") || null, awards,
    meta: Math.round((present.filter(Boolean).length / present.length) * 100),
    modified: d.modified || null, grants: [],
  };
}

/** Every public EMBER dandiset, with its latest version's metadata (published, else the draft). */
async function fetchEmber(): Promise<Item[]> {
  const list: ApiDandiset[] = [];
  let url: string | null = `${EMBER_API}/dandisets/?page_size=100&draft=true&empty=false&embargoed=false`;
  while (url) {
    const page: { results: ApiDandiset[]; next: string | null } = await getJson(url);
    list.push(...page.results);
    url = page.next;
  }
  const open = list.filter((d) => d.embargo_status === "OPEN");
  const out: Item[] = new Array(open.length);
  let next = 0;
  const worker = async () => {
    while (next < open.length) {
      const i = next++;
      const d = open[i];
      const tag = (d.most_recent_published_version || d.draft_version)?.version || "draft";
      const v = await getJson<ApiVersion>(`${EMBER_API}/dandisets/${d.identifier}/versions/${tag}/`).catch(() => ({} as ApiVersion));
      out[i] = toItem(d, v, tag);
    }
  };
  await Promise.all(Array.from({ length: Math.min(6, open.length) }, worker));
  return out;
}

/** From our database: hidden test uploads and grant links, keyed by dandiset id. */
async function fetchLocal() {
  const [mirror, links] = await Promise.all([
    selectWithOptionalColumns<{ id: string; dandiset_id: string; hidden?: boolean }[]>(
      "dandisets", "id, dandiset_id", ["hidden"], (q) => q.eq("instance", "ember")),
    supabase.from("grant_dandisets").select("dandiset_id, grant:grants(grant_number, title)"),
  ]);
  const idToDandiset = new Map((mirror.data || []).map((m) => [m.id, m.dandiset_id]));
  const hidden = new Set((mirror.data || []).filter((m) => m.hidden === true).map((m) => m.dandiset_id));
  const grants = new Map<string, GrantLink[]>();
  type LinkRow = { dandiset_id: string; grant: GrantLink | null };
  for (const l of (links.data as unknown as LinkRow[]) || []) {
    const ds = idToDandiset.get(l.dandiset_id);
    if (!ds || !l.grant?.grant_number) continue;
    grants.set(ds, [...(grants.get(ds) || []), { grant_number: l.grant.grant_number, title: l.grant.title }]);
  }
  return { hidden, grants };
}

function useEmberData() {
  return useQuery({
    queryKey: ["ember-dashboard-live"],
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const [rows, local] = await Promise.all([
        fetchEmber(),
        fetchLocal().catch(() => ({ hidden: new Set<string>(), grants: new Map<string, GrantLink[]>() })),
      ]);
      const items = rows.filter((r) => !local.hidden.has(r.id)).map((r) => ({ ...r, grants: local.grants.get(r.id) || [] }));
      return { items, hiddenCount: rows.length - items.length, fetchedAt: new Date() };
    },
  });
}

// ---------- filters ----------
type FacetKey = "species" | "mod" | "stage" | "linked";
const FACETS: { key: FacetKey; title: string; opts: { v: string; l: string }[]; get: (d: Item) => string[] }[] = [
  { key: "species", title: "Species", opts: [...SPECIES, NOT_RECORDED].map((s) => ({ v: s, l: s })), get: (d) => [d.species] },
  { key: "mod", title: "Data type", opts: MODS.map((m) => ({ v: m.k, l: m.label })), get: (d) => d.mods },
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
      const hay = `${d.name} ${d.id} ${d.contact || ""} ${d.species} ${d.keywords.join(" ")} ${d.grants.map((g) => g.grant_number).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  };
  const list = all.filter((d) => matches(d));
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
      <PageMeta title="EMBER Dashboard" description="What the BBQS consortium has deposited in the EMBER archive: data types, species, storage and linked projects, live from EMBER's API." />
      <header className="topbar">
        <div className="topbar-in">
          <div className="brand"><h1>EMBER Dashboard</h1><span>Brain Behavior Quantification and Synchronization</span></div>
          <span className="live">
            LIVE · EMBER API{data ? ` · ${data.fetchedAt.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}` : ""}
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
                  if (o.v === NOT_RECORDED && !c && !on) return null;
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
            <div className="err">Could not reach the EMBER API: {(error as Error).message}</div>
          ) : isLoading || !data ? (
            <section className="view" aria-busy="true">
              <div className="skel" style={{ height: 70 }} /><div className="skel" style={{ height: 90 }} /><div className="skel" style={{ height: 420 }} />
            </section>
          ) : view === "overview" ? (
            <Overview list={list} total={all.length} hidden={data.hiddenCount} filtered={nActive > 0} onCell={showCell} />
          ) : (
            <Datasets list={list} sort={sort} setSort={setSort} sel={sel} toggle={toggle}
              chips={{ q, minN, multi }} clear={{ q: () => setQ(""), minN: () => setMinN(0), multi: () => setMulti(false) }} />
          )}
        </main>
      </div>
    </div>
  );
}

// ---------- overview ----------
function Overview({ list, total, hidden, filtered, onCell }: { list: Item[]; total: number; hidden: number; filtered: boolean; onCell: (s: string, m: string) => void }) {
  const bytes = list.reduce((s, d) => s + d.bytes, 0);
  const humans = list.filter((d) => d.human).reduce((s, d) => s + (d.n || 0), 0);
  const animals = list.filter((d) => !d.human && d.species !== NOT_RECORDED).reduce((s, d) => s + (d.n || 0), 0);
  const nsp = new Set(list.map((d) => d.species).filter((s) => s !== NOT_RECORDED)).size;

  const cells = new Map<string, number>();
  let max = 0;
  for (const d of list) for (const m of d.mods) {
    const k = `${d.species}|${m}`, v = (cells.get(k) || 0) + d.bytes;
    cells.set(k, v); max = Math.max(max, v);
  }
  const rows: string[] = [...SPECIES, ...(list.some((d) => d.species === NOT_RECORDED) ? [NOT_RECORDED] : [])];

  const techBytes = new Map<string, number>();
  for (const d of list) for (const t of d.techniques) techBytes.set(t, (techBytes.get(t) || 0) + d.bytes);
  const tech = [...techBytes.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6);
  const techMax = Math.max(1, ...tech.map((t) => t[1]));

  const stageBytes = STAGES.map((s) => list.filter((d) => d.stage === s).reduce((t, d) => t + d.bytes, 0));
  const stageTot = stageBytes.reduce((a, b) => a + b, 0);

  return (
    <section className="view">
      <div className="lede">
        <h2>{list.length ? `${short(bytes)} of behavior data deposited across ${nsp} species` : "No datasets match these filters"}</h2>
        <p>
          {filtered
            ? `Showing the filtered selection of ${list.length} of ${total} datasets. Clear filters to see everything in EMBER.`
            : "A live snapshot of what the consortium has deposited in EMBER so far: which data types, from which species, and how much of each."}
        </p>
      </div>
      <div className="stats">
        <div className="stat"><b>{short(bytes)}</b><span>stored</span></div>
        <div className="stat"><b>{fmt(humans)}</b><span>human participants</span></div>
        <div className="stat"><b>{fmt(animals)}</b><span>animal subjects</span></div>
        <div className="stat"><b>{nsp}</b><span>species</span></div>
        <div className="stat"><b>{list.length}</b><span>datasets</span></div>
      </div>

      <div className="panel">
        <h3>What data, from which species</h3>
        <p className="sub">Data stored by species and data type. Select a cell to list those datasets. Synchronized datasets count in every data type they contain.</p>
        <div className="hm-wrap">
          <div className="hm">
            <div />
            {MODS.map((m) => <div className="colh" key={m.k}>{m.label}</div>)}
            {rows.map((sp) => {
              const rs = list.filter((d) => d.species === sp);
              const n = rs.reduce((s, d) => s + (d.n || 0), 0), b = rs.reduce((s, d) => s + d.bytes, 0);
              return (
                <Fragment key={sp}>
                  <div className="rowh">
                    <b>{sp}</b>
                    <span className="num">{!rs.length ? "no data" : n ? `${fmt(n)} ${sp === "Human" ? "people" : sp === NOT_RECORDED ? "subjects" : "animals"} · ${short(b / n)} each` : `${rs.length} dataset${rs.length === 1 ? "" : "s"} · ${short(b)}`}</span>
                  </div>
                  {MODS.map((m) => {
                    const v = cells.get(`${sp}|${m.k}`) || 0;
                    if (!v) return <button key={m.k} className="cell empty" disabled aria-label={`${sp}, ${m.label}: no data`}>·</button>;
                    const lvl = Math.min(4, Math.max(1, Math.ceil(Math.sqrt(v / max) * 4)));
                    return (
                      <button key={m.k} className={`cell l${lvl}`} onClick={() => onCell(sp, m.k)} aria-label={`${sp}, ${m.label}: ${formatBytes(v)}. Show datasets`}>
                        {short(v)}
                      </button>
                    );
                  })}
                </Fragment>
              );
            })}
          </div>
        </div>
        <div className="legend"><span>Less data</span>{[1, 2, 3, 4].map((i) => <i key={i} style={{ background: `var(--h${i})` }} />)}<span>More data</span></div>
      </div>

      <div className="grid2b">
        <div className="panel">
          <h3>How it was measured</h3>
          <p className="sub">Data stored by measurement technique</p>
          <div className="bars">
            {tech.length ? tech.map(([l, v]) => (
              <div className="bar-row" key={l}>
                <span title={l}>{l}</span>
                <div className="bar-track"><div className="bar-fill" style={{ width: `${(v / techMax) * 100}%` }} /></div>
                <span className="num">{short(v)}</span>
              </div>
            )) : <p className="sub" style={{ marginTop: 0 }}>No measurement techniques recorded for this selection.</p>}
          </div>
        </div>
        <div className="panel">
          <h3>How far along</h3>
          <p className="sub">Share of stored data by pipeline stage</p>
          <div className="stage-bar">
            {STAGES.map((s, i) => <div key={s} title={s} style={{ flex: stageBytes[i] || 0.001, background: `var(--s${i})` }} />)}
          </div>
          <div className="stage-key">
            {STAGES.map((s, i) => (
              <span key={s}><span className="dot" style={{ background: `var(--s${i})` }} />{s} <b className="num">{stageTot ? Math.round((stageBytes[i] / stageTot) * 100) : 0}%</b></span>
            ))}
          </div>
          <p className="sub" style={{ marginTop: 0 }}>Uncurated: draft not yet valid in EMBER. Curated: draft passes validation. Published: has a published version.</p>
        </div>
      </div>

      <Scatter list={list} />
      <p className="foot">
        Live from EMBER's API. EMBER records no recording hours, so storage stands in for them; data types, and species where EMBER records none, are
        inferred from each dataset's NWB types, measurement techniques, keywords and title. Human counts are participants; all other species are counted as animals.
        {hidden ? ` ${hidden} test upload${hidden === 1 ? "" : "s"} hidden by a curator ${hidden === 1 ? "is" : "are"} left out.` : ""}
      </p>
    </section>
  );
}

function Scatter({ list }: { list: Item[] }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ d: Item; left: number; top: number } | null>(null);
  const pts = list.filter((d) => d.n && d.perSubject);
  const W = 760, H = 360, L = 64, B = 44, Tp = 14, Rr = 16;
  const xs = pts.map((d) => d.n as number), ys = pts.map((d) => d.perSubject as number);
  const x0 = 0, x1 = Math.max(2, Math.ceil(Math.log10(Math.max(10, ...xs))));
  const y0 = Math.floor(Math.log10(Math.min(1e6, ...ys))), y1 = Math.ceil(Math.log10(Math.max(1e9, ...ys)));
  const X = (v: number) => L + ((Math.log10(v) - x0) / (x1 - x0)) * (W - L - Rr);
  const Y = (v: number) => H - B - ((Math.log10(v) - y0) / (y1 - y0)) * (H - B - Tp);
  const xt: number[] = [];
  for (let e = x0; e <= x1; e++) { xt.push(10 ** e); if (e < x1) xt.push(3 * 10 ** e); }
  const yt: number[] = [];
  for (let e = y0; e <= y1; e++) yt.push(10 ** e);
  const maxB = Math.max(1, ...pts.map((d) => d.bytes));
  const decimal = (b: number) => { const u = ["B", "KB", "MB", "GB", "TB", "PB"]; let i = 0; while (b >= 1000 && i < u.length - 1) { b /= 1000; i++; } return `${Math.round(b)} ${u[i]}`; };

  const showTip = (d: Item, el: Element) => {
    const wr = wrap.current?.getBoundingClientRect(), er = el.getBoundingClientRect();
    if (!wr) return;
    let left = er.left - wr.left + er.width / 2 + 12;
    if (left + 250 > wr.width) left = Math.max(0, er.left - wr.left - 252);
    setTip({ d, left, top: Math.max(0, er.top - wr.top - 8) });
  };

  return (
    <div className="panel">
      <h3>Breadth and depth</h3>
      <p className="sub">Each dataset by number of participants or animals and data stored per individual. Bubble area shows total storage.</p>
      <div className="scatter-wrap" ref={wrap}>
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Scatter plot of datasets by subjects and data stored per subject" onMouseLeave={() => setTip(null)}>
          {yt.map((v) => (
            <g key={`y${v}`}>
              <line x1={L} x2={W - Rr} y1={Y(v)} y2={Y(v)} stroke="var(--line)" strokeWidth={1} />
              <text x={L - 8} y={Y(v) + 4} textAnchor="end">{decimal(v)}</text>
            </g>
          ))}
          {xt.map((v) => (
            <g key={`x${v}`}>
              <line x1={X(v)} x2={X(v)} y1={Tp} y2={H - B} stroke="var(--line)" strokeWidth={1} strokeDasharray="2 4" />
              <text x={X(v)} y={H - B + 18} textAnchor="middle">{v.toLocaleString("en-US")}</text>
            </g>
          ))}
          <text x={(L + W - Rr) / 2} y={H - 6} textAnchor="middle">Participants or animals per dataset</text>
          <text transform={`translate(14 ${(H - B + Tp) / 2}) rotate(-90)`} textAnchor="middle">Data stored per individual</text>
          {[...pts].sort((a, b) => b.bytes - a.bytes).map((d) => {
            const r = 5 + Math.sqrt(d.bytes / maxB) * 15;
            return (
              <circle key={d.id} tabIndex={0} cx={X(d.n as number)} cy={Y(d.perSubject as number)} r={r.toFixed(1)}
                {...(d.human
                  ? { fill: "var(--surface)", fillOpacity: 0.15, stroke: "var(--ink)", strokeWidth: 2 }
                  : { fill: "var(--accent)", fillOpacity: 0.55, stroke: "var(--accent)", strokeWidth: 1.5 })}
                onMouseEnter={(e) => showTip(d, e.currentTarget)} onFocus={(e) => showTip(d, e.currentTarget)} onBlur={() => setTip(null)}>
                <title>{`${d.species}: ${d.name}`}</title>
              </circle>
            );
          })}
        </svg>
        {tip && (
          <div className="tip" style={{ left: tip.left, top: tip.top }}>
            <b>{tip.d.species}</b> · DANDI:{tip.d.id}<br />{tip.d.name}<br />
            <span className="num">{fmt(tip.d.n || 0)} {tip.d.human ? "participants" : "animals"} · {short(tip.d.bytes)} · {short(tip.d.perSubject || 0)} each</span>
          </div>
        )}
      </div>
      <div className="key">
        <span><svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="var(--accent)" fillOpacity="0.55" stroke="var(--accent)" strokeWidth="1.5" /></svg>Animal subjects</span>
        <span><svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="var(--ink)" strokeWidth="2" /></svg>Human participants</span>
        {list.length > pts.length && <span>{list.length - pts.length} dataset{list.length - pts.length === 1 ? "" : "s"} without a subject count not shown</span>}
      </div>
    </div>
  );
}

// ---------- datasets ----------
type SortKey = "bytes" | "n" | "per" | "meta" | "new";
function Datasets({ list, sort, setSort, sel, toggle, chips, clear }: {
  list: Item[]; sort: SortKey; setSort: (s: SortKey) => void; sel: Sel; toggle: (k: FacetKey, v: string) => void;
  chips: { q: string; minN: number; multi: boolean }; clear: Record<"q" | "minN" | "multi", () => void>;
}) {
  const key: Record<SortKey, (d: Item) => number | string> = {
    bytes: (d) => d.bytes, n: (d) => d.n || 0, per: (d) => d.perSubject || 0, meta: (d) => d.meta, new: (d) => d.modified || "",
  };
  const sorted = [...list].sort((a, b) => { const x = key[sort](a), y = key[sort](b); return x < y ? 1 : x > y ? -1 : 0; });
  const bytes = list.reduce((s, d) => s + d.bytes, 0), people = list.reduce((s, d) => s + (d.n || 0), 0);
  return (
    <section className="view">
      <div className="toolbar">
        <p className="sum"><b>{list.length}</b> datasets · <b className="num">{short(bytes)}</b> stored · <b className="num">{fmt(people)}</b> individuals</p>
        <label className="sort">Sort by
          <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            <option value="bytes">Total storage</option>
            <option value="n">Participants or animals</option>
            <option value="per">Storage per individual</option>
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
  const url = `${EMBER_WEB}/dandiset/${d.id}`;
  const neurosift = `https://neurosift.app/dandiset/${d.id}?dandisetVersion=${d.version}&staging=ember`;
  return (
    <article className="card">
      <div className="card-top">
        <span className="sp" title={d.speciesInferred ? "Inferred from the dataset's title and keywords" : undefined}>{d.species}{d.speciesInferred ? " *" : ""}</span>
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
        <div><b>{d.n != null ? fmt(d.n) : "—"}</b><span>{d.human ? "participants" : d.species === NOT_RECORDED ? "subjects" : "animals"}</span></div>
        <div><b>{short(d.bytes)}</b><span>stored</span></div>
        <div><b>{d.perSubject ? short(d.perSubject) : "—"}</b><span>per {d.human ? "person" : d.species === NOT_RECORDED ? "subject" : "animal"}</span></div>
      </div>
      <div className="meter">
        <div className="meter-row"><span>Metadata completeness</span><span className="num">{d.meta}%</span></div>
        <div className="meter-track"><div className="meter-fill" style={{ width: `${d.meta}%` }} /></div>
      </div>
      <div className="card-foot">
        <span className="num">DANDI:{d.id}{d.contact ? ` · ${d.contact}` : ""}</span>
        <span className="pill">{d.grants.length ? d.grants.map((g) => g.grant_number).join(", ") : "Public access"}</span>
      </div>
      <details className="more">
        <summary>Metadata details</summary>
        <dl>
          <dt>Files</dt><dd className="num">{fmt(d.files)}</dd>
          {d.variables.length > 0 && <><dt>NWB types</dt><dd>{d.variables.join(", ")}</dd></>}
          {d.keywords.length > 0 && <><dt>Keywords</dt><dd>{d.keywords.join(", ")}</dd></>}
          <dt>Version</dt><dd>{d.version}</dd>
          <dt>License</dt><dd>{d.license || "—"}</dd>
          {d.awards.length > 0 && <><dt>Awards</dt><dd className="num">{d.awards.join(", ")}</dd></>}
          {d.grants.map((g) => <Fragment key={g.grant_number}><dt>BBQS project</dt><dd><Link to={`/projects/${encodeURIComponent(g.grant_number)}/profile`}>{g.grant_number}</Link></dd></Fragment>)}
          <dt>Explore</dt><dd><a href={neurosift} target="_blank" rel="noreferrer">Neurosift</a> · <a href={url} target="_blank" rel="noreferrer">EMBER</a></dd>
          {d.modified && <><dt>Updated</dt><dd>{new Date(d.modified).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}</dd></>}
        </dl>
      </details>
    </article>
  );
}
