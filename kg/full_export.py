#!/usr/bin/env python3
"""The full-access KG export (#522 phase 2): every non-null cell of every in-graph table, as N-Triples.

    python kg/full_export.py dump      # read every in-graph table from production (read-only, Supabase CLI)
    python kg/full_export.py export    # rows -> kg/export/full/bbqs.full.nt, driven by kg/table_map.yaml

Provenance (graph: provenance in the manifest; its form is #522 OQ1, still open) goes to its own file,
bbqs.provenance.nt, and is measured apart from the graph, so either answer applies without a remap.

Everything it writes stays under kg/export/full/, which is git-ignored; it holds members- and
curators-only data (emails, onboarding state, provenance) and is never committed or published
(tests/guards/kg-full-export-not-committed). kg/export/bbqs.ttl stays the public projection.

Shape, so kg/rebuild.py can invert it: an in-graph row is one node, bid:<node template>. A row of an
`attributes` table also adds its cells to its spine node (bid:<resource_id>), keeping bookkeeping and
cells that would collide with the spine's (`at: record`) on its own node, which points at the entity
with bbqs:record_of. A link row is an edge between the two nodes plus its own node (bbqs:link_from,
bbqs:link_to). A foreign key is a link to the referenced row's node. Arrays are one triple per element;
their order (and an empty array) is kept in one rdf:JSON bbqs:array_order literal on the row's node.
"""
import json
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

import click
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
FULL = HERE / "export" / "full"
ROWS = FULL / "rows"
OUT = FULL / "bbqs.full.nt"
PROV_OUT = FULL / "bbqs.provenance.nt"
MANIFEST = HERE / "table_map.yaml"

BBQS = "https://brain-bbqs.org/schema#"
BID = "https://brain-bbqs.org/id/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDF_JSON = "http://www.w3.org/1999/02/22-rdf-syntax-ns#JSON"
XSD = "http://www.w3.org/2001/XMLSchema#"
MARKER = BID + "export/full"
IN_GRAPH = ("class", "attributes", "link")

DATATYPE = {
    "integer": XSD + "integer", "bigint": XSD + "integer", "smallint": XSD + "integer",
    "numeric": XSD + "decimal", "double precision": XSD + "double", "real": XSD + "double",
    "boolean": XSD + "boolean", "date": XSD + "date", "timestamp with time zone": XSD + "dateTime",
    "timestamp without time zone": XSD + "dateTime", "jsonb": RDF_JSON, "json": RDF_JSON,
}


def base_type(t: str) -> str:
    t = t.removesuffix("[]")
    return "numeric" if t.startswith("numeric") else t


def json_text(v) -> str:
    """JSON with Decimal written as its exact digits (json.dumps would refuse or round it)."""
    if isinstance(v, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + json_text(x) for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ",".join(json_text(x) for x in v) + "]"
    if isinstance(v, bool) or v is None:
        return json.dumps(v)
    if isinstance(v, (int, Decimal)):
        return str(v)
    return json.dumps(v, ensure_ascii=False)


def lexical(v, pgtype: str) -> tuple[str, str | None]:
    t = base_type(pgtype)
    if t in ("jsonb", "json"):
        return json_text(v), RDF_JSON
    if isinstance(v, bool):
        return ("true" if v else "false"), DATATYPE.get(t)
    return str(v), DATATYPE.get(t)


def nt_literal(lex: str, dt: str | None) -> str:
    esc = lex.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{esc}"' + (f"^^<{dt}>" if dt else "")


def iri_key(v) -> str:
    return quote(str(v), safe="")


class Manifest:
    def __init__(self, path: Path = MANIFEST, doc: dict | None = None):
        doc = doc if doc is not None else yaml.safe_load(path.read_text(encoding="utf-8"))
        self.rels = {**(doc.get("tables") or {}), **(doc.get("views") or {})}
        self.in_graph = {n: t for n, t in self.rels.items() if t.get("graph") in IN_GRAPH}
        self.provenance = {n: t for n, t in self.rels.items() if t.get("graph") == "provenance"}
        self.mapped = {**self.in_graph, **self.provenance}

    def key_columns(self, table) -> list[str]:
        import re
        return re.findall(r"\{(\w+)\}", self.mapped[table]["node"])

    def node_iri(self, table, row) -> str:
        spec = self.mapped[table]
        out = spec["node"]
        for k in self.key_columns(table):
            out = out.replace("{" + k + "}", iri_key(row[k]))
        return BID + out


def load_rows(table) -> list[dict]:
    path = ROWS / f"{table}.jsonl"
    if not path.exists():
        raise SystemExit(f"{path} is missing: run `python kg/full_export.py dump` first")
    return [json.loads(line, parse_float=Decimal) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_catalog() -> dict:
    return json.loads((FULL / "catalog.json").read_text(encoding="utf-8"))


def column_types(cat) -> dict:
    return {(c["rel"], c["col"]): c["type"] for c in cat["columns"]}


class Rows:
    """Every mapped row (provenance too, once dumped), its node, and what a foreign key to it links to."""

    def __init__(self, manifest: Manifest, rows: dict | None = None):
        self.m = manifest
        self.rows = rows if rows is not None else {
            t: load_rows(t) for t in manifest.mapped if t in manifest.in_graph or (ROWS / f"{t}.jsonl").exists()}
        spine = {r["id"] for r in self.rows.get("resources", [])}
        self.node, self.entity = {}, {}
        self.by_col = {}
        for t, rs in self.rows.items():
            spec = manifest.mapped[t]
            for i, r in enumerate(rs):
                n = manifest.node_iri(t, r)
                self.node[(t, i)] = n
                ent = n
                if spec["graph"] == "attributes" and r.get("resource_id") in spine:
                    ent = BID + r["resource_id"]
                self.entity[(t, i)] = ent

    def index(self, table, col):
        """value of table.col -> row index, for resolving a foreign key."""
        key = (table, col)
        if key not in self.by_col:
            self.by_col[key] = {str(r.get(col)): i for i, r in enumerate(self.rows.get(table, [])) if r.get(col) is not None}
        return self.by_col[key]

    def target(self, ref: str, value):
        """The node a foreign key value links to, or None when the referenced table is not in the graph."""
        table, col = ref.rsplit(".", 1)
        if "." in table or table not in self.rows:
            return None
        i = self.index(table, col).get(str(value))
        return None if i is None else self.entity[(table, i)]


def export(out: Path = OUT, manifest: Manifest | None = None, rows: dict | None = None, types: dict | None = None,
           tables: list | None = None) -> dict:
    """Write the rows of `tables` (default: the in-graph ones). Returns counts and what could not be a link."""
    m = manifest or Manifest()
    types = types or column_types(load_catalog())
    R = Rows(m, rows)
    from bbqs_kg import TYPE_CLASS

    lines, stats = [], {"rows": 0, "triples": 0, "dangling": []}
    lines.append("# BBQS full-access export (#522): members- and curators-only data. Never commit or publish it.")

    def add(s, p, o_nt):
        lines.append(f"<{s}> <{p}> {o_nt} .")

    add(MARKER, BBQS + "export_access", nt_literal("full", None))
    for t in tables if tables is not None else list(m.in_graph):
        spec = m.mapped[t]
        g = spec["graph"]
        cols = spec["columns"]
        link = spec.get("link") or {}
        for i, r in enumerate(R.rows[t]):
            stats["rows"] += 1
            node, ent = R.node[(t, i)], R.entity[(t, i)]
            if t == "resources":
                add(node, RDF_TYPE, f"<{BBQS}{TYPE_CLASS.get(r['resource_type'], 'Entity')}>")
            elif g == "attributes" and ent != node:
                add(node, RDF_TYPE, f"<{BBQS}Record>")
                add(node, BBQS + "record_of", f"<{ent}>")
            elif g == "link":
                add(node, RDF_TYPE, f"<{BBQS}Record>")
            else:
                add(node, RDF_TYPE, f"<{BBQS}{spec['class']}>")
            order = {}
            for col, c in cols.items():
                v = r.get(col)
                slot = c["slot"]
                if v is None or slot in ("@id", "@of"):
                    continue
                where = node if (g != "attributes" or c.get("at") == "record") else ent
                pgtype = types[(t, col)]
                if slot in ("@from", "@to"):
                    tgt = R.target(c["ref"], v)
                    if tgt is None:
                        stats["dangling"].append(f"{t}.{col}={v}")
                        add(node, BBQS + ("link_from_id" if slot == "@from" else "link_to_id"), nt_literal(*lexical(v, pgtype)))
                    else:
                        add(node, BBQS + ("link_from" if slot == "@from" else "link_to"), f"<{tgt}>")
                    continue
                if c.get("ref") and not isinstance(v, list):
                    tgt = R.target(c["ref"], v)
                    if tgt is not None:
                        add(where, BBQS + slot, f"<{tgt}>")
                        continue
                    if "." not in c["ref"].rsplit(".", 1)[0] and c["ref"].split(".")[0] in R.rows:
                        stats["dangling"].append(f"{t}.{col}={v}")
                if isinstance(v, list) and pgtype.endswith("[]"):
                    for x in v:
                        if x is not None:
                            add(where, BBQS + slot, nt_literal(*lexical(x, pgtype)))
                    if len(v) != 1 or v[0] is None:
                        order[col] = v
                    continue
                add(where, BBQS + slot, nt_literal(*lexical(v, pgtype)))
            if order:
                add(node, BBQS + "array_order", nt_literal(json_text(order), RDF_JSON))
            if g == "link":
                f, to = r.get(link["from"]), r.get(link["to"])
                fs, ts = R.target(cols[link["from"]]["ref"], f), R.target(cols[link["to"]]["ref"], to)
                slot = link["slot"]
                if slot.startswith("{"):
                    slot = r.get(slot.strip("{}"))
                when = link.get("when")
                if when and str(r.get(when.split("=")[0])) != when.split("=")[1]:
                    slot = None
                if fs and ts and slot:
                    add(fs, BBQS + slot, f"<{ts}>")
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = list(dict.fromkeys(lines))                 # one triple once: a graph is a set
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    stats["triples"] = len(lines) - 1
    return stats


_NT = None


def read_nt(*paths: Path) -> dict:
    """subject -> [(predicate, ("iri", iri) | ("lit", lexical, datatype))], for the N-Triples export() writes."""
    import re
    global _NT
    _NT = _NT or re.compile(r'^<([^>]*)> <([^>]*)> (?:<([^>]*)>|"((?:[^"\\]|\\.)*)"(?:\^\^<([^>]*)>)?) \.$')
    unesc = re.compile(r"\\(.)")
    table = {"n": "\n", "r": "\r", '"': '"', "\\": "\\"}
    g = {}
    for path in paths or (OUT,):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                m = _NT.match(line.rstrip("\n"))
                if not m:
                    raise ValueError(f"not N-Triples: {line[:120]!r}")
                s, p, iri, lex, dt = m.groups()
                o = ("iri", iri) if iri is not None else ("lit", unesc.sub(lambda x: table[x.group(1)], lex), dt)
                g.setdefault(s, []).append((p, o))
    return g


def segments(iri: str) -> list[str]:
    from urllib.parse import unquote
    return [unquote(x) for x in iri.removeprefix(BID).split("/")] if iri.startswith(BID) else []


def cell_text(v, pgtype: str) -> list[str]:
    """The literal lexical form(s) one cell becomes, element by element for an array."""
    if isinstance(v, list) and pgtype.endswith("[]"):
        return [lexical(x, pgtype)[0] for x in v if x is not None]
    return [lexical(v, pgtype)[0]]


def measure(g: dict, manifest: Manifest | None = None, rows: dict | None = None, cat: dict | None = None,
            tables: list | None = None) -> dict:
    """Per table and column: how many non-null cells are in the graph, found from the row's node alone.

    A cell is carried when its value is a literal on the row's node (or on its entity, for an attributes
    row), or is in that node's IRI (its key). A foreign-key cell may instead be reached over one link:
    in the linked node's IRI, in the IRI of a row node that is record_of it, or as a literal on it.
    An array cell needs every element, and its order when it has two or more (or none). This reads no
    slot names from the manifest: it only locates each row's node, so a slot it maps wrongly still shows."""
    m = manifest or Manifest()
    cat = cat or load_catalog()
    types = column_types(cat)
    R = Rows(m, rows)
    fk_cols = {(f["rel"].removeprefix("public."), c) for f in cat["fks"] for c in f["cols"]}
    records_of = {}
    for s, pos in g.items():
        for p, o in pos:
            if p == BBQS + "record_of":
                records_of.setdefault(o[1], []).append(s)

    def literals(n):
        out, order = set(), {}
        for p, o in g.get(n, ()):
            if o[0] == "lit":
                if p == BBQS + "array_order":
                    order.update(json.loads(o[1], parse_float=Decimal))
                else:
                    out.add(o[1])
        return out, order

    def linked(n):
        out = set()
        for p, o in g.get(n, ()):
            if o[0] == "iri" and p != RDF_TYPE:
                t = o[1]
                out.add(t)
                out.update(segments(t))
                for rec in records_of.get(t, ()):
                    out.update(segments(rec))
                out.update(literals(t)[0])
        return out

    report = {}
    for t in tables if tables is not None else list(m.in_graph):
        spec = m.mapped[t]
        cols = {}
        noded = 0
        for i, r in enumerate(R.rows[t]):
            node, ent = R.node[(t, i)], R.entity[(t, i)]
            has = node in g
            noded += has
            own, order = literals(node) if has else (set(), {})
            if ent != node:
                more, more_order = literals(ent)
                own |= more
                order = {**more_order, **order}
            keys = set(segments(node)) | (set(segments(ent)) if ent != node else set())
            far = None
            for col, v in r.items():
                if v is None or col not in spec["columns"]:
                    continue
                pgtype = types[(t, col)]
                c = cols.setdefault(col, [0, 0])
                c[0] += 1
                want = cell_text(v, pgtype)
                pool = own | keys
                if (t, col) in fk_cols:
                    far = far if far is not None else (linked(node) | (linked(ent) if ent != node else set()))
                    pool = pool | far
                ok = has and all(x in pool for x in want)
                if ok and isinstance(v, list) and pgtype.endswith("[]") and len(v) != 1:
                    ok = order.get(col) == v
                c[1] += ok
        columns = {col: {"cells": a, "carried": b, "pct": round(100 * b / a, 1)} for col, (a, b) in cols.items()}
        cells, carried = sum(a for a, _ in cols.values()), sum(b for _, b in cols.values())
        report[t] = {"rows": len(R.rows[t]), "noded": noded, "cells": cells, "carried": carried,
                     "pct": round(100 * carried / cells, 1) if cells else None, "columns": columns}
    cells = sum(x["cells"] for x in report.values())
    carried = sum(x["carried"] for x in report.values())
    return {"access": "full", "cells": cells, "carried": carried,
            "pct": round(100 * carried / cells, 2) if cells else None, "tables": report}


def dump(tables=None):
    import prod_read
    import table_map
    m = Manifest()
    ROWS.mkdir(parents=True, exist_ok=True)
    cat = table_map.catalog()
    (FULL / "catalog.json").write_text(json.dumps(cat, indent=0), encoding="utf-8")
    pk = {r["name"]: r["pk"] for r in cat["relations"]}
    for t in tables or m.mapped:
        keys = pk.get(t) or m.key_columns(t)
        rows = prod_read.table_rows_text(t, keys, page=5000)
        (ROWS / f"{t}.jsonl").write_text("".join(x + "\n" for x in rows), encoding="utf-8")
        click.echo(f"  {t}: {len(rows)} rows")


@click.group()
def cli():
    """Full-access KG export (never committed)."""


@cli.command("dump")
@click.argument("tables", nargs=-1)
def dump_cmd(tables):
    """Read the in-graph and provenance tables from production, read-only, into kg/export/full/rows/."""
    dump(list(tables) or None)


@cli.command("export")
@click.option("--out", type=click.Path(dir_okay=False, path_type=Path), default=OUT, show_default=True)
def export_cmd(out):
    """Turn the dumped rows into the full export."""
    if FULL.resolve() not in out.resolve().parents:
        raise SystemExit(f"the full export goes under {FULL}, which is git-ignored, not {out}")
    m = Manifest()
    prov = [t for t in m.provenance if (ROWS / f"{t}.jsonl").exists()]
    for path, tables in ((out, list(m.in_graph)), (out.with_name(PROV_OUT.name), prov)):
        if not tables:
            continue
        stats = export(path, m, tables=tables)
        click.echo(f"wrote {path}: {stats['rows']:,} rows, {stats['triples']:,} triples")
        if stats["dangling"]:
            click.echo(f"  {len(stats['dangling'])} foreign keys point at no row, written as literals: "
                       + ", ".join(stats["dangling"][:8]) + (" ..." if len(stats["dangling"]) > 8 else ""))


if __name__ == "__main__":
    cli()
