#!/usr/bin/env python3
"""kg/table_map.yaml: every table and view in schema public, and where each sits in the graph (#522).

    python kg/table_map.py check      # manifest vs the live catalog (read-only); exit 1 on drift
    python kg/table_map.py refresh    # rewrite each column's visibility (and new columns) from live state

Visibility is derived, never typed in: a column is `public` when anon holds SELECT on it and an RLS
policy lets anon read every row (`USING (true)`); `members` when the same holds for `authenticated`;
otherwise `curators`. A view's column counts for the base column of the same name it reads, so
investigators.name is public through investigators_public. `refresh` keeps every hand-made field
(graph, class, node, slot, reason) and only rewrites `vis`, `rows` and `ref`. A column whose migration
is not applied yet stays listed with `pending: <migration>` until refresh sees it live.
"""
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "table_map.yaml"
LINKML = HERE / "bbqs.linkml.yaml"
TIERS = ("public", "members", "curators")
GRAPH_KINDS = ("class", "attributes", "link", "provenance", "out")
MAPPED = ("class", "attributes", "link", "provenance")

CATALOG_SQL = {
    "relations": """
select c.relname as name, case when c.relkind in ('v','m') then 'view' else 'table' end as kind,
       c.relrowsecurity as rls,
       coalesce((select bool_or(o = 'security_invoker=true' or o = 'security_invoker=on')
                 from unnest(c.reloptions) o), false) as security_invoker,
       (select coalesce(json_agg(json_build_object('cmd', p.polcmd, 'permissive', p.polpermissive,
                 'roles', (select coalesce(json_agg(case when r = 0 then 'public' else pg_get_userbyid(r) end), '[]')
                           from unnest(p.polroles) r),
                 'using', pg_get_expr(p.polqual, p.polrelid))), '[]') from pg_policy p where p.polrelid = c.oid) as policies,
       (select json_agg(a.attname order by k.ord) from pg_index i, unnest(i.indkey) with ordinality k(attnum, ord),
               pg_attribute a where i.indrelid = c.oid and i.indisprimary and a.attrelid = c.oid and a.attnum = k.attnum) as pk
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relkind in ('r','p','v','m','f') order by 1""",
    "columns": """
select c.relname as rel, a.attnum as pos, a.attname as col, format_type(a.atttypid, a.atttypmod) as type,
       a.attnotnull as notnull,
       has_column_privilege('anon', c.oid, a.attnum, 'SELECT') as anon,
       has_column_privilege('authenticated', c.oid, a.attnum, 'SELECT') as auth
from pg_class c join pg_namespace n on n.oid = c.relnamespace
join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
where n.nspname = 'public' and c.relkind in ('r','p','v','m','f') order by 1, 2""",
    "fks": """
select c.conrelid::regclass::text as rel,
       (select json_agg(a.attname order by k.ord) from unnest(c.conkey) with ordinality k(n, ord)
          join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.n) as cols,
       c.confrelid::regclass::text as ref,
       (select json_agg(a.attname order by k.ord) from unnest(c.confkey) with ordinality k(n, ord)
          join pg_attribute a on a.attrelid = c.confrelid and a.attnum = k.n) as ref_cols
from pg_constraint c join pg_namespace n on n.oid = c.connamespace
where n.nspname = 'public' and c.contype = 'f' order by 1""",
    "viewcols": """
select view_name as view, table_name as base, column_name as col from information_schema.view_column_usage
where view_schema = 'public' and table_schema = 'public' order by 1, 2, 3""",
}


def catalog() -> dict:
    import prod_read
    return {k: prod_read.query(sql) for k, sql in CATALOG_SQL.items()}


COUNT_SQL = """select c.relname as name, (xpath('/row/n/text()', query_to_xml(format('select count(*) as n from public.%%I',
       c.relname), false, true, '')))[1]::text::bigint as n
from pg_class c join pg_namespace s on s.oid = c.relnamespace and s.nspname = 'public'
where c.relkind in ('r','p','v','m') %s"""


def row_counts() -> dict:
    """Rows each role actually sees: {rel: (total, anon, member)}. A member is a signed-in user with no
    role and no rows of their own (a random sub), so this is the floor of what members see."""
    import prod_read
    total = {r["name"]: r["n"] for r in prod_read.query(COUNT_SQL % "")}
    anon = {r["name"]: r["n"] for r in prod_read.query(
        COUNT_SQL % "and has_any_column_privilege('anon', c.oid, 'SELECT')", role="anon")}
    member = {r["name"]: r["n"] for r in prod_read.query(
        COUNT_SQL % "and has_any_column_privilege('authenticated', c.oid, 'SELECT')", role="authenticated",
        claims={"sub": "00000000-0000-4000-8000-000000000000", "role": "authenticated"})}
    return {n: (total[n], anon.get(n, 0), member.get(n, 0)) for n in total}


def row_tier_disagreements(row_tier: dict, counts: dict) -> list[str]:
    """Where the policy reading and what each role actually sees disagree (non-empty relations only)."""
    out = []
    for name, (total, anon, member) in sorted(counts.items()):
        tier = row_tier.get(name)
        if not total or tier is None:
            continue
        if (tier == "public") != (anon == total):
            out.append(f"{name}: rows {tier}, but anon sees {anon} of {total}")
        elif tier != "curators" and member != total:
            out.append(f"{name}: rows {tier}, but a member sees {member} of {total}")
        elif tier == "curators" and member == total:
            out.append(f"{name}: rows curators, but a member sees all {total}")
    return out


def _reads_all_rows(rel: dict, role: str) -> bool:
    if not rel["rls"]:
        return True
    return any(p["cmd"] in ("r", "*") and p["permissive"] and ({"public", role} & set(p["roles"]))
               and (p["using"] or "").strip() == "true" for p in rel["policies"])


def visibility(cat: dict) -> tuple[dict, dict]:
    """({(rel, col): tier}, {rel: row tier}) from grants and RLS, views folded onto their base columns."""
    rels = {r["name"]: r for r in cat["relations"]}
    reads = {}
    for v in cat["viewcols"]:
        reads.setdefault(v["view"], set()).add(v["base"])

    def rows_for(name, role, seen=()):
        r = rels[name]
        if r["kind"] == "table":
            return _reads_all_rows(r, role)
        if not r["security_invoker"]:
            return True                                    # runs as its owner: RLS of the base tables is bypassed
        return all(rows_for(b, role, seen + (name,)) for b in reads.get(name, ()) if b in rels and b not in seen)

    rank = {t: i for i, t in enumerate(TIERS)}
    col_tier, row_tier = {}, {}
    granted = {}
    for c in cat["columns"]:
        g = granted.setdefault(c["rel"], {"anon": False, "authenticated": False})
        g["anon"] |= c["anon"]
        g["authenticated"] |= c["auth"]
    for name in rels:
        g = granted.get(name, {})
        row_tier[name] = ("public" if g.get("anon") and rows_for(name, "anon") else
                          "members" if g.get("authenticated") and rows_for(name, "authenticated") else "curators")
    for c in cat["columns"]:
        t = ("public" if c["anon"] and rows_for(c["rel"], "anon") else
             "members" if c["auth"] and rows_for(c["rel"], "authenticated") else "curators")
        col_tier[(c["rel"], c["col"])] = t
    for v, bases in reads.items():
        if rels.get(v, {}).get("kind") != "view":
            continue
        for b in bases:
            used = {x["col"] for x in cat["viewcols"] if x["view"] == v and x["base"] == b}
            for col in used:
                via, base = col_tier.get((v, col)), col_tier.get((b, col))
                if via and base and rank[via] < rank[base]:
                    col_tier[(b, col)] = via
    return col_tier, row_tier


def load(path: Path = MANIFEST) -> dict:
    if not path.exists():
        return {"tables": {}, "views": {}}
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    doc.setdefault("tables", {})
    doc.setdefault("views", {})
    return doc


def _scalar(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_scalar(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_scalar(x)}" for k, x in v.items()) + "}"
    s = str(v)
    if re.fullmatch(r"[A-Za-z_][\w.]*", s) and s not in ("null", "true", "false", "yes", "no", "on", "off"):
        return s
    return json.dumps(s, ensure_ascii=False)


TABLE_KEYS = ("graph", "class", "of", "node", "link", "rows", "decision", "reason", "reads")
COLUMN_KEYS = ("slot", "vis", "ref", "at", "pending", "note")


def dump(doc: dict, path: Path = MANIFEST):
    """One line per column, so a guard can read it without a YAML parser (tests/guards/kg-table-map)."""
    head = path.read_text(encoding="utf-8").split("\ntables:\n")[0] if path.exists() else ""
    lines = [head.rstrip("\n"), "tables:"] if head else ["tables:"]
    for section in ("tables", "views"):
        if section == "views":
            lines.append("views:")
        for name in sorted(doc[section]):
            t = doc[section][name]
            lines.append(f"  {name}:")
            for k in TABLE_KEYS:
                if t.get(k) is not None:
                    lines.append(f"    {k}: {_scalar(t[k])}")
            if t.get("columns"):
                lines.append("    columns:")
                width = max(len(c) for c in t["columns"]) + 1
                for col, spec in t["columns"].items():
                    spec = {k: spec[k] for k in COLUMN_KEYS if spec.get(k) is not None}
                    lines.append(f"      {(col + ':').ljust(width)} {_scalar(spec)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def fk_map(cat) -> dict:
    out = {}
    for f in cat["fks"]:
        rel = f["rel"].removeprefix("public.")
        if len(f["cols"]) == 1:
            out[(rel, f["cols"][0])] = f"{f['ref'].removeprefix('public.')}.{f['ref_cols'][0]}"
    return out


def refresh(cat: dict, doc: dict) -> dict:
    col_tier, row_tier = visibility(cat)
    fks = fk_map(cat)
    rels = {r["name"]: r for r in cat["relations"]}
    cols = {}
    for c in cat["columns"]:
        cols.setdefault(c["rel"], []).append(c["col"])
    for name, r in rels.items():
        section = "views" if r["kind"] == "view" else "tables"
        t = doc[section].setdefault(name, {"graph": "TODO" if section == "tables" else None})
        t["rows"] = row_tier[name]
        if section == "views" and not t.get("reads"):
            t["reads"] = sorted({v["base"] for v in cat["viewcols"] if v["view"] == name})
        if t.get("graph") in MAPPED:
            have = t.setdefault("columns", {})
            for col in cols.get(name, []):
                spec = have.setdefault(col, {"slot": None})
                spec["vis"] = col_tier[(name, col)]
                spec.pop("pending", None)                  # its migration is applied now
                if (name, col) in fks:
                    spec["ref"] = fks[(name, col)]
            for gone in [c for c in have if c not in cols.get(name, []) and not have[c].get("pending")]:
                del have[gone]
            live = cols.get(name, [])
            t["columns"] = {**{c: have[c] for c in live}, **{c: s for c, s in have.items() if c not in live}}
    for section in ("tables", "views"):
        for gone in [n for n in doc[section] if n not in rels]:
            del doc[section][gone]
    return doc


def linkml_slots() -> set:
    return set((yaml.safe_load(LINKML.read_text(encoding="utf-8")) or {}).get("slots") or {})


def problems(cat: dict, doc: dict) -> list[str]:
    """What is wrong with the manifest against the live catalog."""
    col_tier, row_tier = visibility(cat)
    rels = {r["name"]: r for r in cat["relations"]}
    out = []
    for name, r in rels.items():
        section = "views" if r["kind"] == "view" else "tables"
        if name not in doc[section]:
            out.append(f"{section[:-1]} {name} is live but not in the manifest")
    for section in ("tables", "views"):
        for name, t in doc[section].items():
            if name not in rels:
                out.append(f"{name} is in the manifest but not live")
                continue
            g = t.get("graph")
            if section == "tables" and g not in GRAPH_KINDS:
                out.append(f"{name}: graph must be one of {GRAPH_KINDS}, not {g!r}")
            if g == "out" and not t.get("reason"):
                out.append(f"{name}: out of the graph without a reason")
            if g not in MAPPED:
                continue
            live = [c["col"] for c in cat["columns"] if c["rel"] == name]
            for col in live:
                spec = (t.get("columns") or {}).get(col)
                if spec is None:
                    out.append(f"{name}.{col} is live but not in the manifest")
                elif not spec.get("slot"):
                    out.append(f"{name}.{col} names no slot")
                elif spec.get("vis") != col_tier[(name, col)]:
                    out.append(f"{name}.{col}: vis {spec.get('vis')} but live grants/RLS say {col_tier[(name, col)]}")
            for col, spec in (t.get("columns") or {}).items():
                if col not in live and not spec.get("pending"):
                    out.append(f"{name}.{col} is in the manifest but not live (if its migration is not applied "
                               "yet, say so with pending: <migration>)")
    return out


def main(argv):
    sys.path.insert(0, str(HERE))
    cmd = argv[1] if len(argv) > 1 else "check"
    cat = catalog()
    doc = load()
    if cmd == "refresh":
        dump(refresh(cat, doc))
        print(f"wrote {MANIFEST.name}")
        return 0
    found = problems(cat, doc)
    for p in found:
        print("  " + p)
    for note in row_tier_disagreements(visibility(cat)[1], row_counts()):
        print("  note (policy vs what the role sees): " + note)
    tables = doc["tables"]
    in_graph = [n for n, t in tables.items() if t.get("graph") in ("class", "attributes", "link")]
    in_views = [n for n, t in doc["views"].items() if t.get("graph") in ("class", "attributes", "link")]
    prov = [n for sec in ("tables", "views") for n, t in doc[sec].items() if t.get("graph") == "provenance"]
    slots = linkml_slots()
    named = {s["slot"] for n in in_graph + in_views for s in ((tables.get(n) or doc["views"].get(n)).get("columns") or {}).values()
             if s.get("slot") and not s["slot"].startswith("@")}
    print(f"{len(tables)} tables, {len(doc['views'])} views; in the graph: {len(in_graph)} tables + {len(in_views)} views; "
          f"{len(named)} slots named, {len(named - slots)} not yet in bbqs.linkml.yaml; provenance, form pending: "
          + ", ".join(sorted(prov)))
    print("OK" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
