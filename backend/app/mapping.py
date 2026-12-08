"""Generisches Mapping: Quellspalten -> Felder eines Zielschemas.

Das Zielschema ist unabhängig vom Backend. Ein Connector kann es liefern (z. B. aus
einer DB-Tabelle gelesen) oder es wird in der UI definiert. Das Mapping wird in einen
DuckDB-SELECT übersetzt; so laufen Validierung und Export über alle Daten, ohne die
Datei in Python zu laden.
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .sqlutil import ROW_ID, qi, ql

FieldType = Literal["string", "integer", "decimal", "boolean", "date", "timestamp"]

DUCK_TYPES: dict[str, str] = {
    "string": "VARCHAR",
    "integer": "BIGINT",
    "decimal": "DOUBLE",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
}


class TargetField(BaseModel):
    name: str
    type: FieldType = "string"
    required: bool = False
    max_length: int | None = None
    description: str | None = None


class TargetSchema(BaseModel):
    name: str = "ziel"
    fields: list[TargetField] = []


class Transform(BaseModel):
    op: Literal[
        "trim", "upper", "lower", "replace", "regex_replace", "default", "null_if",
        "decimal_comma", "date_format", "substring",
    ]
    args: dict[str, Any] = {}


class FieldMapping(BaseModel):
    target: str
    source: str | None = None  # Quellspalte
    constant: str | None = None  # fester Wert, falls keine Quelle
    transforms: list[Transform] = []


class Mapping(BaseModel):
    id: str | None = None
    name: str = "Neues Mapping"
    target_schema: TargetSchema = TargetSchema()
    fields: list[FieldMapping] = []
    # Optional: Verbindung/Ziel, aus dem das Schema stammt
    connection_id: str | None = None
    target: str | None = None
    updated_at: float | None = None


class MappingError(ValueError):
    pass


# --- Übersetzung nach SQL -------------------------------------------------
def _apply_transforms(expr: str, transforms: list[Transform]) -> tuple[str, str | None]:
    """Gibt (Ausdruck, Datumsformat) zurück; das Datumsformat wird beim Cast genutzt."""
    date_format = None
    for t in transforms:
        a = t.args
        if t.op == "trim":
            expr = f"trim({expr})"
        elif t.op == "upper":
            expr = f"upper({expr})"
        elif t.op == "lower":
            expr = f"lower({expr})"
        elif t.op == "replace":
            expr = f"replace({expr}, {ql(str(a.get('from', '')))}, {ql(str(a.get('to', '')))})"
        elif t.op == "regex_replace":
            expr = (
                f"regexp_replace({expr}, {ql(str(a.get('pattern', '')))}, "
                f"{ql(str(a.get('replacement', '')))}, 'g')"
            )
        elif t.op == "default":
            expr = f"coalesce(nullif(trim({expr}), ''), {ql(str(a.get('value', '')))})"
        elif t.op == "null_if":
            expr = f"nullif({expr}, {ql(str(a.get('value', '')))})"
        elif t.op == "decimal_comma":
            # 1.234,56 -> 1234.56
            expr = f"replace(replace({expr}, '.', ''), ',', '.')"
        elif t.op == "substring":
            start = int(a.get("start", 1))
            length = a.get("length")
            expr = (
                f"substring({expr}, {start}, {int(length)})"
                if length is not None
                else f"substring({expr}, {start})"
            )
        elif t.op == "date_format":
            date_format = str(a.get("format", "%d.%m.%Y"))
        else:  # pragma: no cover
            raise MappingError(f"Unbekannte Transformation {t.op}")
    return expr, date_format


def _cast(expr: str, ftype: str, date_format: str | None) -> str:
    if ftype == "string":
        return expr
    if ftype in ("date", "timestamp") and date_format:
        # Format aus dem Mapping, ISO-Werte werden zusätzlich akzeptiert
        cast = (
            f"coalesce(TRY_STRPTIME(trim({expr}), {ql(date_format)}), "
            f"TRY_CAST(nullif(trim({expr}), '') AS TIMESTAMP))"
        )
        return f"CAST({cast} AS DATE)" if ftype == "date" else cast
    if ftype == "boolean":
        e = f"lower(trim({expr}))"
        return (
            f"CASE WHEN {e} IN ('true','1','yes','ja','wahr','j','y','x') THEN TRUE "
            f"WHEN {e} IN ('false','0','no','nein','falsch','n') THEN FALSE ELSE NULL END"
        )
    return f"TRY_CAST(nullif(trim({expr}), '') AS {DUCK_TYPES[ftype]})"


def compile_fields(mapping: Mapping, columns: list[str]) -> list[dict[str, Any]]:
    """Pro Zielfeld: Rohausdruck (vor Cast) und typisierter Ausdruck."""
    fm_by_target = {fm.target: fm for fm in mapping.fields}
    out = []
    for f in mapping.target_schema.fields:
        fm = fm_by_target.get(f.name)
        if fm and fm.source:
            if fm.source not in columns:
                raise MappingError(f"Quellspalte '{fm.source}' existiert nicht")
            raw = qi(fm.source)
        elif fm and fm.constant is not None:
            raw = ql(fm.constant)
        else:
            raw = "CAST(NULL AS VARCHAR)"
        raw, date_format = _apply_transforms(raw, fm.transforms if fm else [])
        raw = f"nullif({raw}, '')" if f.type == "string" else raw
        typed = _cast(raw, f.type, date_format)
        out.append({"field": f, "raw": raw, "typed": typed, "mapped": fm is not None and (fm.source or fm.constant is not None)})
    return out


def error_conditions(compiled: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """(Feldname, Fehlertyp, SQL-Bedingung) für jede mögliche Verletzung."""
    conds = []
    for c in compiled:
        f: TargetField = c["field"]
        raw, typed = c["raw"], c["typed"]
        if f.type != "string":
            conds.append((f.name, "cast_failed",
                          f"({raw} IS NOT NULL AND trim({raw}) <> '' AND ({typed}) IS NULL)"))
        if f.required:
            # nur echte Leerwerte; nicht umwandelbare Werte zählen bereits als cast_failed
            conds.append((f.name, "required_missing", f"({raw} IS NULL OR trim({raw}) = '')"))
        if f.max_length and f.type == "string":
            conds.append((f.name, "too_long", f"(length({typed}) > {int(f.max_length)})"))
    return conds


def select_sql(compiled: list[dict[str, Any]], only_valid: bool = False) -> str:
    cols = ", ".join(f"{c['typed']} AS {qi(c['field'].name)}" for c in compiled)
    where = ""
    if only_valid:
        conds = [cond for _, _, cond in error_conditions(compiled)]
        if conds:
            where = "WHERE NOT (" + " OR ".join(conds) + ")"
    return f"SELECT {cols} FROM data {where} ORDER BY {ROW_ID}"


def validate(cur, mapping: Mapping, columns: list[str], sample: int = 20) -> dict:
    compiled = compile_fields(mapping, columns)
    conds = error_conditions(compiled)
    total = cur.execute("SELECT count(*) FROM data").fetchone()[0]
    errors = []
    invalid_rows = 0
    if conds:
        aggs = ", ".join(f"count(*) FILTER (WHERE {cond})" for _, _, cond in conds)
        any_cond = " OR ".join(cond for _, _, cond in conds)
        counts = cur.execute(
            f"SELECT {aggs}, count(*) FILTER (WHERE {any_cond}) FROM data"
        ).fetchone()
        invalid_rows = counts[-1]
        for (field, kind, cond), n in zip(conds, counts[:-1]):
            if not n:
                continue
            raw = next(c["raw"] for c in compiled if c["field"].name == field)
            examples = cur.execute(
                f"SELECT {ROW_ID}, {raw} FROM data WHERE {cond} ORDER BY {ROW_ID} LIMIT {int(sample)}"
            ).fetchall()
            errors.append({
                "field": field, "type": kind, "count": n,
                "examples": [{"row": r, "value": v} for r, v in examples],
            })
    unmapped = [c["field"].name for c in compiled if not c["mapped"]]
    return {"total": total, "invalid_rows": invalid_rows, "valid_rows": total - invalid_rows,
            "errors": errors, "unmapped_fields": unmapped}


def preview(cur, mapping: Mapping, columns: list[str], limit: int = 50) -> dict:
    compiled = compile_fields(mapping, columns)
    rel = cur.execute(select_sql(compiled) + f" LIMIT {int(limit)}")
    return {"columns": [d[0] for d in rel.description], "rows": [list(map(_jsonable, r)) for r in rel.fetchall()]}


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


_DATE_PATTERNS = {
    "99.99.9999": "%d.%m.%Y",
    "9.9.9999": "%d.%m.%Y",
    "99.9.9999": "%d.%m.%Y",
    "9.99.9999": "%d.%m.%Y",
    "99.99.99": "%d.%m.%y",
    "99.99.9999 99:99": "%d.%m.%Y %H:%M",
    "99.99.9999 99:99:99": "%d.%m.%Y %H:%M:%S",
    "9999/99/99": "%Y/%m/%d",
    "99999999": "%Y%m%d",
}


def suggest_transforms(field: TargetField, column_profile: dict | None) -> list[Transform]:
    """Transformationen, die zur erkannten Form der Quellspalte passen."""
    if not column_profile:
        return []
    out: list[Transform] = []
    patterns = [p["pattern"] for p in column_profile.get("top_patterns", [])]
    if column_profile.get("issues", {}).get("whitespace"):
        out.append(Transform(op="trim"))
    if field.type in ("decimal", "integer") and any("," in p for p in patterns[:3]):
        out.append(Transform(op="decimal_comma"))
    if field.type in ("date", "timestamp") and patterns:
        fmt = _DATE_PATTERNS.get(patterns[0])
        if fmt:
            out.append(Transform(op="date_format", args={"format": fmt}))
    return out


def auto_map(
    schema: TargetSchema, columns: list[str], profile: dict | None = None
) -> list[FieldMapping]:
    def norm(s: str) -> str:
        return "".join(ch for ch in s.lower() if ch.isalnum())

    by_norm = {norm(c): c for c in columns}
    profiles = {c["name"]: c for c in (profile or {}).get("columns", [])}
    out = []
    for f in schema.fields:
        src = by_norm.get(norm(f.name))
        transforms = suggest_transforms(f, profiles.get(src)) if src else []
        out.append(FieldMapping(target=f.name, source=src, transforms=transforms))
    return out


# --- Ablage ----------------------------------------------------------------
class MappingStore:
    def __init__(self, directory: Path):
        self.dir = directory

    def _path(self, mapping_id: str) -> Path:
        if not mapping_id.isalnum():
            raise KeyError(mapping_id)
        return self.dir / f"{mapping_id}.json"

    def list(self) -> list[Mapping]:
        return sorted(
            (Mapping.model_validate_json(p.read_text(encoding="utf-8")) for p in self.dir.glob("*.json")),
            key=lambda m: m.updated_at or 0, reverse=True,
        )

    def get(self, mapping_id: str) -> Mapping:
        p = self._path(mapping_id)
        if not p.exists():
            raise KeyError(mapping_id)
        return Mapping.model_validate_json(p.read_text(encoding="utf-8"))

    def save(self, mapping: Mapping) -> Mapping:
        if not mapping.id:
            mapping.id = uuid.uuid4().hex[:12]
        mapping.updated_at = time.time()
        self._path(mapping.id).write_text(mapping.model_dump_json(indent=2), encoding="utf-8")
        return mapping

    def delete(self, mapping_id: str) -> None:
        p = self._path(mapping_id)
        if not p.exists():
            raise KeyError(mapping_id)
        p.unlink()


__all__ = [
    "TargetField", "TargetSchema", "FieldMapping", "Mapping", "Transform", "MappingStore",
    "compile_fields", "select_sql", "validate", "preview", "auto_map", "MappingError",

]
