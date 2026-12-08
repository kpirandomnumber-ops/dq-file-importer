"""Schnittstelle für Ziel-Connectoren.

Ein Connector beschreibt seine Konfiguration als Pydantic-Modell. Daraus erzeugt
die UI automatisch ein Formular (JSON-Schema); Felder mit
``json_schema_extra={"secret": True}`` werden maskiert.

Eigene Connectoren (z. B. für proprietäre Backends) erben von ``Connector`` und
werden über die Entry-Point-Gruppe ``dq_importer.connectors`` registriert.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, ClassVar, Iterable, Literal

from pydantic import BaseModel

from ..mapping import TargetSchema

WriteMode = Literal["append", "replace"]
Row = tuple[Any, ...]


class ConnectorError(RuntimeError):
    pass


@dataclass
class WriteResult:
    rows_written: int
    target: str
    details: dict[str, Any] | None = None


class Connector(ABC):
    #: Eindeutiger Typname, z. B. "sql"
    type: ClassVar[str]
    #: Anzeigename
    label: ClassVar[str]
    description: ClassVar[str] = ""
    #: Pydantic-Modell der Konfiguration
    Config: ClassVar[type[BaseModel]]
    #: Kann der Connector das Zielschema selbst liefern (z. B. aus einer DB-Tabelle)?
    provides_schema: ClassVar[bool] = False

    def __init__(self, config: BaseModel):
        self.config = config

    def test(self) -> str:
        """Verbindung prüfen. Gibt eine kurze Erfolgsmeldung zurück oder wirft ConnectorError."""
        return "OK"

    def list_targets(self) -> list[str]:
        """Verfügbare Ziele (Tabellen, Topics, ...)."""
        return []

    def get_schema(self, target: str) -> TargetSchema | None:
        """Zielschema eines bestehenden Ziels, falls verfügbar."""
        return None

    @abstractmethod
    def write(
        self,
        target: str,
        schema: TargetSchema,
        batches: Iterable[list[Row]],
        mode: WriteMode,
        on_progress: Callable[[int], None],
    ) -> WriteResult:
        """Schreibt die gemappten Zeilen (Reihenfolge der Spalten = schema.fields)."""

    def write_from_duckdb(
        self,
        cur: Any,
        select_sql: str,
        target: str,
        schema: TargetSchema,
        mode: WriteMode,
        on_progress: Callable[[int], None],
    ) -> WriteResult | None:
        """Optionaler Schnellpfad, der direkt aus DuckDB schreibt. None = nicht unterstützt."""
        return None
