import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Database, ExternalLink, SlidersHorizontal, X } from "lucide-react";
import { supabase } from "@/integrations/supabase/client";
import { selectWithOptionalColumns } from "@/lib/optionalColumns";
import { formatBytes } from "@/lib/formatBytes";
import { PageMeta } from "@/components/PageMeta";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";

// EMBER dashboard: what the consortium has deposited in EMBER (dandi.emberarchive.org), read live from
// EMBER's public API in the visitor's browser (it answers CORS for any origin). No key is sent: every
// dataset shown is public, and a key would add its owner's embargoed datasets to a public page.
// From our own database come only the two things EMBER does not know: which dandisets a curator has
// hidden as test uploads (set_dandiset_hidden, #506) and which BBQS grant each is linked to.
// Layout follows the BBQS Metadata Explorer mock: overview first, then a filterable list.

const EMBER_WEB = "https://dandi.emberarchive.org";
const EMBER_API = "https://api-dandi.emberarchive.org/api";
type Row = {
  dandiset_id: string;
  name: string;
  description: string | null;
  contact_name: string | null;
  file_count: number | null;
  size_bytes: number | null;
  license: string | null;
  access: string | null;
  species: string[];
  award_numbers: string[];
  version: string;
  approaches: string[];
  measurement_techniques: string[];
  variables_measured: string[];
  data_standards: string[];
  number_of_subjects: number | null;
  number_of_samples: number | null;
  ember_created: string | null;
  ember_modified: string | null;
};
type GrantLink = { grant_number: string; title: string | null; matched_award: string | null };
type Item = Row & {
  speciesL: string[];
  approachL: string[];
  techniqueL: string[];
  standardL: string[];
  status: "Published" | "Draft";
  grants: GrantLink[];
};

// "Mus musculus - House mouse" -> "House mouse"; "behavioral approach" -> "Behavioral".
const speciesLabel = (s: string) => {
  const parts = s.split(" - ");
  const label = (parts.length > 1 ? parts.slice(1).join(" - ") : s).trim();
  return label.charAt(0).toUpperCase() + label.slice(1);
};
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const approachLabel = (s: string) => cap(s.replace(/\s+approach$/i, "").trim());
const techniqueLabel = (s: string) => cap(s.replace(/\s+technique$/i, "").trim());
const standardLabel = (s: string) => s.replace(/^Neurodata Without Borders \(NWB\)$/i, "NWB").replace(/^Brain Imaging Data Structure \(BIDS\)$/i, "BIDS");
const uniq = (xs: string[]) => Array.from(new Set(xs));
const fmt = (n: number) => Math.round(n).toLocaleString("en-US");

type FacetKey = "species" | "approach" | "technique" | "standard" | "status" | "linked";
const FACETS: { key: FacetKey; title: string; get: (d: Item) => string[] }[] = [
  { key: "species", title: "Species", get: (d) => d.speciesL },
  { key: "approach", title: "Data type", get: (d) => d.approachL },
  { key: "technique", title: "Measurement technique", get: (d) => d.techniqueL },
  { key: "standard", title: "Data standard", get: (d) => d.standardL },
  { key: "status", title: "Status", get: (d) => [d.status] },
  { key: "linked", title: "BBQS project", get: (d) => [d.grants.length ? "Linked to a project" : "Not linked"] },
];
type Sel = Record<FacetKey, Set<string>>;
const emptySel = (): Sel => ({ species: new Set(), approach: new Set(), technique: new Set(), standard: new Set(), status: new Set(), linked: new Set() });

type Named = Array<{ name?: string }> | undefined;
type ApiVersionRef = { version: string; name: string; asset_count: number; size: number } | null;
type ApiDandiset = {
  identifier: string; created: string; modified: string; contact_person: string; embargo_status: string;
  draft_version: ApiVersionRef; most_recent_published_version: ApiVersionRef;
};
type ApiVersion = {
  name?: string; description?: string; license?: string[]; access?: Array<{ status?: string }>;
  contributor?: Array<{ awardNumber?: string }>;
  assetsSummary?: {
    numberOfFiles?: number; numberOfBytes?: number; numberOfSubjects?: number; numberOfSamples?: number;
    species?: Named; approach?: Named; measurementTechnique?: Named; dataStandard?: Named;
    variableMeasured?: Array<string | { value?: string }>;
  };
};

async function getJson<T>(url: string): Promise<T> {
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`EMBER API ${r.status} for ${url.replace(EMBER_API, "")}`);
  return r.json();
}
const names = (xs: Named) => uniq((xs || []).map((x) => (x?.name || "").trim()).filter(Boolean));
const CORE_AWARD = /\d?([A-Z]\d{2}[A-Z]{2}\d{6})/;   // R34DA059723, as ember-dandiset-sync matches grants

/** Every public EMBER dandiset, with its latest version's metadata (published, else the draft). */
async function fetchEmber(): Promise<Row[]> {
  const list: ApiDandiset[] = [];
  let url: string | null = `${EMBER_API}/dandisets/?page_size=100&draft=true&empty=false&embargoed=false`;
  while (url) {
    const page: { results: ApiDandiset[]; next: string | null } = await getJson(url);
    list.push(...page.results);
    url = page.next;
  }
  const open = list.filter((d) => d.embargo_status === "OPEN");
  const rows: Row[] = new Array(open.length);
  let next = 0;
  const worker = async () => {
    while (next < open.length) {
      const i = next++;
      const d = open[i];
      const ref = d.most_recent_published_version || d.draft_version;
      const tag = ref?.version || "draft";
      const v = await getJson<ApiVersion>(`${EMBER_API}/dandisets/${d.identifier}/versions/${tag}/`).catch(() => ({} as ApiVersion));
      const a = v.assetsSummary || {};
      const awards = (v.contributor || []).flatMap((c) => String(c.awardNumber || "").split(/[;,]+/))
        .map((x) => CORE_AWARD.exec(x.toUpperCase().replace(/\s+/g, ""))?.[1]).filter((x): x is string => !!x);
      rows[i] = {
        dandiset_id: d.identifier,
        name: v.name || ref?.name || `EMBER ${d.identifier}`,
        description: v.description || null,
        contact_name: d.contact_person || null,
        file_count: a.numberOfFiles ?? ref?.asset_count ?? null,
        size_bytes: a.numberOfBytes ?? ref?.size ?? null,
        license: v.license?.[0] || null,
        access: v.access?.[0]?.status || null,
        species: names(a.species),
        award_numbers: uniq(awards),
        version: tag,
        approaches: names(a.approach),
        measurement_techniques: names(a.measurementTechnique),
        variables_measured: uniq((a.variableMeasured || []).map((x) => (typeof x === "string" ? x : x?.value || "")).filter(Boolean)),
        data_standards: names(a.dataStandard),
        number_of_subjects: a.numberOfSubjects ?? null,
        number_of_samples: a.numberOfSamples ?? null,
        ember_created: d.created || null,
        ember_modified: d.modified || null,
      };
    }
  };
  await Promise.all(Array.from({ length: Math.min(6, open.length) }, worker));
  return rows;
}

/** From our database: hidden test uploads and grant links, keyed by dandiset id. Optional: if either
 *  read fails the dashboard still shows EMBER, just without hiding or links. */
async function fetchLocal() {
  const [mirror, links] = await Promise.all([
    selectWithOptionalColumns<{ id: string; dandiset_id: string; hidden?: boolean }[]>(
      "dandisets", "id, dandiset_id", ["hidden"], (q) => q.eq("instance", "ember")),
    supabase.from("grant_dandisets").select("dandiset_id, matched_award, grant:grants(grant_number, title)"),
  ]);
  const idToDandiset = new Map((mirror.data || []).map((m) => [m.id, m.dandiset_id]));
  const hidden = new Set((mirror.data || []).filter((m) => m.hidden === true).map((m) => m.dandiset_id));
  const grants = new Map<string, GrantLink[]>();
  type LinkRow = { dandiset_id: string; matched_award: string | null; grant: { grant_number: string; title: string | null } | null };
  for (const l of (links.data as unknown as LinkRow[]) || []) {
    const ds = idToDandiset.get(l.dandiset_id);
    if (!ds || !l.grant?.grant_number) continue;
    const list = grants.get(ds) || [];
    list.push({ grant_number: l.grant.grant_number, title: l.grant.title, matched_award: l.matched_award });
    grants.set(ds, list);
  }
  return { hidden, grants };
}

function useEmberData() {
  return useQuery({
    queryKey: ["ember-dashboard-live"],
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const [rows, local] = await Promise.all([fetchEmber(), fetchLocal().catch(() => ({ hidden: new Set<string>(), grants: new Map<string, GrantLink[]>() }))]);
      const items: Item[] = rows.filter((r) => !local.hidden.has(r.dandiset_id)).map((r) => ({
        ...r,
        speciesL: uniq(r.species.map(speciesLabel)),
        approachL: uniq(r.approaches.map(approachLabel)),
        techniqueL: uniq(r.measurement_techniques.map(techniqueLabel)),
        standardL: uniq(r.data_standards.map(standardLabel)),
        status: r.version !== "draft" ? "Published" : "Draft",
        grants: local.grants.get(r.dandiset_id) || [],
      }));
      return { items, hiddenCount: rows.length - items.length, fetchedAt: new Date().toISOString() };
    },
  });
}

function counts(list: Item[], get: (d: Item) => string[]) {
  const m = new Map<string, number>();
  for (const d of list) for (const v of get(d)) m.set(v, (m.get(v) || 0) + 1);
  return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

export default function EmberDashboard() {
  const { data, isLoading, error } = useEmberData();
  const [view, setView] = useState<"overview" | "datasets">("overview");
  const [sel, setSel] = useState<Sel>(emptySel);
  const [q, setQ] = useState("");
  const [includeEmpty, setIncludeEmpty] = useState(false);
  const [sort, setSort] = useState<SortKey>("size");
  const [railOpen, setRailOpen] = useState(false);

  const all = data?.items || [];

  const matches = (d: Item, skip?: FacetKey) => {
    if (!includeEmpty && !(d.file_count && d.file_count > 0)) return false;
    for (const f of FACETS) {
      if (f.key === skip || sel[f.key].size === 0) continue;
      if (!f.get(d).some((v) => sel[f.key].has(v))) return false;
    }
    if (q) {
      const hay = `${d.name} ${d.dandiset_id} ${d.contact_name || ""} ${d.speciesL.join(" ")} ${d.grants.map((g) => g.grant_number).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  };
  const list = useMemo(() => all.filter((d) => matches(d)), [all, sel, q, includeEmpty]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (key: FacetKey, v: string) =>
    setSel((s) => {
      const next = { ...s, [key]: new Set(s[key]) };
      if (next[key].has(v)) next[key].delete(v);
      else next[key].add(v);
      return next;
    });
  const nActive = FACETS.reduce((n, f) => n + sel[f.key].size, 0) + (q ? 1 : 0) + (includeEmpty ? 1 : 0);
  const reset = () => { setSel(emptySel()); setQ(""); setIncludeEmpty(false); };
  const showCell = (species: string, approach: string) => {
    const s = emptySel();
    s.species.add(species);
    s.approach.add(approach);
    setSel(s);
    setView("datasets");
    window.scrollTo(0, 0);
  };

  return (
    <div className="container mx-auto px-4 sm:px-6 py-8">
      <PageMeta title="EMBER Dashboard" description="What the BBQS consortium has deposited in the EMBER archive: data types, species, files and linked projects." />
      <div className="flex flex-wrap items-end justify-between gap-4 mb-6">
        <div>
          <h1 className="text-2xl font-bold text-foreground flex items-center gap-2"><Database className="h-6 w-6" />EMBER Dashboard</h1>
          <p className="text-muted-foreground">
            Live from the <a className="text-primary hover:underline" href={EMBER_WEB} target="_blank" rel="noreferrer">EMBER archive</a> API
            {data ? ` · fetched ${new Date(data.fetchedAt).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}` : ""}
            {data?.hiddenCount ? ` · ${data.hiddenCount} test upload${data.hiddenCount === 1 ? "" : "s"} hidden` : ""}
          </p>
        </div>
        <div role="tablist" aria-label="Views" className="flex gap-1 rounded-lg bg-muted p-1">
          {(["overview", "datasets"] as const).map((v) => (
            <button key={v} role="tab" aria-selected={view === v} onClick={() => setView(v)}
              className={`px-4 py-1.5 rounded-md text-sm font-medium capitalize ${view === v ? "bg-card text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
              {v}
            </button>
          ))}
        </div>
      </div>

      {error ? (
        <div className="rounded-xl border border-destructive/40 bg-destructive/5 p-6 text-sm">Could not load EMBER datasets: {(error as Error).message}</div>
      ) : isLoading ? (
        <div className="space-y-4"><Skeleton className="h-24 w-full" /><Skeleton className="h-72 w-full" /></div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[260px_minmax(0,1fr)] items-start">
          <Button variant="outline" size="sm" className="lg:hidden w-fit" onClick={() => setRailOpen((o) => !o)} aria-expanded={railOpen}>
            <SlidersHorizontal className="h-4 w-4 mr-2" />Filters{nActive ? ` (${nActive})` : ""}
          </Button>
          <aside aria-label="Filters" className={`${railOpen ? "flex" : "hidden"} lg:flex flex-col gap-5 lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto pr-1`}>
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Filters</h2>
              {nActive > 0 && <button className="text-sm text-primary hover:underline" onClick={reset}>Reset all</button>}
            </div>
            <input type="search" value={q} onChange={(e) => setQ(e.target.value.trim().toLowerCase())} placeholder="Search name, ID, contact or grant"
              aria-label="Search datasets" className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary" />
            {FACETS.map((f) => {
              const base = all.filter((d) => matches(d, f.key));
              const opts = counts(all, f.get).map(([v]) => v);
              if (!opts.length) return null;
              const c = new Map(counts(base, f.get));
              return (
                <div key={f.key} role="group" aria-label={f.title} className="flex flex-col gap-1">
                  <h3 className="text-sm font-semibold">{f.title}</h3>
                  {opts.slice(0, f.key === "technique" || f.key === "species" ? 12 : 20).map((v) => {
                    const n = c.get(v) || 0, on = sel[f.key].has(v);
                    return (
                      <label key={v} className={`grid grid-cols-[16px_1fr_auto] items-center gap-2 py-0.5 text-sm cursor-pointer ${n === 0 && !on ? "opacity-45" : ""}`}>
                        <input type="checkbox" checked={on} onChange={() => toggle(f.key, v)} className="accent-primary h-4 w-4" />
                        <span className="truncate" title={v}>{v}</span>
                        <span className="text-xs text-muted-foreground font-mono tabular-nums">{n}</span>
                      </label>
                    );
                  })}
                </div>
              );
            })}
            <label className="flex items-center gap-2 text-sm cursor-pointer">
              <input type="checkbox" checked={includeEmpty} onChange={(e) => setIncludeEmpty(e.target.checked)} className="accent-primary h-4 w-4" />
              Include dandisets with no files yet
            </label>
          </aside>

          <main className="min-w-0 flex flex-col gap-5">
            {view === "overview" ? (
              <Overview list={list} total={all.filter((d) => includeEmpty || (d.file_count ?? 0) > 0).length}  onCell={showCell} filtered={nActive > 0} />
            ) : (
              <Datasets list={list} sort={sort} setSort={setSort} sel={sel} toggle={toggle} q={q} clearQ={() => setQ("")} />
            )}
          </main>
        </div>
      )}
    </div>
  );
}

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <div className="rounded-xl border border-border bg-card px-4 py-3 flex flex-col gap-0.5">
      <b className="font-mono font-medium text-2xl tabular-nums leading-tight">{value}</b>
      <span className="text-xs text-muted-foreground">{label}</span>
    </div>
  );
}

function Panel({ title, sub, children }: { title: string; sub?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-border bg-card p-5 flex flex-col gap-3 min-w-0">
      <div>
        <h3 className="font-semibold">{title}</h3>
        {sub && <p className="text-xs text-muted-foreground mt-0.5">{sub}</p>}
      </div>
      {children}
    </section>
  );
}

function Bars({ rows, format = fmt }: { rows: [string, number][]; format?: (v: number) => string }) {
  const max = Math.max(1, ...rows.map((r) => r[1]));
  if (!rows.length) return <p className="text-sm text-muted-foreground">No data in this selection.</p>;
  return (
    <div className="flex flex-col gap-2">
      {rows.map(([label, v]) => (
        <div key={label} className="grid grid-cols-[minmax(96px,170px)_1fr_auto] items-center gap-3 text-sm">
          <span className="truncate" title={label}>{label}</span>
          <div className="h-3 rounded-r bg-muted"><div className="h-3 rounded-r bg-primary min-w-[2px]" style={{ width: `${(v / max) * 100}%` }} /></div>
          <span className="font-mono text-xs tabular-nums text-muted-foreground">{format(v)}</span>
        </div>
      ))}
    </div>
  );
}

function Overview({ list, total, onCell, filtered }: { list: Item[]; total: number; onCell: (s: string, a: string) => void; filtered: boolean }) {
  const files = list.reduce((s, d) => s + (d.file_count || 0), 0);
  const bytes = list.reduce((s, d) => s + (d.size_bytes || 0), 0);
  const subjects = list.reduce((s, d) => s + (d.number_of_subjects || 0), 0);
  const species = counts(list, (d) => d.speciesL);
  const grants = new Set(list.flatMap((d) => d.grants.map((g) => g.grant_number)));
  const published = list.filter((d) => d.status === "Published").length;

  // Heatmap: species (rows) x data type (columns), dandiset counts.
  const rowsSp = species.slice(0, 10).map(([s]) => s);
  const colsAp = counts(list, (d) => d.approachL).slice(0, 7).map(([a]) => a);
  const cell = new Map<string, number>();
  let cellMax = 0;
  for (const d of list) for (const s of d.speciesL) for (const a of d.approachL) {
    const k = `${s}|${a}`, v = (cell.get(k) || 0) + 1;
    cell.set(k, v);
    cellMax = Math.max(cellMax, v);
  }

  // Deposits per year, from EMBER's creation date.
  const years = new Map<string, number>();
  for (const d of list) if (d.ember_created) { const y = d.ember_created.slice(0, 4); years.set(y, (years.get(y) || 0) + 1); }
  const yearRows = [...years.entries()].sort((a, b) => a[0].localeCompare(b[0]));

  return (
    <>
      <div className="flex flex-col gap-1">
        <h2 className="text-2xl font-semibold leading-tight text-balance">
          {list.length ? `${fmt(list.length)} datasets, ${formatBytes(bytes)} across ${species.length} species` : "No datasets match these filters"}
        </h2>
        <p className="text-sm text-muted-foreground max-w-[72ch]">
          {filtered
            ? `Showing ${list.length} of ${total} datasets. Reset the filters to see everything in EMBER.`
            : "What the consortium has deposited in EMBER so far: which data types, from which species, how much, and which BBQS projects it comes from."}
        </p>
      </div>
      <div className="grid gap-3 grid-cols-2 sm:grid-cols-3 xl:grid-cols-6">
        <Stat value={fmt(list.length)} label="datasets" />
        <Stat value={fmt(files)} label="files" />
        <Stat value={formatBytes(bytes)} label="stored" />
        <Stat value={fmt(subjects)} label="subjects" />
        <Stat value={String(species.length)} label="species" />
        <Stat value={String(grants.size)} label="BBQS projects linked" />
      </div>

      <Panel title="What data, from which species" sub="Number of datasets by species and data type. Select a cell to list those datasets. A dataset counts in every data type it contains.">
        {!colsAp.length || !rowsSp.length ? (
          <p className="text-sm text-muted-foreground">No data types recorded for this selection.</p>
        ) : (
          <>
            <div className="overflow-x-auto">
              <div className="grid gap-[3px] min-w-[640px]" style={{ gridTemplateColumns: `minmax(130px,170px) repeat(${colsAp.length}, minmax(72px,1fr))` }}>
                <div />
                {colsAp.map((a) => <div key={a} className="text-xs font-semibold text-muted-foreground text-center self-end pb-1.5 px-0.5">{a}</div>)}
                {rowsSp.map((s) => (
                  <Fragment key={s}>
                    <div className="flex flex-col justify-center pr-2">
                      <b className="text-sm font-semibold truncate" title={s}>{s}</b>
                      <span className="text-xs text-muted-foreground font-mono">{((n) => `${n} dataset${n === 1 ? "" : "s"}`)(list.filter((d) => d.speciesL.includes(s)).length)}</span>
                    </div>
                    {colsAp.map((a) => {
                      const v = cell.get(`${s}|${a}`) || 0;
                      if (!v) return <div key={a} aria-label={`${s}, ${a}: none`} className="rounded-md min-h-[40px] bg-muted/60 text-muted-foreground grid place-items-center text-xs">·</div>;
                      const lvl = Math.min(4, Math.max(1, Math.ceil(Math.sqrt(v / cellMax) * 4)));
                      return (
                        <button key={a} onClick={() => onCell(s, a)} aria-label={`${s}, ${a}: ${v} datasets. Show datasets`}
                          className={`rounded-md min-h-[40px] font-mono text-xs hover:outline hover:outline-2 hover:outline-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-foreground ${lvl >= 3 ? "text-primary-foreground" : "text-foreground"}`}
                          style={{ background: `hsl(var(--primary) / ${[0, 0.18, 0.4, 0.7, 1][lvl]})` }}>
                          {v}
                        </button>
                      );
                    })}
                  </Fragment>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>Fewer</span>
              {[0.18, 0.4, 0.7, 1].map((o) => <i key={o} className="inline-block h-2.5 w-7 rounded-sm" style={{ background: `hsl(var(--primary) / ${o})` }} />)}
              <span>More datasets</span>
            </div>
          </>
        )}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="How it was measured" sub="Datasets by measurement technique (top 10)">
          <Bars rows={counts(list, (d) => d.techniqueL).slice(0, 10)} />
        </Panel>
        <Panel title="Where the bytes are" sub="Storage by species (top 8)">
          <Bars rows={species.slice(0, 8).map(([s]) => [s, list.filter((d) => d.speciesL.includes(s)).reduce((t, d) => t + (d.size_bytes || 0), 0)] as [string, number])} format={formatBytes} />
        </Panel>
        <Panel title="How far along" sub="Published versions versus drafts">
          {(
            <>
              <div className="flex h-6 gap-0.5 rounded-md overflow-hidden" role="img" aria-label={`${published} published, ${list.length - published} draft`}>
                <div className="bg-primary min-w-[3px]" style={{ flex: published || 0.001 }} />
                <div className="bg-primary/30 min-w-[3px]" style={{ flex: list.length - published || 0.001 }} />
              </div>
              <div className="flex gap-4 text-sm">
                <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-primary" />Published <b className="font-mono">{published}</b></span>
                <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-primary/30" />Draft <b className="font-mono">{list.length - published}</b></span>
              </div>
            </>
          )}
        </Panel>
        <Panel title="When it arrived" sub="Datasets created in EMBER, by year">
          <Bars rows={yearRows} />
        </Panel>
      </div>
      <Panel title="Data standards" sub="Formats the files follow">
        <Bars rows={counts(list, (d) => d.standardL)} />
      </Panel>
      <p className="text-xs text-muted-foreground max-w-[90ch]">
        Counts come from EMBER's own asset summaries, fetched live. Test uploads a curator has hidden are left out, and so are dandisets with no files unless you include them.
        A dataset is linked to a BBQS project when its <code>contributor.awardNumber</code> matches the project's grant.
      </p>
    </>
  );
}

type SortKey = "size" | "files" | "subjects" | "modified" | "id";
function Datasets({ list, sort, setSort, sel, toggle, q, clearQ }: {
  list: Item[]; sort: SortKey; setSort: (s: SortKey) => void; sel: Sel; toggle: (k: FacetKey, v: string) => void; q: string; clearQ: () => void;
}) {
  const key: Record<string, (d: Item) => number | string> = {
    size: (d) => d.size_bytes || 0,
    files: (d) => d.file_count || 0,
    subjects: (d) => d.number_of_subjects || 0,
    modified: (d) => d.ember_modified || "",
    id: (d) => d.dandiset_id,
  };
  const sorted = [...list].sort((a, b) => {
    const x = key[sort](a), y = key[sort](b);
    return sort === "id" ? String(x).localeCompare(String(y)) : x < y ? 1 : x > y ? -1 : 0;
  });
  const bytes = list.reduce((s, d) => s + (d.size_bytes || 0), 0);
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground"><b className="text-foreground">{list.length}</b> datasets · <b className="text-foreground font-mono">{formatBytes(bytes)}</b></p>
        <label className="flex items-center gap-2 text-sm text-muted-foreground">Sort by
          <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)} className="rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground">
            <option value="size">Size</option>
            <option value="files">Files</option>
            <option value="subjects">Subjects</option>
            <option value="modified">Recently modified</option>
            <option value="id">Dandiset ID</option>
          </select>
        </label>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {FACETS.flatMap((f) => [...sel[f.key]].map((v) => (
          <button key={f.key + v} onClick={() => toggle(f.key, v)} className="inline-flex items-center gap-1 rounded-full bg-primary/10 text-primary px-2.5 py-1 text-xs hover:bg-primary/15">
            {f.title}: {v}<X className="h-3 w-3" />
          </button>
        )))}
        {q && <button onClick={clearQ} className="inline-flex items-center gap-1 rounded-full bg-primary/10 text-primary px-2.5 py-1 text-xs">Search: {q}<X className="h-3 w-3" /></button>}
      </div>
      {!sorted.length ? (
        <div className="rounded-xl border border-dashed border-border bg-card p-10 text-center text-muted-foreground">No datasets match. Remove a filter to widen the results.</div>
      ) : (
        <div className="grid gap-3.5 grid-cols-[repeat(auto-fill,minmax(min(100%,330px),1fr))]">
          {sorted.map((d) => <DatasetCard key={d.dandiset_id} d={d} />)}
        </div>
      )}
    </>
  );
}

function DatasetCard({ d }: { d: Item }) {
  const url = `${EMBER_WEB}/dandiset/${d.dandiset_id}`;
  const neurosift = `https://neurosift.app/dandiset/${d.dandiset_id}?dandisetVersion=${d.version}&staging=ember`;
  return (
    <article className="rounded-xl border border-border bg-card p-4 flex flex-col gap-3 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-primary truncate">{d.speciesL.join(" · ") || "Species not recorded"}</span>
        <span className="rounded-full border border-border bg-muted px-2 py-0.5 text-xs whitespace-nowrap">{d.status}</span>
      </div>
      <h3 className="font-semibold leading-snug text-balance">
        <a href={url} target="_blank" rel="noreferrer" className="hover:text-primary inline-flex items-start gap-1">{d.name}<ExternalLink className="h-3 w-3 mt-1 opacity-60 shrink-0" /></a>
      </h3>
      {(d.approachL.length > 0 || d.standardL.length > 0) && (
        <div className="flex flex-wrap gap-1.5">
          {d.approachL.map((a) => <span key={a} className="rounded-md bg-muted px-2 py-0.5 text-xs">{a}</span>)}
          {d.standardL.map((s) => <span key={s} className="rounded-md bg-primary/10 text-primary px-2 py-0.5 text-xs font-medium">{s}</span>)}
        </div>
      )}
      <div className="grid grid-cols-3 gap-2 border-y border-border py-2.5">
        <div className="flex flex-col"><b className="font-mono font-medium text-lg tabular-nums">{d.number_of_subjects != null ? fmt(d.number_of_subjects) : "—"}</b><span className="text-xs text-muted-foreground">subjects</span></div>
        <div className="flex flex-col"><b className="font-mono font-medium text-lg tabular-nums">{d.file_count != null ? fmt(d.file_count) : "—"}</b><span className="text-xs text-muted-foreground">files</span></div>
        <div className="flex flex-col"><b className="font-mono font-medium text-lg tabular-nums">{formatBytes(d.size_bytes)}</b><span className="text-xs text-muted-foreground">stored</span></div>
      </div>
      {d.grants.length > 0 && (
        <p className="text-xs text-muted-foreground">
          BBQS project:{" "}
          {d.grants.map((g, i) => (
            <span key={g.grant_number}>{i > 0 && ", "}<Link to={`/projects/${encodeURIComponent(g.grant_number)}/profile`} className="text-primary hover:underline font-mono">{g.grant_number}</Link></span>
          ))}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="font-mono">DANDI:{d.dandiset_id}{d.contact_name ? ` · ${d.contact_name}` : ""}</span>
        <a href={neurosift} target="_blank" rel="noreferrer" className="text-primary hover:underline">Neurosift →</a>
      </div>
      <details className="text-xs">
        <summary className="cursor-pointer text-primary font-medium">Metadata details</summary>
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
          {d.techniqueL.length > 0 && <><dt className="text-muted-foreground">Techniques</dt><dd className="break-words">{d.techniqueL.join(", ")}</dd></>}
          {d.variables_measured.length ? <><dt className="text-muted-foreground">Variables</dt><dd className="break-words">{d.variables_measured.join(", ")}</dd></> : null}
          {d.number_of_samples != null && <><dt className="text-muted-foreground">Samples</dt><dd className="font-mono">{fmt(d.number_of_samples)}</dd></>}
          <dt className="text-muted-foreground">Version</dt><dd>{d.version}</dd>
          <dt className="text-muted-foreground">License</dt><dd className="break-words">{d.license?.replace(/^spdx:/, "") || "—"}</dd>
          <dt className="text-muted-foreground">Access</dt><dd>{d.access?.replace(/^dandi:/, "").replace(/([a-z])([A-Z])/g, "$1 $2") || "—"}</dd>
          {d.award_numbers.length ? <><dt className="text-muted-foreground">Awards</dt><dd className="font-mono break-words">{d.award_numbers.join(", ")}</dd></> : null}
          {d.ember_modified && <><dt className="text-muted-foreground">Modified</dt><dd>{new Date(d.ember_modified).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}</dd></>}
        </dl>
      </details>
    </article>
  );
}
