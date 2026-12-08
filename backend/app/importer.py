"""Erkennen von CSV-Optionen und Import großer Dateien nach DuckDB.

Alle Spalten werden als Text (VARCHAR) übernommen. So bleiben Rohwerte unverändert
und abweichende Werte lassen sich in der Analyse erkennen, statt beim Import
verloren zu gehen. Typen werden erst im Mapping festgelegt.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel, Field

from . import quotes
from .jobs import JobContext
from .sqlutil import ROW_ID, qi
from .storage import DatasetStore


class CsvOptions(BaseModel):
    """Vom Nutzer gesetzte Optionen. None bedeutet jeweils: automatisch erkennen."""

    delimiter: str | None = Field(None, description="Trennzeichen, None = automatisch")
    # Feldumschließendes Anführungszeichen-Paar (Öffner+Schließer, z. B. '""' oder '„“').
    # None = automatisch erkennen, "" = keine Umschließung.
    enclosure: str | None = None
    header: bool | None = None
    skip_rows: int | None = None
    encoding: str = "utf-8"  # utf-8 | utf-16 | latin-1
    comment: str | None = None
    ignore_errors: bool = False


@dataclass
class Dialect:
    """Aufgelöste Leseoptionen für eine Datei."""

    delimiter: str
    pair: quotes.QuotePair | None
    header: bool | None
    found: list[dict]
    delimiter_scores: dict[str, float]

    @property
    def normalize(self) -> bool:
        return self.pair is not None and not self.pair.native

    @property
    def enclosure(self) -> str:
        return self.pair.key if self.pair else ""


def _read_csv_args(
    opts: CsvOptions, dialect: Dialect, encoding: str | None = None
) -> tuple[str, list[Any]]:
    parts = ["all_varchar = true", "parallel = true", "null_padding = true", "strict_mode = false"]
    params: list[Any] = []

    def add(name: str, value: Any) -> None:
        parts.append(f"{name} = ?")
        params.append(value)

    add("delim", dialect.delimiter)
    if dialect.pair is None:
        add("quote", "")
        add("escape", "")
    else:
        q = '"' if dialect.normalize else dialect.pair.open
        add("quote", q)
        add("escape", q)
    if dialect.header is not None:
        add("header", dialect.header)
    if opts.skip_rows is not None:
        add("skip", opts.skip_rows)
    if opts.comment:
        add("comment", opts.comment)
    enc = encoding or opts.encoding
    if enc and enc.lower() not in ("utf-8", "utf8"):
        add("encoding", enc)
    if opts.ignore_errors:
        parts.append("ignore_errors = true")
        parts.append("store_rejects = true")
    return ", ".join(parts), params


DELIMITER_CANDIDATES = [",", ";", "\t", "|"]


def _consistency(counts: list[int]) -> tuple[float, int]:
    """Anteil der Zeilen mit der häufigsten Feldanzahl und diese Anzahl."""
    if not counts:
        return 0.0, 0
    mode = max(set(counts), key=lambda c: (counts.count(c), c))
    return counts.count(mode) / len(counts), mode


def detect_dialect(lines: list[str], opts: CsvOptions) -> Dialect:
    """Erkennt Trennzeichen und Anführungszeichen gemeinsam.

    Für jedes Trennzeichen wird das passende Anführungszeichen-Paar gesucht; Inhalte
    innerhalb umschlossener Felder werden beim Zählen ausgeblendet. Gewählt wird das
    Trennzeichen, bei dem möglichst alle Zeilen gleich viele Felder (> 1) haben.
    """
    sample = [ln for ln in lines[(opts.skip_rows or 0):][:1000] if ln.strip()]
    candidates = [opts.delimiter] if opts.delimiter else DELIMITER_CANDIDATES
    best: tuple[tuple[float, int], str, quotes.QuotePair | None, list[dict]] | None = None
    scores: dict[str, float] = {}
    for d in candidates:
        found = quotes.detect(sample, d)
        if opts.enclosure is not None:
            pair = quotes.PAIRS_BY_KEY.get(opts.enclosure) if opts.enclosure else None
            if opts.enclosure and pair is None:
                raise ValueError(f"Unbekanntes Anführungszeichen-Paar: {opts.enclosure}")
        else:
            pair = quotes.PAIRS_BY_KEY[found[0]["key"]] if found else None
        rx = quotes._line_regex([pair], d) if pair else None
        counts = [(rx.sub("X", ln) if rx else ln).count(d) + 1 for ln in sample]
        share, fields = _consistency(counts)
        score = share if fields > 1 else 0.0
        scores[d] = score
        key = (score, fields)
        if best is None or key > best[0]:
            best = (key, d, pair, found)
    assert best is not None
    _, delimiter, pair, found = best
    return Dialect(delimiter=delimiter, pair=pair, header=opts.header, found=found,
                   delimiter_scores=scores)


def _detect_header(con: duckdb.DuckDBPyConnection, path: Path, dialect: Dialect, encoding: str) -> bool:
    q = "" if dialect.pair is None else ('"' if dialect.normalize else dialect.pair.open)
    try:
        args = "delim = ?, quote = ?, escape = ?, null_padding = true, strict_mode = false"
        params: list[Any] = [str(path), dialect.delimiter, q, q]
        if encoding.lower() not in ("utf-8", "utf8"):
            args += ", encoding = ?"
            params.append(encoding)
        row = con.execute(f"SELECT HasHeader FROM sniff_csv(?, {args})", params).fetchone()
        return bool(row[0]) if row else True
    except duckdb.Error:
        return True


def _write_preview_source(path: Path, opts: CsvOptions, dialect: Dialect, n_lines: int) -> Path:
    """Anfang der Datei als UTF-8 (bei Bedarf mit vereinheitlichten Anführungszeichen)."""
    lines = quotes.read_sample(path, opts.encoding, max_lines=n_lines)
    if dialect.normalize:
        lines = list(quotes.normalize_lines(lines, [dialect.pair], dialect.delimiter))
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.preview.csv")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp


def resolve_dialect(con: duckdb.DuckDBPyConnection, path: Path, opts: CsvOptions) -> Dialect:
    lines = quotes.read_sample(path, opts.encoding)
    dialect = detect_dialect(lines, opts)
    if dialect.header is None:
        tmp = _write_preview_source(path, opts, dialect, (opts.skip_rows or 0) + 200)
        try:
            dialect.header = _detect_header(con, tmp, dialect, "utf-8")
        finally:
            tmp.unlink(missing_ok=True)
    return dialect


def sniff(path: Path, opts: CsvOptions | None = None, preview_rows: int = 20) -> dict:
    """Erkennt Trennzeichen, Anführungszeichen und Kopfzeile und liefert eine Vorschau."""
    opts = opts or CsvOptions()
    con = duckdb.connect()
    tmp: Path | None = None
    try:
        dialect = resolve_dialect(con, path, opts)
        detected = {
            "delimiter": dialect.delimiter,
            "enclosure": dialect.enclosure,
            "header": dialect.header,
            "enclosures": dialect.found,
        }
        result: dict[str, Any] = {"detected": detected, "columns": [], "rows": [],
                                  "enclosure_options": [{"key": p.key, "label": p.label}
                                                        for p in quotes.QUOTE_PAIRS],
                                  "file_size": path.stat().st_size, "error": None}
        # Vorschau immer aus dem (dekodierten) Dateianfang, damit sie zu den Optionen passt
        tmp = _write_preview_source(path, opts, dialect, (opts.skip_rows or 0) + preview_rows + 50)
        args, params = _read_csv_args(opts, dialect, encoding="utf-8")
        try:
            rel = con.execute(
                f"SELECT * FROM read_csv(?, {args}) LIMIT {int(preview_rows)}", [str(tmp), *params]
            )
            result["columns"] = [d[0] for d in rel.description]
            result["rows"] = [list(r) for r in rel.fetchall()]
        except duckdb.Error as exc:
            result["error"] = str(exc).split("\n")[0]
        return result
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
            dialect = resolve_dialect(probe, path, opts)
        source, encoding = path, opts.encoding
        transcode = opts.encoding.lower() not in ("utf-8", "utf8")
        if dialect.normalize or transcode:
            # Typografische Anführungszeichen vereinheitlichen und/oder nach UTF-8
            # umkodieren (Latin-1 wird als Windows-1252 gelesen, wie in der Vorschau).
            normalized = store.dir(dataset_id) / "normalized.csv"
            quotes.normalize_file(
                path, normalized, [dialect.pair] if dialect.pair else [], dialect.delimiter,
                opts.encoding,
                lambda f: ctx.progress(f * 0.5, "Datei wird vorbereitet"),
            )
            source, encoding = normalized, "utf-8"
        args, params = _read_csv_args(opts, dialect, encoding=encoding)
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
            dialect={"delimiter": dialect.delimiter, "enclosure": dialect.enclosure,
                     "header": dialect.header},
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
