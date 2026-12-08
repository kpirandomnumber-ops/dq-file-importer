"""Erkennen von CSV-Optionen und Import großer Dateien nach DuckDB.

Alle Spalten werden als Text (VARCHAR) übernommen. So bleiben Rohwerte unverändert
und abweichende Werte lassen sich in der Analyse erkennen, statt beim Import
verloren zu gehen. Typen werden erst im Mapping festgelegt.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel, Field

from . import quotes
from .jobs import JobContext
from .sqlutil import ROW_ID, qi
from .storage import DatasetStore


class CsvOptions(BaseModel):
    delimiter: str | None = Field(None, description="Trennzeichen, None = automatisch")
    quote: str | None = None
    escape: str | None = None
    header: bool | None = None
    skip_rows: int | None = None
    encoding: str = "utf-8"  # utf-8 | utf-16 | latin-1
    comment: str | None = None
    ignore_errors: bool = False
    # Feldumschließende Anführungszeichen als Paare (Öffner+Schließer, z. B. "„“").
    # None = automatisch erkennen, [] = keine.
    enclosures: list[str] | None = None


def _read_csv_args(opts: CsvOptions) -> tuple[str, list[Any]]:
    parts = ["all_varchar = true", "auto_detect = true", "parallel = true"]
    params: list[Any] = []

    def add(name: str, value: Any) -> None:
        parts.append(f"{name} = ?")
        params.append(value)

    if opts.delimiter:
        add("delim", opts.delimiter)
    if opts.quote is not None:
        add("quote", opts.quote)
    if opts.escape is not None:
        add("escape", opts.escape)
    if opts.header is not None:
        add("header", opts.header)
    if opts.skip_rows is not None:
        add("skip", opts.skip_rows)
    if opts.comment:
        add("comment", opts.comment)
    if opts.encoding and opts.encoding.lower() not in ("utf-8", "utf8"):
        add("encoding", opts.encoding)
    if opts.ignore_errors:
        parts.append("ignore_errors = true")
        parts.append("store_rejects = true")
    return ", ".join(parts), params


def _clean(v: str | None) -> str | None:
    return None if v in (None, "(empty)") else v


DELIMITER_CANDIDATES = [";", ",", "\t", "|"]


def _guess_delimiter(lines: list[str]) -> str:
    """Einfache Rückfallerkennung: Kandidat mit gleichbleibender, höchster Anzahl je Zeile."""
    best, score = ",", -1.0
    for d in DELIMITER_CANDIDATES:
        counts = [ln.count(d) for ln in lines[:200] if ln.strip()]
        if not counts or max(counts) == 0:
            continue
        common = max(set(counts), key=counts.count)
        sc = counts.count(common) / len(counts) * (common > 0) + common / 1000
        if sc > score:
            best, score = d, sc
    return best


def _sniff_duckdb(con: duckdb.DuckDBPyConnection, path: Path) -> dict[str, Any]:
    try:
        row = con.execute(
            "SELECT Delimiter, Quote, Escape, HasHeader, SkipRows, Comment "
            "FROM sniff_csv(?, sample_size = 20480)",
            [str(path)],
        ).fetchone()
    except duckdb.Error as exc:
        return {"error": str(exc)}
    if not row:
        return {}
    return {
        "delimiter": _clean(row[0]),
        "quote": _clean(row[1]),
        "escape": _clean(row[2]),
        "header": bool(row[3]),
        "skip_rows": int(row[4] or 0),
        "comment": _clean(row[5]),
    }


def plan_enclosures(
    path: Path, opts: CsvOptions, detected: dict[str, Any] | None = None
) -> tuple[CsvOptions, list[quotes.QuotePair], str, list[dict]]:
    """Bestimmt Trennzeichen und Anführungszeichen-Paare.

    Rückgabe: (Optionen für DuckDB, Paare, Trennzeichen, gefundene Paare). Wenn die Paare
    eine Normalisierung erfordern, liest DuckDB anschließend die normalisierte Datei
    (UTF-8, Standard-Quotes) – die Optionen sind dafür bereits angepasst.
    """
    lines = quotes.read_sample(path, opts.encoding)
    delimiter = opts.delimiter or (detected or {}).get("delimiter")
    if not delimiter or (lines and not any(delimiter in ln for ln in lines[:200])):
        # DuckDB erkennt bei typografischen Anführungszeichen teils ein falsches Trennzeichen
        delimiter = _guess_delimiter(lines)
    found = quotes.detect(lines, delimiter)
    keys = opts.enclosures if opts.enclosures is not None else [f["key"] for f in found]
    pairs = quotes.resolve(keys)
    effective = opts.model_copy()
    if quotes.needs_normalization(pairs):
        effective.delimiter = delimiter
        effective.quote = '"'
        effective.escape = '"'
        effective.encoding = "utf-8"
    elif pairs:
        effective.quote = pairs[0].open
        if opts.escape is None:
            effective.escape = pairs[0].open
    elif opts.enclosures is not None:
        effective.quote = ""  # ausdrücklich keine Umschließung
    return effective, pairs, delimiter, found


def sniff(path: Path, opts: CsvOptions | None = None, preview_rows: int = 20) -> dict:
    """Erkennt Trennzeichen, Kopfzeile, Anführungszeichen etc. und liefert eine Vorschau."""
    opts = opts or CsvOptions()
    con = duckdb.connect()
    tmp: Path | None = None
    try:
        detected = _sniff_duckdb(con, path)
        effective, pairs, delimiter, found = plan_enclosures(path, opts, detected)
        detected["delimiter"] = delimiter
        detected["enclosures"] = found
        source = path
        if quotes.needs_normalization(pairs):
            # Vorschau: nur den Anfang der Datei normalisieren
            lines = quotes.read_sample(path, opts.encoding, max_lines=(opts.skip_rows or 0) + preview_rows + 50)
            tmp = path.with_name(path.name + ".preview.csv")
            tmp.write_text(
                "\n".join(quotes.normalize_lines(lines, pairs, delimiter)) + "\n", encoding="utf-8"
            )
            source = tmp
            # Kopfzeile auf Basis der normalisierten Daten erkennen
            redetected = _sniff_duckdb(con, tmp)
            if "header" in redetected:
                detected["header"] = redetected["header"]
        args, params = _read_csv_args(effective)
        rel = con.execute(
            f"SELECT * FROM read_csv(?, {args}) LIMIT {int(preview_rows)}", [str(source), *params]
        )
        columns = [d[0] for d in rel.description]
        rows = rel.fetchall()
        return {
            "detected": detected,
            "enclosures": [p.key for p in pairs],
            "columns": columns,
            "rows": [list(r) for r in rows],
            "file_size": path.stat().st_size,
        }
    finally:
        con.close()
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def run_import(
    ctx: JobContext,
    store: DatasetStore,
    dataset_id: str,
    path: Path,
    opts: CsvOptions,
    delete_source: bool = False,
) -> dict:
    ctx.progress(None, "Datei wird gelesen")
    normalized: Path | None = None
    try:
        with duckdb.connect() as probe:
            detected = _sniff_duckdb(probe, path) if not opts.delimiter else {}
        effective, pairs, delimiter, _ = plan_enclosures(path, opts, detected)
        source = path
        if quotes.needs_normalization(pairs):
            normalized = store.dir(dataset_id) / "normalized.csv"
            quotes.normalize_file(
                path, normalized, pairs, delimiter, opts.encoding,
                lambda f: ctx.progress(f * 0.5, "Anführungszeichen werden vereinheitlicht"),
            )
            source = normalized
        args, params = _read_csv_args(effective)
        base = 0.5 if normalized else 0.0
        with store.cursor(dataset_id) as cur:
            # Fortschritt wird nur bei aktivierter Fortschrittsanzeige ermittelt
            cur.execute("SET enable_progress_bar = true")
            cur.execute("SET enable_progress_bar_print = false")
            stop = threading.Event()

            def watch() -> None:
                while not stop.wait(0.5):
                    try:
                        p = cur.query_progress()
                        if p is not None and p >= 0:
                            ctx.progress(base + (1 - base) * p / 100.0, "Datei wird importiert")
                    except Exception:  # noqa: BLE001
                        return

            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                cur.execute("DROP TABLE IF EXISTS data")
                cur.execute(
                    f"CREATE TABLE data AS SELECT row_number() OVER () AS {ROW_ID}, * "
                    f"FROM read_csv(?, {args})",
                    [str(source), *params],
                )
            finally:
                stop.set()
                watcher.join(timeout=1)

            ctx.progress(0.95, "Metadaten werden geschrieben")
            row_count = cur.execute("SELECT count(*) FROM data").fetchone()[0]
            columns = [
                r[0]
                for r in cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'data' ORDER BY ordinal_position"
                ).fetchall()
                if r[0] != ROW_ID
            ]
            rejected = 0
            if opts.ignore_errors:
                try:
                    rejected = cur.execute("SELECT count(*) FROM reject_errors").fetchone()[0]
                except duckdb.Error:
                    rejected = 0
        store.update_meta(
            dataset_id,
            status="ready",
            row_count=row_count,
            columns=columns,
            rejected_rows=rejected,
            options=opts.model_dump(),
            enclosures=[p.key for p in pairs],
        )
        return {"row_count": row_count, "columns": len(columns), "rejected_rows": rejected}
    except Exception as exc:
        store.update_meta(dataset_id, status="failed", error=str(exc))
        raise
    finally:
        if normalized is not None:
            normalized.unlink(missing_ok=True)
        if delete_source:
            path.unlink(missing_ok=True)


__all__ = ["CsvOptions", "sniff", "run_import", "qi"]
