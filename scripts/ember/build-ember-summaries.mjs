#!/usr/bin/env node
// EMBER dashboard data: Cody Baker's ember-cache/dashboard-summaries, read at build time.
//
// The cache is a public daily summary of every EMBER dandiset (open ones in full, embargoed ones
// only as their ASH status). It needs no key or login, and this script must never send one.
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

const write = (obj) => { mkdirSync(dirname(OUT), { recursive: true }); writeFileSync(OUT, JSON.stringify(obj)); };

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try {
    const { records, format } = await readCache();
    const ash = await get(config.ashRegistry).then((r) => r.json()).then(ashGrants)
      .catch((e) => { console.warn(`::warning::ASH registry not read (${e.message}); embargoed datasets keep only our own grant links`); return {}; });
    write({ instance: config.instance, source: config.cache.jsonl, format, builtAt: new Date().toISOString(), ashGrants: ash, records });
    console.log(`ember summaries: ${Object.keys(records).length} records (${format}, ${config.instance}), ${Object.keys(ash).length} ASH projects -> ${OUT}`);
  } catch (e) {
    write({ instance: config.instance, source: config.cache.jsonl, builtAt: new Date().toISOString(), error: String(e.message || e) });
    console.error(`::error::EMBER summaries not built: ${e.message || e}`);
    process.exit(1);
  }
}
