"""Registrierung der Connector-Typen und Ablage der konfigurierten Verbindungen."""
from __future__ import annotations

import json
import threading
import uuid
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .base import Connector, ConnectorError
from .file import FileConnector
from .sql import SqlConnector

ENTRY_POINT_GROUP = "dq_importer.connectors"
SECRET_MASK = "••••••"


class ConnectorRegistry:
    def __init__(self) -> None:
        self._types: dict[str, type[Connector]] = {}
        for cls in (FileConnector, SqlConnector):
            self.register(cls)
        self._load_plugins()

    def register(self, cls: type[Connector]) -> None:
        self._types[cls.type] = cls

    def _load_plugins(self) -> None:
        for ep in entry_points(group=ENTRY_POINT_GROUP):
            try:
                cls = ep.load()
                if isinstance(cls, type) and issubclass(cls, Connector):
                    self.register(cls)
            except Exception as exc:  # noqa: BLE001
                print(f"Connector-Plugin {ep.name} konnte nicht geladen werden: {exc}")

    def types(self) -> list[dict[str, Any]]:
        return [
            {
                "type": cls.type,
                "label": cls.label,
                "description": cls.description,
                "provides_schema": cls.provides_schema,
                "config_schema": cls.Config.model_json_schema(),
            }
            for cls in self._types.values()
        ]

    def get(self, type_name: str) -> type[Connector]:
        try:
            return self._types[type_name]
        except KeyError:
            raise ConnectorError(f"Unbekannter Connector-Typ: {type_name}") from None

    def create(self, type_name: str, config: dict[str, Any]) -> Connector:
        cls = self.get(type_name)
        try:
            return cls(cls.Config.model_validate(config))
        except ValidationError as exc:
            props = cls.Config.model_json_schema().get("properties", {})
            msgs = []
            for err in exc.errors():
                key = str(err["loc"][0]) if err["loc"] else ""
                label = props.get(key, {}).get("title", key)
                msgs.append("Pflichtfeld fehlt" if err["type"] == "missing" else err["msg"])
                msgs[-1] = f"{label}: {msgs[-1]}"
            raise ConnectorError("; ".join(msgs)) from None

    def secret_fields(self, type_name: str) -> set[str]:
        props = self.get(type_name).Config.model_json_schema().get("properties", {})
        return {k for k, v in props.items() if v.get("secret")}


class ConnectionStore:
    """Konfigurierte Verbindungen (JSON-Datei).

    Hinweis: Zugangsdaten liegen im Klartext in der Datei. Für den Serverbetrieb
    sollte das Datenverzeichnis geschützt oder ein Secret-Store angebunden werden.
    """

    def __init__(self, path: Path, registry: ConnectorRegistry):
        self.path = path
        self.registry = registry
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, dict]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _public(self, conn: dict) -> dict:
        secrets = self.registry.secret_fields(conn["type"])
        cfg = {k: (SECRET_MASK if k in secrets and v else v) for k, v in conn["config"].items()}
        return {**conn, "config": cfg}

    def list(self) -> list[dict]:
        return [self._public(c) for c in self._load().values()]

    def get_raw(self, conn_id: str) -> dict:
        data = self._load()
        if conn_id not in data:
            raise KeyError(conn_id)
        return data[conn_id]

    def get(self, conn_id: str) -> dict:
        return self._public(self.get_raw(conn_id))

    def upsert(self, conn_id: str | None, name: str, type_name: str, config: dict) -> dict:
        with self._lock:
            data = self._load()
            old = data.get(conn_id or "", {})
            # maskierte Secrets beibehalten
            for k in self.registry.secret_fields(type_name):
                if config.get(k) == SECRET_MASK and old:
                    config[k] = old["config"].get(k)
            self.registry.create(type_name, config)  # validiert
            conn_id = conn_id or uuid.uuid4().hex[:12]
            data[conn_id] = {"id": conn_id, "name": name, "type": type_name, "config": config}
            self._save(data)
            return self._public(data[conn_id])

    def delete(self, conn_id: str) -> None:
        with self._lock:
            data = self._load()
            if conn_id not in data:
                raise KeyError(conn_id)
            del data[conn_id]
            self._save(data)

    def connector(self, conn_id: str) -> Connector:
        raw = self.get_raw(conn_id)
        return self.registry.create(raw["type"], raw["config"])
