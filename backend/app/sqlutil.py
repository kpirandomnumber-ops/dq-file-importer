"""Hilfsfunktionen für sicheres SQL mit DuckDB."""
from __future__ import annotations

ROW_ID = "__row"


def qi(name: str) -> str:
    """Quote identifier."""
    return '"' + name.replace('"', '""') + '"'


def ql(value: str) -> str:
    """Quote string literal (nur für Werte, die nicht als Parameter gehen, z. B. in DDL)."""
    return "'" + value.replace("'", "''") + "'"


# Klassifikation eines Rohwerts (VARCHAR) in eine Wertart. Wird für Typ-Inferenz,
# Abweichungserkennung und Filter verwendet.
def kind_expr(col_sql: str) -> str:
    v = f"trim({col_sql})"
    return f"""CASE
  WHEN {col_sql} IS NULL OR {v} = '' THEN 'empty'
  WHEN regexp_full_match({v}, '[+-]?[0-9]+') THEN 'integer'
  WHEN regexp_full_match({v}, '[+-]?[0-9]*[.,][0-9]+') THEN 'decimal'
  WHEN lower({v}) IN ('true','false','yes','no','ja','nein','wahr','falsch') THEN 'boolean'
  WHEN regexp_full_match({v}, '[0-9]{{4}}-[0-9]{{1,2}}-[0-9]{{1,2}}')
    OR regexp_full_match({v}, '[0-9]{{1,2}}[./][0-9]{{1,2}}[./][0-9]{{4}}') THEN 'date'
  WHEN TRY_CAST({v} AS TIMESTAMP) IS NOT NULL
    OR regexp_full_match({v}, '[0-9]{{1,2}}\\.[0-9]{{1,2}}\\.[0-9]{{4}}[ T][0-9]{{1,2}}:[0-9]{{2}}(:[0-9]{{2}})?') THEN 'timestamp'
  ELSE 'text'
END"""


# Welche Wertarten gelten als verträglich mit der dominierenden Art einer Spalte.
COMPATIBLE_KINDS: dict[str, set[str]] = {
    "integer": {"integer"},
    "decimal": {"decimal", "integer"},
    "boolean": {"boolean"},
    "date": {"date"},
    "timestamp": {"timestamp", "date"},
    "text": {"text", "integer", "decimal", "boolean", "date", "timestamp"},
}

NUMERIC_KINDS = {"integer", "decimal"}


def numeric_expr(col_sql: str) -> str:
    """Rohwert als DOUBLE, Dezimalkomma wird akzeptiert."""
    return f"TRY_CAST(replace(trim({col_sql}), ',', '.') AS DOUBLE)"


def pattern_expr(col_sql: str) -> str:
    """Formmuster eines Werts: Buchstabenfolgen -> A, jede Ziffer -> 9, Rest bleibt.

    Ziffern behalten ihre Länge (z. B. PLZ 99999), Wörter werden zusammengefasst,
    damit Freitext nicht in unzählige Muster zerfällt.
    """
    return (
        "regexp_replace(regexp_replace(trim("
        + col_sql
        + "), '[A-Za-zÄÖÜäöüßÀ-ÿ]+', 'A', 'g'), '[0-9]', '9', 'g')"
    )
