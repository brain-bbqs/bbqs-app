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
# (table, column) -> why its cells are no fact about the entity: bookkeeping a table keeps for itself
# (#576). Scoped to the table, unlike STRUCTURAL, whose names kg/sync.py also reads as "names another
# row" and "always fingerprinted": these must be neither. A column not listed is a fact by default.
NOT_FACTS = {
    ("resources", "metadata"): "an import blob: where the row came from, copies of detail-table columns",
    ("species", "metadata"): "an import blob (one key, grants)",
    ("projects", "metadata_completeness"): "a stored questionnaire-completeness score, stale (questionnaire_status computes it live)",
    ("investigators_public", "onboarded"): "the onboarding workflow's status flag",
    ("device_models", "first_seen_at"): "when the device sweep first saw the model",
    ("device_models", "last_verified_at"): "when the device sweep last checked the model",
    ("dandisets", "hidden"): "the curator's hide flag: a hidden row is counted as hidden, not by its cells",
    ("dandisets", "instance"): "the DANDI instance the sync read from",
    ("dandisets", "api_url"): "a URL derived from the dandiset id",
    ("dandisets", "neurosift_url"): "a URL derived from the dandiset id",
    ("dandisets", "last_synced_at"): "when the DANDI sync last ran",
    ("announcements", "is_external_link"): "how the site renders the link",
    ("announcements", "link_text"): "the label the site shows on the link",
    ("grant_dandisets", "match_source"): "how the matcher found the link",
    ("grant_dandisets", "matched_award"): "the award number the matcher went by",
}

# table -> how a row finds its node. "resource_id": the spine node; "id": the row IS a spine row;
# a callable: a node minted from the row itself. Tables absent from the graph have no entry.
NODE_OF = {
    "resources": lambda r: BID[r["id"]],
    "grant_investigators": lambda r: BID["role/" + r["id"]],
}
TABLES = ["resources", "grants", "projects", "grant_investigators", "investigators_public", "organizations",
          "publications", "dandisets", "software_tools", "funding_opportunities", "announcements",
          "public_jobs", "species", "device_models", "device_categories", "device_manufacturers",
          "investigator_organizations", "project_publications", "grant_dandisets", "resource_links",
          "public_job_posters"]
# table -> the one triple a row of a link table stands for. One line per link table that names its
# two ends by resources.id; the older join tables name them by detail-table ids, and are not here yet.
# resource_links names its slot in a column (predicate); public_job_posters has one slot, posted_by.
LINKS = {
    "resource_links": lambda r: (BID[r["subject_id"]], BBQS[r["predicate"]], BID[r["object_id"]]),
    "public_job_posters": lambda r: (BID[r["job_resource_id"]], BBQS.posted_by, BID[r["poster_resource_id"]]),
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

# (table, column) -> the predicate the exporter links each item of the cell by, as the item's ORCID IRI.
# publications.author_orcids holds {name, orcid} objects; the exporter writes each ORCID as a link and
# the names once, in `authors`. The cell is carried when every item's ORCID IRI is linked from the
# node; an item with no ORCID has nothing to be linked by, so its cell is not carried.
RESOLVED_ORCIDS = {
    ("publications", "author_orcids"): BBQS.author_orcids,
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


def node_slots(g: Graph, node) -> dict[str, set]:
    """Each value the node answers to, with the predicates that carry it."""
    out = {}
    for p, o in g.predicate_objects(node):
        if p == RDF.type:
            continue
        values = []
        if isinstance(o, Literal):
            py = o.toPython()
            values = cell_values(py if not isinstance(py, (Literal,)) else str(o)) + [str(o).strip()]
        elif isinstance(o, URIRef):
            values = [str(o)]
            if str(o).startswith("https://orcid.org/"):
                values.append(str(o).removeprefix("https://orcid.org/"))
            # species.ncbi_taxon_id holds "NCBITaxon:<id>"; the exporter writes it as the OBO IRI (#593).
            if str(o).startswith(BBQSKnowledgeGraph.NCBI_TAXON_IRI):
                values.append("NCBITaxon:" + str(o).removeprefix(BBQSKnowledgeGraph.NCBI_TAXON_IRI))
            # A cell the exporter turned into a link (working_groups -> member_of_group, study_species
            # -> studies_species) is carried when the linked node answers to the value: its name, or
            # for a species its common name or an alias, the forms the exporter resolves through.
            for p2 in (BBQS.name, BBQS.common_name, BBQS.aliases):
                values += [str(n).strip() for n in g.objects(o, p2)]
        for v in values:
            out.setdefault(v, set()).add(p)
    return out


def node_values(g: Graph, node) -> set[str]:
    return set(node_slots(g, node))


class RoundTrip:
    def __init__(self, data_file=None, graph=None, kg=None):
        """`graph` and `kg`: a graph already parsed and a reader already built, for a caller that
        holds them (kg/sync.py judges two graphs against one read of the database)."""
        self.data_file = Path(data_file) if data_file else BBQSKnowledgeGraph.DEFAULT_EXPORT_PATH
        self.g = Graph().parse(str(self.data_file), format="turtle") if graph is None else graph
        self.kg = kg or BBQSKnowledgeGraph()
        self.nodes = set(self.g.subjects(RDF.type, None))

    def node_for(self, table, row):
        if table in NODE_OF:
            return NODE_OF[table](row)
        if row.get("resource_id"):
            return BID[row["resource_id"]]
        return None

    def checked(self, name, rows):
        """Each row of a table that is not in LINKS, judged: (row, node, has, hidden, cells). `has`:
        the row's node is in the export. `cells`: (column, value, carried, slots) for each fact cell,
        `slots` being the predicates that carry any of its values (rdf:type for
        resources.resource_type). A hidden row gives hidden=True and no cells."""
        for r in rows:
            if name in HIDEABLE and r.get("hidden") is True:
                yield r, None, False, True, []
                continue
            n = self.node_for(name, r)
            has = n is not None and n in self.nodes
            have = node_slots(self.g, n) if has else {}
            if has and name == "resources" and (n, RDF.type, BBQS[TYPE_CLASS.get(r["resource_type"], "")]) in self.g:
                have.setdefault(r["resource_type"], set()).add(RDF.type)   # carried as rdf:type, not as a literal
            cells = []
            for c, v in r.items():
                if c in STRUCTURAL or (name, c) in NOT_FACTS:
                    continue
                vals = cell_values(v)
                if not vals:
                    continue
                if (name, c) in RESOLVED_FORMS and has:
                    pred, forms = RESOLVED_FORMS[(name, c)]
                    answers = {str(label).strip().casefold() for o in self.g.objects(n, pred)
                               for p2 in (BBQS.name, BBQS.common_name, BBQS.aliases) for label in self.g.objects(o, p2)}
                    found = [any(f.casefold() in answers for f in forms(x)) for x in vals]
                    cells.append((c, v, all(found), {pred} if any(found) else set()))
                elif (name, c) in RESOLVED_ORCIDS and has:
                    pred = RESOLVED_ORCIDS[(name, c)]
                    linked = set(self.g.objects(n, pred))
                    items = v if isinstance(v, list) else [v]
                    found = [BBQSKnowledgeGraph.orcid_iri(x) in linked for x in items if x not in (None, "", {})]
                    cells.append((c, v, all(found), {pred} if any(found) else set()))
                else:
                    cells.append((c, v, has and all(x in have for x in vals),
                                  set().union(*(have.get(x, ()) for x in vals))))
            yield r, n, has, False, cells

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
        for _row, _node, has, is_hidden, cells in self.checked(name, rows):
            hidden += is_hidden
            noded += has
            for c, v, is_carried, _slots in cells:
                col = cols[c]
                col["cells"] += 1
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


@click.command()
@click.argument("data_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=False)
@click.option("--json", "json_path", type=click.Path(dir_okay=False, path_type=Path),
              default=HERE / "export" / "roundtrip.json", show_default=True)
def main(data_file, json_path):
    """Measure how much of the database DATA_FILE carries, cell by cell."""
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
