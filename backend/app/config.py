"""Zentrale Einstellungen, überschreibbar per Umgebungsvariablen (Präfix DQI_)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default)).resolve()


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: _env_path("DQI_DATA_DIR", "./data"))
    # Verzeichnis, aus dem Dateien direkt (ohne Upload) importiert werden dürfen.
    # Für sehr große Dateien auf dem Server sinnvoll. Leer = deaktiviert.
    import_dir: Path | None = field(
        default_factory=lambda: _env_path("DQI_IMPORT_DIR", os.environ["DQI_IMPORT_DIR"])
        if os.environ.get("DQI_IMPORT_DIR")
        else None
    )
    max_workers: int = int(os.environ.get("DQI_MAX_WORKERS", "2"))
    duckdb_memory_limit: str | None = os.environ.get("DQI_DUCKDB_MEMORY_LIMIT") or None
    frontend_dist: Path = field(
        default_factory=lambda: _env_path(
            "DQI_FRONTEND_DIST", str(Path(__file__).resolve().parents[2] / "frontend" / "dist")
        )
    )

    @property
    def datasets_dir(self) -> Path:
        return self.data_dir / "datasets"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def mappings_dir(self) -> Path:
        return self.data_dir / "mappings"

    @property
    def connections_file(self) -> Path:
        return self.data_dir / "connections.json"

    def ensure_dirs(self) -> None:
        for d in (self.datasets_dir, self.uploads_dir, self.mappings_dir):
            d.mkdir(parents=True, exist_ok=True)


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.ensure_dirs()
    return _settings


def reset_settings() -> None:
    """Nur für Tests."""
    global _settings
    _settings = None
