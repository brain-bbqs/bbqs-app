#!/usr/bin/env python3
"""KG -> DB (#522 phase 3): rebuild every in-graph table from the full export and diff it with production.

    python kg/rebuild.py                    # graph -> rows, diffed with a fresh read-only read of production
    python kg/rebuild.py --against dump     # ... with the rows the export was built from (offline)
    python kg/rebuild.py --sql OUT.sql      # also write an empty copy of the schema plus the rebuilt rows
    python kg/rebuild.py --load DSN         # load OUT.sql into an empty Postgres with psql, diff it too

The rebuild reads the graph through kg/table_map.yaml only: a row is every node whose IRI fits its
table's template, its key comes from the IRI, each column from its slot, a foreign key from the row
its link reaches. Column types come from the schema (the live catalog), not from the graph.
The out-of-graph tables are restored from backups, not from the graph (#522).
"""
import json
import re
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote

import click

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import full_export as fx  # noqa: E402

INT = {"integer", "bigint", "smallint"}
NUM = {"numeric", "double precision", "real"}


def typed(lex: str, pgtype: str):
    t = fx.base_type(pgtype)
    if t in INT:
        return int(lex)
    if t in NUM:
        return Decimal(lex)
    if t == "boolean":
        return lex == "true"
    if t in ("jsonb", "json"):
        return json.loads(lex, parse_float=Decimal)
    return lex


def template_parts(node: str) -> list:
    return [("key", p[1:-1]) if p.startswith("{") else ("lit", p) for p in node.split("/")]


def rebuild(g: dict, manifest: fx.Manifest, cat: dict) -> tuple[dict, dict]:
    """(rows per table, problems per table) rebuilt from graph g (full_export.read_nt)."""
    types = fx.column_types(cat)
    order = {}
    for c in sorted(cat["columns"], key=lambda c: (c["rel"], c["pos"])):
        order.setdefault(c["rel"], []).append(c["col"])
    shapes = {t: template_parts(spec["node"]) for t, spec in manifest.mapped.items()}
    found = {t: [] for t in shapes}
    for s in g:
        if not s.startswith(fx.BID):
            continue
        segs = s[len(fx.BID):].split("/")
        for t, parts in shapes.items():
            if len(parts) == len(segs) and all(k == "key" or v == x for (k, v), x in zip(parts, segs)):
                found[t].append(s)
    props = {}

    def p(n):
        if n not in props:
            d = {}
            for pred, o in g.get(n, ()):
                d.setdefault(pred, []).append(o)
            props[n] = d
        return props[n]

    rows, problems, refs = {}, {}, []
    for t, spec in manifest.mapped.items():
        cols = [c for c in order.get(t, []) if c in spec["columns"]]
        out, bad = [], []
        for n in found[t]:
            segs = n[len(fx.BID):].split("/")
            keys = {v: unquote(x) for (k, v), x in zip(shapes[t], segs) if k == "key"}
            own = p(n)
            rec = own.get(fx.BBQS + "record_of")
            ent = rec[0][1] if rec else n
            arrays = {}
            for o in own.get(fx.BBQS + "array_order", ()):
                arrays.update(json.loads(o[1], parse_float=Decimal))
            row = {}
            for col in cols:
                c = spec["columns"][col]
                slot, pgtype = c["slot"], types[(t, col)]
                if slot == "@id":
                    row[col] = typed(keys[col], pgtype)
                    continue
                if slot == "@of":
                    row[col] = ent[len(fx.BID):] if rec else None
                    continue
                if slot in ("@from", "@to"):
                    end = "link_from" if slot == "@from" else "link_to"
                    got = own.get(fx.BBQS + end) or own.get(fx.BBQS + end + "_id") or []
                    objs = got
                else:
                    where = own if (spec["graph"] != "attributes" or c.get("at") == "record") else p(ent)
                    objs = where.get(fx.BBQS + slot, [])
                if pgtype.endswith("[]"):
                    vals = [typed(o[1], pgtype) for o in objs if o[0] == "lit"]
                    if col in arrays:
                        want = arrays[col]
                        if sorted(map(str, (x for x in want if x is not None))) != sorted(map(str, vals)):
                            bad.append(f"{col}: array_order disagrees with its elements")
                        row[col] = [typed(str(x), pgtype) if x is not None and not isinstance(x, (dict, list)) else x
                                    for x in want]
                    elif len(vals) == 1:
                        row[col] = vals
                    elif vals:
                        bad.append(f"{col}: {len(vals)} elements and no order")
                        row[col] = sorted(vals, key=str)
                    else:
                        row[col] = None
                    continue
                if len(objs) > 1:
                    bad.append(f"{col}: {len(objs)} values for one cell")
                if not objs:
                    row[col] = None
                elif objs[0][0] == "lit":
                    row[col] = typed(objs[0][1], pgtype)
                else:
                    row[col] = None
                    refs.append((t, len(out), col, c.get("ref"), objs[0][1]))
            out.append(row)
        rows[t], problems[t] = out, bad

    # A link names a node; the cell is the referenced row's column. The referenced row may itself be
    # reached through its entity (an attributes row) or its own node.
    node_of = {}
    for t in rows:
        for i, n in enumerate(found[t]):
            node_of.setdefault((t, n), i)
            rec = p(n).get(fx.BBQS + "record_of")
            if rec:
                node_of.setdefault((t, rec[0][1]), i)
    for t, i, col, ref, iri in refs:
        if not ref:
            problems[t].append(f"{col}: a link but no ref")
            continue
        rt, rc = ref.rsplit(".", 1)
        j = node_of.get((rt, iri))
        if j is None:
            problems[t].append(f"{col}: links to {iri}, which is no {rt} row")
            continue
        rows[t][i][col] = rows[rt][j][rc]
    return rows, problems


def key_of(table, row, manifest, cat):
    pk = {r["name"]: r["pk"] for r in cat["relations"]}.get(table) or manifest.key_columns(table)
    return tuple(fx.json_text(row.get(k)) for k in pk)


def diff(rebuilt: dict, prod: dict, manifest, cat, tables) -> dict:
    """Per table: rows in production, rebuilt, identical, missing, extra, and which columns differ."""
    order = {}
    for c in sorted(cat["columns"], key=lambda c: (c["rel"], c["pos"])):
        order.setdefault(c["rel"], []).append(c["col"])
    out = {}
    for t in tables:
        cols = order.get(t, [])
        canon = lambda r: fx.json_text({c: r.get(c) for c in cols})   # noqa: E731
        a = {key_of(t, r, manifest, cat): r for r in prod.get(t, [])}
        b = {key_of(t, r, manifest, cat): r for r in rebuilt.get(t, [])}
        same = sum(1 for k in a if k in b and canon(a[k]) == canon(b[k]))
        differ = {}
        for k in a:
            if k in b and canon(a[k]) != canon(b[k]):
                for c in cols:
                    if fx.json_text(a[k].get(c)) != fx.json_text(b[k].get(c)):
                        differ[c] = differ.get(c, 0) + 1
        out[t] = {"production": len(a), "rebuilt": len(b), "identical": same,
                  "missing": sum(1 for k in a if k not in b), "extra": sum(1 for k in b if k not in a),
                  "columns_differ": differ}
    return out


def production_rows(manifest, cat, tables) -> dict:
    import prod_read
    pk = {r["name"]: r["pk"] for r in cat["relations"]}
    return {t: [prod_read.parse_row(x) for x in prod_read.table_rows_text(t, pk.get(t) or manifest.key_columns(t), page=5000)]
            for t in tables}


def enum_types() -> dict:
    import prod_read
    return {r["name"]: r["labels"] for r in prod_read.query(
        "select t.typname as name, json_agg(e.enumlabel order by e.enumsortorder) as labels from pg_type t "
        "join pg_namespace n on n.oid = t.typnamespace and n.nspname = 'public' join pg_enum e on e.enumtypid = t.oid "
        "group by 1")}


def schema_sql(manifest, cat, enums: dict, tables) -> str:
    """An empty copy of the in-graph part of schema public: types, columns, NOT NULL, primary keys.
    A view in the graph (field_provenance_current) becomes a table here: in a real restore it is
    recomputed from field_provenance, which comes back from backups."""
    pk = {r["name"]: r["pk"] for r in cat["relations"]}
    out = ["create schema if not exists public;"]
    used = {fx.base_type(c["type"]) for c in cat["columns"] if c["rel"] in tables}
    for name, labels in sorted(enums.items()):
        if name in used:
            out.append(f"create type public.{name} as enum ({', '.join(fx.json_text(x).replace(chr(34), chr(39)) for x in labels)});")
    for t in tables:
        cols = sorted((c for c in cat["columns"] if c["rel"] == t), key=lambda c: c["pos"])
        body = [f'  "{c["col"]}" {c["type"]}{" not null" if c["notnull"] else ""}' for c in cols]
        if pk.get(t):
            body.append("  primary key (" + ", ".join(f'"{k}"' for k in pk[t]) + ")")
        out.append(f'create table public."{t}" (\n' + ",\n".join(body) + "\n);")
    return "\n".join(out) + "\n"


def data_sql(rows: dict) -> str:
    """Rows back through jsonb_populate_recordset, the inverse of the to_jsonb they were read with.
    session_replication_role = replica keeps triggers (updated_at, audit) from rewriting them."""
    out = ["set session_replication_role = replica;"]
    for t, rs in rows.items():
        if not rs:
            continue
        payload = "[" + ",".join(fx.json_text(r) for r in rs) + "]"
        tag = "kg"
        while f"${tag}$" in payload:
            tag += "x"
        out.append(f'insert into public."{t}" select * from jsonb_populate_recordset(null::public."{t}", '
                   f"${tag}${payload}${tag}$::jsonb);")
    return "\n".join(out) + "\n"


def load_and_read(dsn: str, sql_path: Path, manifest, cat, tables) -> dict:
    psql = shutil.which("psql")
    if not psql:
        raise SystemExit("psql is not on PATH: --load needs a Postgres client and an empty database")
    subprocess.run([psql, dsn, "-v", "ON_ERROR_STOP=1", "-q", "-f", str(sql_path)], check=True)
    pk = {r["name"]: r["pk"] for r in cat["relations"]}
    out = {}
    for t in tables:
        keys = ", ".join(f'"{k}"' for k in (pk.get(t) or manifest.key_columns(t)))
        res = subprocess.run([psql, dsn, "-At", "-c", f'select to_jsonb(t)::text from public."{t}" t order by {keys}'],
                             check=True, capture_output=True, text=True, encoding="utf-8")
        out[t] = [json.loads(x, parse_float=Decimal) for x in res.stdout.splitlines() if x]
    return out


def show(title, d):
    click.echo(title)
    total = sum(x["production"] for x in d.values())
    same = sum(x["identical"] for x in d.values())
    ok = [t for t, x in d.items() if x["identical"] == x["production"] == x["rebuilt"]]
    click.echo(f"  {same:,} of {total:,} rows identical; {len(ok)} of {len(d)} tables rebuild exactly")
    for t, x in d.items():
        if t not in ok:
            click.echo(f"  {t:30} production {x['production']:>6}  rebuilt {x['rebuilt']:>6}  identical {x['identical']:>6}  "
                       f"missing {x['missing']}  extra {x['extra']}  differ: {x['columns_differ'] or '-'}")


@click.command()
@click.argument("data_file", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=False)
@click.option("--against", type=click.Choice(["production", "dump"]), default="production", show_default=True)
@click.option("--sql", "sql_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--load", "dsn", default=None, help="an EMPTY Postgres to load --sql into (never production)")
def main(data_file, against, sql_path, dsn):
    """Rebuild the in-graph tables from the full export and diff them with production."""
    m = fx.Manifest()
    cat = fx.load_catalog() if against == "dump" else __import__("table_map").catalog()
    files = [data_file or fx.OUT] + ([fx.PROV_OUT] if not data_file and fx.PROV_OUT.exists() else [])
    g = fx.read_nt(*files)
    rebuilt, problems = rebuild(g, m, cat)
    for t, bad in problems.items():
        for b in sorted(set(bad))[:5]:
            click.echo(f"  ! {t}: {b} ({bad.count(b)}x)")
    groups = {"graph": list(m.in_graph),
              "provenance": [t for t in m.provenance if (fx.ROWS / f"{t}.jsonl").exists() and len(files) > 1]}
    every = groups["graph"] + groups["provenance"]
    prod = {t: fx.load_rows(t) for t in every} if against == "dump" else production_rows(m, cat, every)
    report = {"against": against}
    for name, tables in groups.items():
        if tables:
            report[name] = diff(rebuilt, prod, m, cat, tables)
            show(f"{name}: graph -> rows, against {against}" + (" (form pending, #522 OQ1)" if name == "provenance" else "") + ":",
                 report[name])
    if sql_path or dsn:
        sql_path = sql_path or fx.FULL / "rebuild.sql"
        if fx.FULL.resolve() not in sql_path.resolve().parents:
            raise SystemExit(f"the rebuild SQL holds the full data: keep it under {fx.FULL}")
        sql_path.write_text(schema_sql(m, cat, enum_types(), every) + data_sql({t: rebuilt[t] for t in every}),
                            encoding="utf-8")
        click.echo(f"wrote {sql_path} (empty schema copy + rebuilt rows)")
    if dsn:
        if "vpexxhfpvghlejljwpvt" in dsn or "supabase.co" in dsn or "pooler.supabase" in dsn:
            raise SystemExit("--load is for an empty local copy, never the production project")
        report["postgres"] = diff(load_and_read(dsn, sql_path, m, cat, every), prod, m, cat, every)
        show("rows -> Postgres -> to_jsonb, against " + against + ":", report["postgres"])
    (fx.FULL / "rebuild.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    exact = all(x["identical"] == x["production"] == x["rebuilt"] for x in report["graph"].values())
    sys.exit(0 if exact else 1)


if __name__ == "__main__":
    main()
