"""Export: gemappte Daten über einen Connector ins Ziel schreiben."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from .connectors import ConnectionStore
from .jobs import JobContext
from .mapping import Mapping, compile_fields, select_sql, validate
from .storage import DatasetStore


class ExportRequest(BaseModel):
    mapping_id: str
    connection_id: str
    target: str
    mode: Literal["append", "replace"] = "append"
    # skip_invalid: fehlerhafte Zeilen auslassen; abort: bei Fehlern nicht exportieren
    on_error: Literal["skip_invalid", "abort"] = "abort"


def run_export(
    ctx: JobContext,
    store: DatasetStore,
    connections: ConnectionStore,
    dataset_id: str,
    mapping: Mapping,
    req: ExportRequest,
) -> dict:
    meta = store.get(dataset_id)
    columns = meta["columns"]
    connector = connections.connector(req.connection_id)
    with store.cursor(dataset_id) as cur:
        ctx.progress(None, "Validierung läuft")
        report = validate(cur, mapping, columns, sample=5)
        if report["invalid_rows"] and req.on_error == "abort":
            raise ValueError(
                f"{report['invalid_rows']} fehlerhafte Zeilen. Fehler beheben oder "
                "'fehlerhafte Zeilen überspringen' wählen."
            )
        compiled = compile_fields(mapping, columns)
        sql = select_sql(compiled, only_valid=req.on_error == "skip_invalid")
        expected = report["valid_rows"] if req.on_error == "skip_invalid" else report["total"]

        def on_progress(n: int) -> None:
            ctx.progress(n / expected if expected else None, f"{n:,} von {expected:,} Zeilen geschrieben")

        ctx.progress(0, "Export läuft")
        result = connector.write_from_duckdb(
            cur, sql, req.target, mapping.target_schema, req.mode, on_progress
        )
        if result is None:
            batch_size = getattr(connector.config, "batch_size", 5000)
            rel = cur.execute(sql)

            def batches():
                while True:
                    rows = rel.fetchmany(batch_size)
                    if not rows:
                        return
                    yield rows

            result = connector.write(req.target, mapping.target_schema, batches(), req.mode, on_progress)
    return {
        "rows_written": result.rows_written,
        "target": result.target,
        "skipped_rows": report["invalid_rows"] if req.on_error == "skip_invalid" else 0,
    }
