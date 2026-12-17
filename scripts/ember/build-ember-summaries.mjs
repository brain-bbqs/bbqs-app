#!/usr/bin/env node
// EMBER dashboard data: Cody Baker's ember-cache/dashboard-summaries, read at build time.
//
// The cache is a public daily summary of every EMBER dandiset (open ones in full, embargoed ones
// only as their ASH status). It needs no key or login, and this script must never send one.
// Until the cache reads production EMBER, a stopgap reads production's public API (see below).
// It also reads ASH's public project registry (brain-bbqs/bbqs-ash dispatch/projects.json) to tie
// an ASH project, the only thing an embargoed record names, to its grant: each project's container
// image is named after the grant (kemere-r34da059514-ingest).
//
//   node scripts/ember/build-ember-summaries.mjs [--out <file>]
//
// Default output: public/data/ember-summaries.json (gitignored, for `npm run dev`). The Pages
// workflow writes dist/data/ember-summaries.json after `vite build`. Read only: nothing is written
// anywhere but the output file. On failure the file holds {"error": ...} so the page says so
// clearly, and the process exits 1 so the workflow step shows red without blocking the deploy.
import { gunzipSync } from "node:zlib";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const config = JSON.parse(readFileSync(join(ROOT, "src", "config", "ember.json"), "utf8"));
const outArg = process.argv.indexOf("--out");
const OUT = outArg > 0 ? process.argv[outArg + 1] : join(ROOT, "public", "data", "ember-summaries.json");

async function get(url) {
  const r = await fetch(url, { headers: { "User-Agent": "bbqs-ember-dashboard" } });
  if (!r.ok) { const e = new Error(`${r.status} ${r.statusText} for ${url}`); e.status = r.status; throw e; }
  return r;
}

/** JSON Lines of single-key objects -> one object; a later line for a key wins (as the README says). */
export function parseLines(text, into = {}) {
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    Object.assign(into, JSON.parse(line));
  }
  return into;
}

async function readCache() {
  try {
    const gz = Buffer.from(await (await get(config.cache.jsonl)).arrayBuffer());
    return { records: parseLines(gunzipSync(gz).toString("utf8")), format: "jsonl.gz" };
  } catch (e) {
    if (e.status !== 404) throw e;
  }
  // Past 50 MiB the cache is published as a Zarr store of gzip-compressed JSON Lines chunks instead.
  let listing;
  try {
    listing = await (await get(config.cache.zarrChunks)).json();
  } catch (e) {
    throw new Error(`neither the JSON Lines file nor the Zarr store could be read (${e.message})`);
  }
  const files = listing.map((x) => x.download_url).sort((a, b) => Number(a.split("/").pop()) - Number(b.split("/").pop()));
  const records = {};
  for (const url of files) parseLines(gunzipSync(Buffer.from(await (await get(url)).arrayBuffer())).toString("utf8"), records);
  return { records, format: `zarr (${files.length} chunks)` };
}

/** ASH project key ("kemere", "sanes/big-arena-2024-12") -> core grant number, from the image name. */
export function ashGrants(registry) {
  const out = {};
  for (const p of registry?.projects ?? []) {
    const key = p.project ? `${p.lab}/${p.project}` : p.lab;
    const m = /-([a-z]\d{2}[a-z]{2}\d{6})-ingest\b/i.exec(p.container_image || "");
    if (key && m) out[key] = m[1].toUpperCase();
  }
  return out;
}

/** ASH project key -> species the registry records for it ("kemere" -> "Ovis aries"). */
export function ashSpecies(registry) {
  const out = {};
  for (const p of registry?.projects ?? []) {
    const key = p.project ? `${p.lab}/${p.project}` : p.lab;
    const sp = p.metadata?.species ?? p.dandiset_metadata_species;
    if (key && typeof sp === "string" && sp.trim()) out[key] = sp.trim();
  }
  return out;
}

/**
 * Stopgap only: the embargoed datasets ASH works on, from its public registry, as cache-shaped
 * embargoed records. The registry names each project's incoming and standardized dandisets but not
 * its progress, so session counts are null (unknown), never 0. The cache replaces all of this.
 */
export function registryEmbargoed(registry, openIds) {
  const out = {};
  for (const p of registry?.projects ?? []) {
    const project = p.project ? `${p.lab}/${p.project}` : p.lab;
    const pairs = [[p.incoming_dandiset_id, "incoming", p.standardized_dandiset_id], [p.standardized_dandiset_id, "standardized", p.incoming_dandiset_id]];
    for (const [id, role, counterpart] of pairs) {
      if (!id || openIds.has(id)) continue;
      const rec = out[id] ?? (out[id] = { access: "embargoed", ash: [], issues: [] });
      rec.ash.push({ project, role, counterpart: counterpart || null, sessions_converted: null, sessions_uploaded: null,
        sessions_pending: null, sessions_failed: null, upload_pending: null, last_run: null });
    }
  }
  return out;
}

// ---------- stopgap: production EMBER's public API, until the cache reads production ----------
// The cache reads the EMBER sandbox until ember-cache/dashboard-summaries#2. While it does and the
// config asks for production, open production datasets are read here, anonymously (GET only, no
// key: an anonymous reader sees open datasets and nothing else), into the cache's record format, so
// the page has one shape to read. Embargoed datasets are invisible this way; they arrive with the
// cache. Fields the API has no source for (ash, issues) stay empty.

/** Which archive the cache's records came from, by their url; null if it has none. */
export function cacheInstance(records) {
  const urls = Object.values(records).map((r) => r.url).filter(Boolean);
  if (!urls.length) return null;
  return urls.some((u) => /sandbox\./.test(u)) ? "sandbox" : "production";
}

const NWB_MODALITIES = new Set(["ecephys", "icephys", "ophys", "behavior", "image", "ogen", "misc", "retinotopy"]);
const BIDS_DATATYPES = new Set(["anat", "func", "dwi", "fmap", "perf", "beh", "eeg", "ieeg", "meg", "micr", "motion", "nirs", "pet", "emg"]);
const MIME = {
  nwb: "application/x-nwb", mp4: "video/mp4", avi: "video/x-msvideo", mov: "video/quicktime", mkv: "video/x-matroska", webm: "video/webm",
  wav: "audio/wav", flac: "audio/flac", mp3: "audio/mpeg", json: "application/json", tsv: "text/tab-separated-values", csv: "text/csv",
  zarr: "application/x-zarr", h5: "application/x-hdf5", slp: "application/x-sleap", pkg: "application/x-sleap", tif: "image/tiff", tiff: "image/tiff",
  png: "image/png", jpg: "image/jpeg", nii: "application/x-nifti", gz: "application/gzip", yaml: "application/x-yaml", txt: "text/plain",
};

/** Asset paths -> subjects/sessions, NWB modalities, BIDS datatypes and media types, the way the cache reports them. */
export function summarizePaths(paths) {
  const subjects = new Set(), sessions = new Map(), nwb = new Set(), bids = new Set(), formats = {};
  for (const path of paths) {
    const sub = /(?:^|\/)sub-([^/_]+)/.exec(path)?.[1];
    const ses = /(?:^|[/_])ses-([^/_.]+)/.exec(path)?.[1];
    if (sub) { subjects.add(sub); if (ses) { if (!sessions.has(sub)) sessions.set(sub, new Set()); sessions.get(sub).add(ses); } }
    const parts = path.split("/");
    for (const seg of parts.slice(0, -1)) if (BIDS_DATATYPES.has(seg)) bids.add(seg);
    const file = parts.at(-1);
    const nwbSuffix = /_([a-z+]+)\.nwb$/i.exec(file)?.[1];
    if (nwbSuffix) for (const m of nwbSuffix.toLowerCase().split("+")) if (NWB_MODALITIES.has(m)) nwb.add(m);
    const ext = /\.([a-z0-9]+)$/i.exec(file.replace(/\.gz$/i, ""))?.[1]?.toLowerCase();
    const mime = (ext && MIME[ext]) || "application/octet-stream";
    formats[mime] = (formats[mime] || 0) + 1;
  }
  const per = [...sessions.values()].map((s) => s.size).sort((a, b) => a - b);
  const total = per.reduce((a, b) => a + b, 0);
  return {
    subjectsFromPaths: subjects.size || null,
    sessions: total || null,
    sessions_per_subject: per.length ? { min: per[0], median: per[Math.floor(per.length / 2)], max: per.at(-1) } : null,
    nwb_modalities: [...nwb].sort(), bids_datatypes: [...bids].sort(), encoding_formats: formats,
  };
}

/** "R34DA059514", "1R61MH135109-01, U01DA063534" -> NIH awards in the cache's shape. */
export function parseAwards(contributors) {
  const out = [];
  for (const c of contributors || []) {
    if (!(c.roleName || []).includes("dcite:Funder") && !c.awardNumber) continue;
    const numbers = String(c.awardNumber || "").split(/[,;\s]+/).filter(Boolean);
    for (const number of numbers.length ? numbers : [""]) {
      const m = /\d?([A-Z]\d{2})([A-Z]{2}\d{6})/.exec(number.toUpperCase());
      out.push({ funder: c.name || "", number, nih_project: m ? m[1] + m[2] : null, nih_serial: m ? m[2] : null });
    }
  }
  return out.filter((a) => a.number);
}

async function pool(items, n, fn) {
  const out = new Array(items.length);
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => { while (i < items.length) { const k = i++; out[k] = await fn(items[k]); } }));
  return out;
}

async function readProductionApi(api, archive) {
  const list = [];
  for (let url = `${api}/dandisets/?page_size=100&empty=false&embargoed=false&draft=true`; url;) {
    const page = await (await get(url)).json();
    list.push(...page.results);
    url = page.next;
  }
  const records = {};
  await pool(list, 6, async (d) => {
    const id = d.identifier;
    const meta = await (await get(`${api}/dandisets/${id}/versions/draft/`)).json();
    const paths = [];
    for (let url = `${api}/dandisets/${id}/versions/draft/assets/?page_size=1000`; url;) {
      const page = await (await get(url)).json();
      paths.push(...page.results.map((a) => a.path));
      url = page.next;
    }
    const s = meta.assetsSummary || {};
    const p = summarizePaths(paths);
    const names = (xs) => (xs || []).map((x) => x.name).filter(Boolean);
    records[id] = {
      access: "open",
      name: meta.name || d.draft_version?.name || "",
      url: `${archive}/dandiset/${id}/draft`,
      status: d.draft_version?.status || "",
      created: d.created, modified: d.modified,
      latest_published_version: d.most_recent_published_version?.version ?? null,
      contributors: (meta.contributor || []).filter((c) => c.schemaKey === "Person").map((c) => ({ name: (c.name || "").trim(), roles: c.roleName || [] })),
      awards: parseAwards(meta.contributor),
      species: names(s.species), approaches: names(s.approach), measurement_techniques: names(s.measurementTechnique),
      variables_measured: s.variableMeasured || [], data_standards: names(s.dataStandard),
      files: s.numberOfFiles ?? paths.length, bytes: s.numberOfBytes ?? d.draft_version?.size ?? 0,
      encoding_formats: p.encoding_formats, nwb_modalities: p.nwb_modalities, bids_datatypes: p.bids_datatypes,
      subjects: s.numberOfSubjects ?? p.subjectsFromPaths, sessions: p.sessions, sessions_per_subject: p.sessions_per_subject,
      ash: [], issues: [],
    };
  });
  return records;
}

const write = (obj) => { mkdirSync(dirname(OUT), { recursive: true }); writeFileSync(OUT, JSON.stringify(obj)); };

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try {
    let { records, format } = await readCache();
    let source = config.cache.jsonl;
    const registry = await get(config.ashRegistry).then((r) => r.json())
      .catch((e) => { console.warn(`::warning::ASH registry not read (${e.message}); embargoed datasets keep only our own grant links`); return null; });
    const ash = ashGrants(registry);
    const from = cacheInstance(records);
    if (config.instance === "production" && from === "sandbox" && config.stopgap?.api) {
      // The cache has not switched yet: read production's open datasets directly, anonymously, and
      // take the embargoed ones ASH works on from its public registry (counts only).
      const open = await readProductionApi(config.stopgap.api, config.instances.production.archive);
      records = { ...registryEmbargoed(registry, new Set(Object.keys(open))), ...open };
      source = config.stopgap.api;
      format = "ember-api + ASH registry (stopgap until the cache reads production)";
    } else if (from && from !== config.instance) {
      console.warn(`::warning::the cache holds ${from} records but the config asks for ${config.instance}`);
    }
    write({ instance: config.instance, source, format, builtAt: new Date().toISOString(), ashGrants: ash, ashSpecies: ashSpecies(registry), records });
    console.log(`ember summaries: ${Object.keys(records).length} records (${format}, ${config.instance}), ${Object.keys(ash).length} ASH projects -> ${OUT}`);
  } catch (e) {
    write({ instance: config.instance, source: config.cache.jsonl, builtAt: new Date().toISOString(), error: String(e.message || e) });
    console.error(`::error::EMBER summaries not built: ${e.message || e}`);
    process.exit(1);
  }
}
