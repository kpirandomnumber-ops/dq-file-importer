"""Generischer SQL-Connector über SQLAlchemy (PostgreSQL, MySQL, SQL Server, Oracle, SQLite …).

Der passende Datenbanktreiber muss installiert sein, z. B. ``psycopg`` für PostgreSQL.
"""
from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, Field

from ..mapping import TargetField, TargetSchema
from .base import Connector, ConnectorError, WriteResult


class SqlConfig(BaseModel):
    url: str = Field(
        ...,
        title="Verbindungs-URL",
        description="SQLAlchemy-URL, z. B. postgresql+psycopg://user:pass@host/db",
        json_schema_extra={"secret": True},
    )
    db_schema: str | None = Field(None, title="Schema", description="Datenbankschema (optional)")
    batch_size: int = Field(5000, ge=100, le=100000, title="Batchgröße", description="Zeilen pro Insert-Batch")


_TYPE_MAP: dict[str, Any] = {
    "string": sa.Text,
    "integer": sa.BigInteger,
    "decimal": sa.Float,
    "boolean": sa.Boolean,
    "date": sa.Date,
    "timestamp": sa.DateTime,
}


def _from_sa_type(t: sa.types.TypeEngine) -> str:
    try:
        py = t.python_type
    except NotImplementedError:
        return "string"
    import datetime
    import decimal

    if py is bool:
        return "boolean"
    if py is int:
        return "integer"
    if py in (float, decimal.Decimal):
        return "decimal"
    if py is datetime.datetime:
        return "timestamp"
    if py is datetime.date:
        return "date"
    return "string"


class SqlConnector(Connector):
    type = "sql"
    label = "SQL-Datenbank"
    description = "Schreibt in eine Tabelle einer relationalen Datenbank (SQLAlchemy)."
    Config = SqlConfig
    provides_schema = True

    config: SqlConfig

    def _engine(self) -> sa.Engine:
        try:
            return sa.create_engine(self.config.url, pool_pre_ping=True)
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(f"Ungültige Verbindung: {exc}") from exc

    def test(self) -> str:
        eng = self._engine()
        try:
            with eng.connect() as con:
                con.execute(sa.text("SELECT 1"))
            return f"Verbunden mit {eng.dialect.name}"
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(str(exc)) from exc
        finally:
            eng.dispose()

    def list_targets(self) -> list[str]:
        eng = self._engine()
        try:
            return sorted(sa.inspect(eng).get_table_names(schema=self.config.db_schema))
        finally:
            eng.dispose()

    def get_schema(self, target: str) -> TargetSchema | None:
        eng = self._engine()
        try:
            insp = sa.inspect(eng)
            if not insp.has_table(target, schema=self.config.db_schema):
                return None
            fields = []
            for col in insp.get_columns(target, schema=self.config.db_schema):
                ftype = _from_sa_type(col["type"])
                length = getattr(col["type"], "length", None)
                fields.append(TargetField(
                    name=col["name"],
                    type=ftype,
                    required=(
                        not col.get("nullable", True)
                        and col.get("default") is None
                        and col.get("autoincrement") is not True
                    ),
                    max_length=length if ftype == "string" and isinstance(length, int) else None,
                    description=col.get("comment"),
                ))
            return TargetSchema(name=target, fields=fields)
        finally:
            eng.dispose()

    def write(self, target, schema, batches, mode, on_progress):
        eng = self._engine()
        md = sa.MetaData(schema=self.config.db_schema)
        try:
            insp = sa.inspect(eng)
            exists = insp.has_table(target, schema=self.config.db_schema)
            with eng.begin() as con:
                if exists and mode == "replace":
                    table = sa.Table(target, md, autoload_with=con)
                    con.execute(table.delete())
                elif exists:
                    table = sa.Table(target, md, autoload_with=con)
                else:
                    table = sa.Table(
                        target, md,
                        *[sa.Column(f.name, _TYPE_MAP[f.type]() if f.type != "string" or not f.max_length
                                    else sa.String(f.max_length), nullable=not f.required)
                          for f in schema.fields],
                    )
                    table.create(con)
                names = [f.name for f in schema.fields]
                missing = [n for n in names if n not in table.c]
                if missing:
                    raise ConnectorError(f"Spalten fehlen in Zieltabelle: {', '.join(missing)}")
                written = 0
                for batch in batches:
                    if not batch:
                        continue
                    con.execute(table.insert(), [dict(zip(names, r)) for r in batch])
                    written += len(batch)
                    on_progress(written)
            return WriteResult(rows_written=written, target=target)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(str(exc)) from exc
        finally:
            eng.dispose()
