"""Datei-Export (CSV, Parquet, JSON Lines) – Referenz-Connector."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ..sqlutil import ql
from .base import Connector, ConnectorError, WriteResult


class FileConfig(BaseModel):
    directory: str = Field(..., title="Verzeichnis", description="Zielverzeichnis auf dem Server")
    format: Literal["csv", "parquet", "jsonl"] = Field("csv", title="Format")
    delimiter: str = Field(";", title="Trennzeichen", description="Nur für CSV")


class FileConnector(Connector):
    type = "file"
    label = "Datei-Export"
    description = "Schreibt die gemappten Daten als CSV, Parquet oder JSON Lines."
    Config = FileConfig

    config: FileConfig

    def _dir(self) -> Path:
        d = Path(self.config.directory).expanduser().resolve()
        return d

    def test(self) -> str:
        d = self._dir()
        d.mkdir(parents=True, exist_ok=True)
        if not d.is_dir():
            raise ConnectorError(f"{d} ist kein Verzeichnis")
        return f"Verzeichnis {d} ist beschreibbar"

    def list_targets(self) -> list[str]:
        d = self._dir()
        if not d.exists():
            return []
        return sorted(p.name for p in d.iterdir() if p.is_file())

    def _path(self, target: str) -> Path:
        name = Path(target).name  # keine Pfade außerhalb des Verzeichnisses
        if not name:
            raise ConnectorError("Dateiname fehlt")
        ext = {"csv": ".csv", "parquet": ".parquet", "jsonl": ".jsonl"}[self.config.format]
        if not name.endswith(ext):
            name += ext
        return self._dir() / name

    def write_from_duckdb(self, cur, select_sql, target, schema, mode, on_progress):
        path = self._path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and mode == "append":
            raise ConnectorError("Anhängen an Dateien wird nicht unterstützt; Modus 'replace' wählen")
        fmt = self.config.format
        if fmt == "csv":
            opts = f"FORMAT csv, HEADER true, DELIMITER {ql(self.config.delimiter)}"
        elif fmt == "parquet":
            opts = "FORMAT parquet"
        else:
            opts = "FORMAT json"
        cur.execute(f"COPY ({select_sql}) TO {ql(str(path))} ({opts})")
        n = cur.execute(f"SELECT count(*) FROM ({select_sql})").fetchone()[0]
        on_progress(n)
        return WriteResult(rows_written=n, target=str(path))

    def write(self, target, schema, batches, mode, on_progress):  # pragma: no cover
        raise ConnectorError("Der Datei-Connector schreibt direkt aus DuckDB")
