"""Ablage der Datensätze: je Import ein Verzeichnis mit DuckDB-Datei und Metadaten."""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import duckdb

from .config import Settings


class DatasetNotFound(KeyError):
    pass


class DatasetStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._cons: dict[str, duckdb.DuckDBPyConnection] = {}
        self._lock = threading.Lock()
        self._meta_lock = threading.Lock()

    # --- Pfade -----------------------------------------------------------
    def dir(self, dataset_id: str) -> Path:
        if not dataset_id.isalnum():
            raise DatasetNotFound(dataset_id)
        return self.settings.datasets_dir / dataset_id

    def db_path(self, dataset_id: str) -> Path:
        return self.dir(dataset_id) / "data.duckdb"

    # --- Metadaten -------------------------------------------------------
    def create(self, name: str, source: dict[str, Any]) -> dict:
        dataset_id = uuid.uuid4().hex[:12]
        self.dir(dataset_id).mkdir(parents=True)
        meta = {
            "id": dataset_id,
            "name": name,
            "status": "importing",
            "created_at": time.time(),
            "source": source,
            "row_count": None,
            "columns": [],
            "error": None,
        }
        self.save_meta(meta)
        return meta

    def save_meta(self, meta: dict) -> None:
        path = self.dir(meta["id"]) / "meta.json"
        with self._meta_lock:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)

    def update_meta(self, dataset_id: str, **changes: Any) -> dict:
        meta = self.get(dataset_id)
        meta.update(changes)
        self.save_meta(meta)
        return meta

    def get(self, dataset_id: str) -> dict:
        path = self.dir(dataset_id) / "meta.json"
        if not path.exists():
            raise DatasetNotFound(dataset_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        out = []
        for d in self.settings.datasets_dir.iterdir():
            if (d / "meta.json").exists():
                out.append(json.loads((d / "meta.json").read_text(encoding="utf-8")))
        return sorted(out, key=lambda m: m["created_at"], reverse=True)

    def delete(self, dataset_id: str) -> None:
        d = self.dir(dataset_id)
        if not d.exists():
            raise DatasetNotFound(dataset_id)
        with self._lock:
            con = self._cons.pop(dataset_id, None)
            if con is not None:
                con.close()
        shutil.rmtree(d)

    # --- Profil-Cache ------------------------------------------------------
    def save_profile(self, dataset_id: str, profile: dict) -> None:
        # atomar schreiben, damit parallele Leser nie eine halbe Datei sehen
        path = self.dir(dataset_id) / "profile.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def get_profile(self, dataset_id: str) -> dict | None:
        p = self.dir(dataset_id) / "profile.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    # --- DuckDB-Verbindungen ---------------------------------------------
    def _connection(self, dataset_id: str) -> duckdb.DuckDBPyConnection:
        with self._lock:
            con = self._cons.get(dataset_id)
            if con is None:
                path = self.db_path(dataset_id)
                if not path.parent.exists():
                    raise DatasetNotFound(dataset_id)
                con = duckdb.connect(str(path))
                if self.settings.duckdb_memory_limit:
                    con.execute(f"SET memory_limit='{self.settings.duckdb_memory_limit}'")
                con.execute(f"SET temp_directory='{path.parent / 'tmp'}'")
                self._cons[dataset_id] = con
            return con

    @contextmanager
    def cursor(self, dataset_id: str) -> Iterator[duckdb.DuckDBPyConnection]:
        """Thread-sicherer Cursor auf die Datensatz-Datenbank."""
        con = self._connection(dataset_id)
        # DuckDB lehnt gleichzeitige Aufrufe auf derselben Verbindung ab (auch cursor())
        with self._lock:
            cur = con.cursor()
        try:
            yield cur
        finally:
            cur.close()

    def close_all(self) -> None:
        with self._lock:
            for con in self._cons.values():
                con.close()
            self._cons.clear()
