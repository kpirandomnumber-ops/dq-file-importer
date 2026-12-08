"""Paginierte Abfragen mit Filtern und Sortierung, serverseitig in DuckDB."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from .sqlutil import COMPATIBLE_KINDS, NUMERIC_KINDS, ROW_ID, kind_expr, numeric_expr, pattern_expr, qi

FilterOp = Literal[
    "contains", "not_contains", "equals", "not_equals", "starts_with", "ends_with",
    "empty", "not_empty", "gt", "gte", "lt", "lte", "regex", "in", "issue",
]
IssueType = Literal["empty", "whitespace", "type_mismatch", "rare_pattern", "outlier", "any"]


class Filter(BaseModel):
    column: str
    op: FilterOp
    value: Any = None
    case_sensitive: bool = False


class Sort(BaseModel):
    column: str
    direction: Literal["asc", "desc"] = "asc"


class QueryRequest(BaseModel):
    filters: list[Filter] = []
    sort: list[Sort] = []
    search: str | None = None  # Volltextsuche über alle Spalten
    offset: int = 0
    limit: int = 100
    columns: list[str] | None = None  # Spaltenauswahl, None = alle


class QueryError(ValueError):
    pass


def _profile_col(profile: dict | None, column: str) -> dict | None:
    if not profile:
        return None
    for c in profile["columns"]:
        if c["name"] == column:
            return c
    return None


def issue_condition(column: str, issue: str, profile: dict | None) -> str:
    c = qi(column)
    pcol = _profile_col(profile, column)
    if issue == "empty":
        return f"({c} IS NULL OR trim({c}) = '')"
    if issue == "whitespace":
        return f"({c} IS NOT NULL AND trim({c}) <> '' AND {c} <> trim({c}))"
    if pcol is None:
        raise QueryError("Für diesen Filter muss zuerst die Analyse laufen")
    if issue == "type_mismatch":
        allowed = ", ".join(f"'{k}'" for k in sorted(COMPATIBLE_KINDS[pcol["inferred_type"]] | {"empty"}))
        return f"(({kind_expr(c)}) NOT IN ({allowed}))"
    if issue == "rare_pattern":
        common = pcol.get("common_patterns") or []
        if not common:
            return "FALSE"
        lst = ", ".join("'" + p.replace("'", "''") + "'" for p in common)
        return f"({c} IS NOT NULL AND trim({c}) <> '' AND {pattern_expr(c)} NOT IN ({lst}))"
    if issue == "outlier":
        num = pcol.get("numeric")
        if not num:
            return "FALSE"
        n = numeric_expr(c)
        return f"({n} < {float(num['lower_fence'])!r} OR {n} > {float(num['upper_fence'])!r})"
    if issue == "any":
        parts = []
        for t in ("empty", "whitespace", "type_mismatch", "rare_pattern", "outlier"):
            if t == "empty":
                continue  # leere Felder sind oft gewollt; separat filterbar
            parts.append(issue_condition(column, t, profile))
        return "(" + " OR ".join(parts) + ")"
    raise QueryError(f"Unbekannter Prüftyp: {issue}")


def _filter_sql(f: Filter, profile: dict | None, params: list[Any]) -> str:
    c = qi(f.column)
    val = "" if f.value is None else str(f.value)
    lhs = c if f.case_sensitive else f"lower({c})"
    v = val if f.case_sensitive else val.lower()
    op = f.op
    if op in ("contains", "not_contains"):
        params.append(v)
        expr = f"contains({lhs}, ?)"
        return expr if op == "contains" else f"({c} IS NULL OR NOT {expr})"
    if op == "starts_with":
        params.append(v)
        return f"starts_with({lhs}, ?)"
    if op == "ends_with":
        params.append(v)
        return f"suffix({lhs}, ?)"
    if op == "equals":
        params.append(v)
        return f"{lhs} = ?"
    if op == "not_equals":
        params.append(v)
        return f"({c} IS NULL OR {lhs} <> ?)"
    if op == "empty":
        return f"({c} IS NULL OR trim({c}) = '')"
    if op == "not_empty":
        return f"({c} IS NOT NULL AND trim({c}) <> '')"
    if op in ("gt", "gte", "lt", "lte"):
        sym = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
        try:
            num = float(val.replace(",", "."))
            params.append(num)
            return f"{numeric_expr(c)} {sym} ?"
        except ValueError:
            params.append(val)
            return f"{c} {sym} ?"
    if op == "regex":
        params.append(val)
        return f"regexp_matches({c}, ?)"
    if op == "in":
        values = f.value if isinstance(f.value, list) else [f.value]
        if not values:
            return "FALSE"
        params.extend(str(x) for x in values)
        return f"{c} IN ({', '.join('?' for _ in values)})"
    if op == "issue":
        return issue_condition(f.column, val, profile)
    raise QueryError(f"Unbekannter Operator: {op}")


def build_where(
    req: QueryRequest, columns: list[str], profile: dict | None
) -> tuple[str, list[Any]]:
    params: list[Any] = []
    conds = []
    for f in req.filters:
        if f.column not in columns:
            raise QueryError(f"Unbekannte Spalte: {f.column}")
        conds.append(_filter_sql(f, profile, params))
    if req.search:
        s = req.search.lower()
        ors = []
        for col in columns:
            ors.append(f"contains(lower({qi(col)}), ?)")
            params.append(s)
        conds.append("(" + " OR ".join(ors) + ")")
    return ("WHERE " + " AND ".join(conds)) if conds else "", params


def build_order(req: QueryRequest, columns: list[str], profile: dict | None) -> str:
    parts = []
    for s in req.sort:
        if s.column not in columns:
            raise QueryError(f"Unbekannte Spalte: {s.column}")
        c = qi(s.column)
        d = "ASC" if s.direction == "asc" else "DESC"
        pcol = _profile_col(profile, s.column)
        if pcol and pcol["inferred_type"] in NUMERIC_KINDS:
            parts.append(f"{numeric_expr(c)} {d} NULLS LAST")
        parts.append(f"{c} {d} NULLS LAST")
    parts.append(ROW_ID)
    return "ORDER BY " + ", ".join(parts)


def run_query(cur, req: QueryRequest, columns: list[str], profile: dict | None) -> dict:
    if req.limit < 1 or req.limit > 5000:
        raise QueryError("limit muss zwischen 1 und 5000 liegen")
    if req.offset < 0:
        raise QueryError("offset darf nicht negativ sein")
    selected = req.columns or columns
    for col in selected:
        if col not in columns:
            raise QueryError(f"Unbekannte Spalte: {col}")
    where, params = build_where(req, columns, profile)
    order = build_order(req, columns, profile)
    total = cur.execute(f"SELECT count(*) FROM data {where}", params).fetchone()[0]
    sel = ", ".join([ROW_ID] + [qi(c) for c in selected])
    rows = cur.execute(
        f"SELECT {sel} FROM data {where} {order} LIMIT {int(req.limit)} OFFSET {int(req.offset)}",
        params,
    ).fetchall()
    return {
        "total": total,
        "offset": req.offset,
        "limit": req.limit,
        "columns": selected,
        "rows": [{"row": r[0], "values": list(r[1:])} for r in rows],
    }


def cell_issues(cur, row_ids: list[int], columns: list[str], profile: dict | None) -> dict:
    """Welche Zellen der angezeigten Zeilen auffällig sind (für die Markierung im Grid)."""
    if not profile or not row_ids:
        return {}
    exprs = []
    names = []
    for col in columns:
        for issue in ("whitespace", "type_mismatch", "rare_pattern", "outlier"):
            cond = issue_condition(col, issue, profile)
            if cond == "FALSE":
                continue
            exprs.append(f"({cond}) AS e{len(exprs)}")
            names.append((col, issue))
    if not exprs:
        return {}
    ids = ", ".join(str(int(r)) for r in row_ids)
    out: dict[str, dict[str, list[str]]] = {}
    for rec in cur.execute(
        f"SELECT {ROW_ID}, {', '.join(exprs)} FROM data WHERE {ROW_ID} IN ({ids})"
    ).fetchall():
        rid = str(rec[0])
        for flag, (col, issue) in zip(rec[1:], names):
            if flag:
                out.setdefault(rid, {}).setdefault(col, []).append(issue)
    return out
