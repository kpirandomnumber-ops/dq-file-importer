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


def sniff(path: Path, opts: CsvOptions | None = None, preview_rows: int = 20) -> dict:
    """Erkennt Trennzeichen, Kopfzeile etc. und liefert eine Vorschau."""
    opts = opts or CsvOptions()
    con = duckdb.connect()
    try:
        detected: dict[str, Any] = {}
        try:
            row = con.execute(
                "SELECT Delimiter, Quote, Escape, HasHeader, SkipRows, Comment "
                "FROM sniff_csv(?, sample_size = 20480)",
                [str(path)],
            ).fetchone()
            if row:
                detected = {
                    "delimiter": _clean(row[0]),
                    "quote": _clean(row[1]),
                    "escape": _clean(row[2]),
                    "header": bool(row[3]),
                    "skip_rows": int(row[4] or 0),
                    "comment": _clean(row[5]),
                }
        except duckdb.Error as exc:
            detected = {"error": str(exc)}

        args, params = _read_csv_args(opts)
        rel = con.execute(
            f"SELECT * FROM read_csv(?, {args}) LIMIT {int(preview_rows)}", [str(path), *params]
        )
        columns = [d[0] for d in rel.description]
        rows = rel.fetchall()
        return {
            "detected": detected,
            "columns": columns,
            "rows": [list(r) for r in rows],
            "file_size": path.stat().st_size,
        }
    finally:
        con.close()


def run_import(
    ctx: JobContext,
    store: DatasetStore,
    dataset_id: str,
    path: Path,
    opts: CsvOptions,
    delete_source: bool = False,
) -> dict:
    ctx.progress(None, "Datei wird gelesen")
    args, params = _read_csv_args(opts)
    try:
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
                            ctx.progress(p / 100.0, "Datei wird importiert")
                    except Exception:  # noqa: BLE001
                        return

            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                cur.execute("DROP TABLE IF EXISTS data")
                cur.execute(
                    f"CREATE TABLE data AS SELECT row_number() OVER () AS {ROW_ID}, * "
                    f"FROM read_csv(?, {args})",
                    [str(path), *params],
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
        )
        return {"row_count": row_count, "columns": len(columns), "rejected_rows": rejected}
    except Exception as exc:
        store.update_meta(dataset_id, status="failed", error=str(exc))
        raise
    finally:
        if delete_source:
            path.unlink(missing_ok=True)


__all__ = ["CsvOptions", "sniff", "run_import", "qi"]
