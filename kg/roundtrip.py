#!/usr/bin/env python3
"""How close is the KG to the database? Cell by cell, for every table the graph should carry.

The goal is a one-to-one, lossless mapping: the database could be rebuilt from the graph. So for
each table this reads every row the key can see and asks, per non-null cell, whether that value is
on the row's node in the export. A cell is `carried` when some predicate on the node holds an equal
value; otherwise it is `dropped`. A row with no node at all is `unnoded`. This needs no mapping
spec, so it can't be fooled by a mapping that claims a column it never writes.

    python kg/roundtrip.py [DATA_FILE] [--json OUT]    # anon by default; SUPABASE_KEY for full access

Compare against a FRESH export: an older file makes every value edited since look dropped.

On an anon key this measures the public projection only: RLS-hidden rows and columns are out of
reach, and are reported as such rather than counted as carried.

A link table (LINKS) holds no fact cells, only the link a row stands for, so it is measured as
links: a row is carried when its triple is in the export. Links are counted apart from the cells,
and the overall percentage is of cells alone.
"""
import json
from collections import defaultdict
from pathlib import Path

import click
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from bbqs_kg import BBQS, BID, TYPE_CLASS, BBQSKnowledgeGraph, HERE

# Columns that carry no fact about the entity: surrogate keys and join keys the node's IRI or its
# links already stand for, and bookkeeping the graph deliberately leaves out.
STRUCTURAL = {"id", "resource_id", "created_at", "updated_at", "created_by", "last_edited_by",
              "grant_id", "investigator_id", "organization_id", "project_id", "publication_id",
              "dandiset_id", "species_id", "manufacturer_id", "user_id"}

# table -> how a row finds its node. "resource_id": the spine node; "id": the row IS a spine row;
# a callable: a node minted from the row itself. Tables absent from the graph have no entry.
NODE_OF = {
    "resources": lambda r: BID[r["id"]],
    "grant_investigators": lambda r: BID["role/" + r["id"]],
}
TABLES = ["resources", "grants", "projects", "grant_investigators", "investigators_public", "organizations",
          "publications", "dandisets", "software_tools", "funding_opportunities", "announcements",
          "public_jobs", "species", "device_models", "device_categories", "device_manufacturers",
          "investigator_organizations", "project_publications", "grant_dandisets", "resource_links"]
# table -> the one triple a row of a link table stands for. One line per link table that names its
# two ends by resources.id; the older join tables name them by detail-table ids, and are not here yet.
LINKS = {
    "resource_links": lambda r: (BID[r["subject_id"]], BBQS[r["predicate"]], BID[r["object_id"]]),
}
# Tables whose rows a curator can hide (`hidden`, with a reason): a hidden row is left out of the site
# and the graph on purpose, so it is counted as hidden, not as a row whose cells the graph dropped.
HIDEABLE = {"dandisets"}
# (table, column) -> (the predicate the exporter links the value by, the forms it tries). DANDI writes
# a species as "<scientific name> - <common name>" ("Mus musculus - House mouse"), no species row's
# name as a whole, so the exporter tries the whole value and then each half, without regard to case.
# The cell is carried when a node linked by that predicate answers to one of those forms.
RESOLVED_FORMS = {
    ("dandisets", "species"): (BBQS.dataset_species,
                               lambda v: [v] + [half.strip() for half in v.split(" - ") if half.strip()]),
}
# (table, column) -> (the link the exporter writes for a value that resolves, the text slot it keeps a
# value in that does not). Only those two count. The default check accepts a value on any predicate, so
# it would count a secondary species exported as a studies_species link as carried, although that link
# makes it a species the project studies, which the species page lists (#595).
LINK_OR_TEXT = {
    ("projects", "secondary_species"): (BBQS.secondary_species, BBQS.secondary_species_unresolved),
}


def cell_values(v):
    """The value(s) a cell contributes, normalised for comparison."""
    if v is None or v == "" or v == [] or v == {}:
        return []
    if isinstance(v, list):
        return [x for item in v for x in cell_values(item)]
    if isinstance(v, dict):
        return [json.dumps(v, sort_keys=True)]
    if isinstance(v, bool):
        return ["true" if v else "false"]
    if isinstance(v, float) and v.is_integer():
        return [str(int(v)), str(v)]
    return [str(v).strip()]


def node_values(g: Graph, node) -> set[str]:
    out = set()
    for p, o in g.predicate_objects(node):
        if p == RDF.type:
            continue
        if isinstance(o, Literal):
            py = o.toPython()
            out.update(cell_values(py if not isinstance(py, (Literal,)) else str(o)))
            out.add(str(o).strip())
        elif isinstance(o, URIRef):
            out.add(str(o))
            if str(o).startswith("https://orcid.org/"):
                out.add(str(o).removeprefix("https://orcid.org/"))
            # A cell the exporter turned into a link (working_groups -> member_of_group, study_species
            # -> studies_species) is carried when the linked node answers to the value: its name, or
            # for a species its common name or an alias, the forms the exporter resolves through.
            for p2 in (BBQS.name, BBQS.common_name, BBQS.aliases):
                out.update(str(n).strip() for n in g.objects(o, p2))
    return out


class RoundTrip:
    def __init__(self, data_file=None):
        self.data_file = Path(data_file) if data_file else BBQSKnowledgeGraph.DEFAULT_EXPORT_PATH
        self.g = Graph().parse(str(self.data_file), format="turtle")
        self.kg = BBQSKnowledgeGraph()
        self.nodes = set(self.g.subjects(RDF.type, None))

    def node_for(self, table, row):
        if table in NODE_OF:
            return NODE_OF[table](row)
        if row.get("resource_id"):
            return BID[row["resource_id"]]
        return None

    def table(self, name) -> dict:
        try:
            rows = self.kg.fetch(name)
        except Exception as e:                                     # hidden or missing: not a verdict
            return {"table": name, "readable": False, "error": str(e)[:120]}
        if not rows:
            return {"table": name, "readable": True, "rows": 0, "note": "no rows visible to this key"}
        if name in LINKS:
            links = [LINKS[name](r) for r in rows]
            carried = sum(1 for t in links if t in self.g)
            return {"table": name, "readable": True, "rows": len(rows), "links": len(links), "carried": carried,
                    "pct": round(100 * carried / len(links), 1),
                    "examples": [str(r)[:120] for r, t in zip(rows, links) if t not in self.g][:2]}
        cols = defaultdict(lambda: {"cells": 0, "carried": 0, "examples": []})
        noded = hidden = 0
        for r in rows:
            if name in HIDEABLE and r.get("hidden") is True:
                hidden += 1
                continue
            n = self.node_for(name, r)
            has = n is not None and n in self.nodes
            noded += has
            have = node_values(self.g, n) if has else set()
            if has and name == "resources":                    # carried as rdf:type, not as a literal
                have.add(r["resource_type"]) if (n, RDF.type, BBQS[TYPE_CLASS.get(r["resource_type"], "")]) in self.g else None
            for c, v in r.items():
                if c in STRUCTURAL:
                    continue
                vals = cell_values(v)
                if not vals:
                    continue
                col = cols[c]
                col["cells"] += 1
                if (name, c) in RESOLVED_FORMS and has:
                    pred, forms = RESOLVED_FORMS[(name, c)]
                    answers = {str(label).strip().casefold() for o in self.g.objects(n, pred)
                               for p2 in (BBQS.name, BBQS.common_name, BBQS.aliases) for label in self.g.objects(o, p2)}
                    is_carried = all(any(f.casefold() in answers for f in forms(x)) for x in vals)
                elif (name, c) in LINK_OR_TEXT and has:
                    link, text_slot = LINK_OR_TEXT[(name, c)]
                    answers = {str(label).strip().casefold() for o in self.g.objects(n, link)
                               for p2 in (BBQS.name, BBQS.common_name, BBQS.aliases) for label in self.g.objects(o, p2)}
                    answers |= {str(o).strip().casefold() for o in self.g.objects(n, text_slot)}
                    is_carried = all(x.casefold() in answers for x in vals)
                else:
                    is_carried = has and all(x in have for x in vals)
                if is_carried:
                    col["carried"] += 1
                elif len(col["examples"]) < 2:
                    col["examples"].append(str(v)[:80])
        columns = {c: {"cells": d["cells"], "carried": d["carried"],
                       "pct": round(100 * d["carried"] / d["cells"], 1), "examples": d["examples"]}
                   for c, d in sorted(cols.items())}
        cells = sum(d["cells"] for d in columns.values())
        carried = sum(d["carried"] for d in columns.values())
        return {"table": name, "readable": True, "rows": len(rows), **({"hidden": hidden} if name in HIDEABLE else {}),
                "noded": noded, "cells": cells, "carried": carried, "pct": round(100 * carried / cells, 1) if cells else None,
                "columns": columns}

    def report(self) -> dict:
        tables = [self.table(t) for t in TABLES]
        cell_tables = [t for t in tables if "links" not in t]
        cells = sum(t.get("cells", 0) for t in cell_tables)
        carried = sum(t.get("carried", 0) for t in cell_tables)
        links = sum(t.get("links", 0) for t in tables)
        links_carried = sum(t.get("carried", 0) for t in tables if "links" in t)
        return {"data_file": self.data_file.name, "cells": cells, "carried": carried,
                "pct": round(100 * carried / cells, 1) if cells else None,
                "links": links, "links_carried": links_carried, "tables": tables}


def full_main(data_file, json_path):
    """--full: every non-null cell of every in-graph table (kg/table_map.yaml) against the full export."""
    import full_export
    data_file = data_file or full_export.OUT
    json_path = json_path or full_export.FULL / "roundtrip.full.json"
    if full_export.FULL.resolve() not in json_path.resolve().parents:
        raise SystemExit(f"a full-access report stays under {full_export.FULL} (git-ignored), not {json_path}")
    m = full_export.Manifest()
    prov = [t for t in m.provenance if (full_export.ROWS / f"{t}.jsonl").exists()] if full_export.PROV_OUT.exists() else []
    g = full_export.read_nt(data_file, *([full_export.PROV_OUT] if prov else []))
    rep = {"graph": full_export.measure(g, m)}
    if prov:   # its form is #522 OQ1: counted apart, so either answer leaves the graph's number alone
        rep["provenance"] = full_export.measure(g, m, tables=prov)
    json_path.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    for part, r in rep.items():
        label = "in-graph tables" if part == "graph" else "provenance, form pending (#522 OQ1), not in the graph's count"
        click.echo(f"\n{label}: {r['carried']:,} of {r['cells']:,} non-null cells carried ({r['pct']}%)")
        for name, t in r["tables"].items():
            short = [f"{c} {d['carried']}/{d['cells']}" for c, d in t["columns"].items() if d["carried"] < d["cells"]]
            click.echo(f"{name:30} rows {t['rows']:>6}  noded {t['noded']:>6}  cells {t['carried']:>7}/{t['cells']:<7} "
                       f"{str(t['pct']) + '%':>6}  short: {', '.join(short) if short else '-'}")


@click.command()
@click.argument("data_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=False)
@click.option("--json", "json_path", type=click.Path(dir_okay=False, path_type=Path), default=None,
              help="default: export/roundtrip.json; with --full, export/full/roundtrip.full.json")
@click.option("--full", is_flag=True, help="measure the full-access export (kg/full_export.py) instead of anon")
def main(data_file, json_path, full):
    """Measure how much of the database DATA_FILE carries, cell by cell."""
    if full:
        return full_main(data_file, json_path)
    json_path = json_path or HERE / "export" / "roundtrip.json"
    rep = RoundTrip(data_file).report()
    json_path.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    click.echo(f"overall: {rep['carried']:,} of {rep['cells']:,} fact cells carried ({rep['pct']}%); "
               f"{rep['links_carried']:,} of {rep['links']:,} link-table rows carried as links\n")
    for t in rep["tables"]:
        if not t.get("readable"):
            click.echo(f"{t['table']:28} not readable with this key")
            continue
        if not t.get("rows"):
            click.echo(f"{t['table']:28} 0 rows visible")
            continue
        if "links" in t:
            click.echo(f"{t['table']:28} rows {t['rows']:>4}  links {t['carried']:>5}/{t['links']:<5} "
                       f"{str(t['pct']) + '%':>6}  carried as links")
            continue
        dropped = [c for c, d in t["columns"].items() if d["pct"] < 100]
        hid = f"  hidden {t['hidden']:>3}" if t.get("hidden") else ""
        click.echo(f"{t['table']:28} rows {t['rows']:>4}{hid}  noded {t['noded']:>4}  cells {t['carried']:>5}/{t['cells']:<5} "
                   f"{str(t['pct']) + '%':>6}  dropped/partial: {', '.join(dropped) if dropped else '-'}")


if __name__ == "__main__":
    main()
