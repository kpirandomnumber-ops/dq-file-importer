"""FastAPI-Anwendung: REST-API unter /api, gebautes Frontend unter /."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Settings, get_settings
from .connectors import ConnectionStore, ConnectorError, ConnectorRegistry
from .export import ExportRequest, run_export
from .importer import CsvOptions, run_import, sniff
from .jobs import JobManager
from .mapping import (
    Mapping, MappingError, MappingStore, TargetField, TargetSchema, auto_map, preview, validate,
)
from .profiling import run_profile
from .query import QueryError, QueryRequest, cell_issues, run_query
from .storage import DatasetNotFound, DatasetStore


class Services:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.store = DatasetStore(settings)
        self.jobs = JobManager(settings.max_workers)
        self.registry = ConnectorRegistry()
        self.connections = ConnectionStore(settings.connections_file, self.registry)
        self.mappings = MappingStore(settings.mappings_dir)

    def close(self) -> None:
        self.jobs.shutdown()
        self.store.close_all()


# --- Request-Modelle ------------------------------------------------------
class SniffRequest(BaseModel):
    upload_id: str | None = None
    server_path: str | None = None
    options: CsvOptions = CsvOptions()


class CreateDatasetRequest(SniffRequest):
    name: str | None = None


class ConnectionRequest(BaseModel):
    name: str
    type: str
    config: dict[str, Any]


class AutoMapRequest(BaseModel):
    target_schema: TargetSchema


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.ensure_dirs()
    svc = Services(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        svc.close()

    app = FastAPI(title="DQ File Importer", version="0.1.0", lifespan=lifespan)
    app.state.services = svc
    api = APIRouter(prefix="/api")

    # --- Hilfen --------------------------------------------------------
    def dataset_or_404(dataset_id: str) -> dict:
        try:
            return svc.store.get(dataset_id)
        except DatasetNotFound:
            raise HTTPException(404, "Datensatz nicht gefunden") from None

    def ready_dataset(dataset_id: str) -> dict:
        meta = dataset_or_404(dataset_id)
        if meta["status"] != "ready":
            raise HTTPException(409, f"Datensatz ist nicht bereit (Status: {meta['status']})")
        return meta

    def resolve_source(req: SniffRequest) -> tuple[Path, bool]:
        """Gibt (Pfad, ist_upload) zurück."""
        if req.upload_id:
            if not req.upload_id.isalnum():
                raise HTTPException(400, "Ungültige Upload-ID")
            p = settings.uploads_dir / req.upload_id
            if not p.exists():
                raise HTTPException(404, "Upload nicht gefunden")
            return p, True
        if req.server_path:
            if not settings.import_dir:
                raise HTTPException(403, "Server-Import ist nicht aktiviert (DQI_IMPORT_DIR)")
            p = (settings.import_dir / req.server_path).resolve()
            if not p.is_relative_to(settings.import_dir) or not p.is_file():
                raise HTTPException(404, "Datei nicht gefunden")
            return p, False
        raise HTTPException(400, "upload_id oder server_path angeben")

    # --- System ----------------------------------------------------------
    @api.get("/health")
    def health() -> dict:
        return {"status": "ok", "server_import": settings.import_dir is not None}

    # --- Upload & Import -----------------------------------------------
    @api.put("/uploads")
    async def upload(request: Request, filename: str = "upload.csv") -> dict:
        """Streamt den Request-Body direkt auf die Platte (für Dateien im GB-Bereich)."""
        upload_id = uuid.uuid4().hex
        path = settings.uploads_dir / upload_id
        size = 0
        with path.open("wb") as fh:
            async for chunk in request.stream():
                fh.write(chunk)
                size += len(chunk)
        (settings.uploads_dir / f"{upload_id}.name").write_text(Path(filename).name, encoding="utf-8")
        return {"upload_id": upload_id, "filename": Path(filename).name, "size": size}

    @api.get("/server-files")
    def server_files() -> list[dict]:
        if not settings.import_dir:
            return []
        out = []
        for p in sorted(settings.import_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".csv", ".tsv", ".txt", ".dat", ".psv", ".gz"):
                out.append({"path": str(p.relative_to(settings.import_dir)), "size": p.stat().st_size})
        return out

    @api.post("/sniff")
    def sniff_file(req: SniffRequest) -> dict:
        path, _ = resolve_source(req)
        try:
            return sniff(path, req.options)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, f"Datei konnte nicht gelesen werden: {exc}") from exc

    @api.get("/datasets")
    def list_datasets() -> list[dict]:
        return svc.store.list()

    @api.post("/datasets", status_code=202)
    def create_dataset(req: CreateDatasetRequest) -> dict:
        path, is_upload = resolve_source(req)
        if is_upload:
            name_file = settings.uploads_dir / f"{req.upload_id}.name"
            filename = name_file.read_text(encoding="utf-8") if name_file.exists() else "upload"
        else:
            filename = Path(req.server_path or "").name
        meta = svc.store.create(
            req.name or filename,
            {"filename": filename, "size": path.stat().st_size, "kind": "upload" if is_upload else "server"},
        )
        dsid = meta["id"]

        def task(ctx):
            res = run_import(ctx, svc.store, dsid, path, req.options, delete_source=is_upload)
            if is_upload:
                (settings.uploads_dir / f"{req.upload_id}.name").unlink(missing_ok=True)
            svc.jobs.submit("profile", lambda c: run_profile(c, svc.store, dsid), dataset_id=dsid)
            return res

        job = svc.jobs.submit("import", task, dataset_id=dsid)
        return {"dataset": meta, "job": job.to_dict()}

    @api.get("/datasets/{dataset_id}")
    def get_dataset(dataset_id: str) -> dict:
        return dataset_or_404(dataset_id)

    @api.delete("/datasets/{dataset_id}", status_code=204)
    def delete_dataset(dataset_id: str) -> None:
        try:
            svc.store.delete(dataset_id)
        except DatasetNotFound:
            raise HTTPException(404, "Datensatz nicht gefunden") from None

    # --- Ansicht ---------------------------------------------------------
    @api.post("/datasets/{dataset_id}/query")
    def query(dataset_id: str, req: QueryRequest, issues: bool = True) -> dict:
        meta = ready_dataset(dataset_id)
        profile = svc.store.get_profile(dataset_id)
        try:
            with svc.store.cursor(dataset_id) as cur:
                result = run_query(cur, req, meta["columns"], profile)
                if issues:
                    result["issues"] = cell_issues(
                        cur, [r["row"] for r in result["rows"]], result["columns"], profile
                    )
            return result
        except QueryError as exc:
            raise HTTPException(400, str(exc)) from exc

    # --- Analyse ---------------------------------------------------------
    @api.get("/datasets/{dataset_id}/profile")
    def get_profile(dataset_id: str) -> dict:
        ready_dataset(dataset_id)
        profile = svc.store.get_profile(dataset_id)
        if profile is None:
            raise HTTPException(404, "Analyse noch nicht vorhanden")
        return profile

    @api.post("/datasets/{dataset_id}/profile", status_code=202)
    def start_profile(dataset_id: str) -> dict:
        ready_dataset(dataset_id)
        return svc.jobs.submit(
            "profile", lambda c: run_profile(c, svc.store, dataset_id), dataset_id=dataset_id
        ).to_dict()

    # --- Jobs ------------------------------------------------------------
    @api.get("/jobs")
    def list_jobs(dataset_id: str | None = None) -> list[dict]:
        return [j.to_dict() for j in svc.jobs.list(dataset_id)]

    @api.get("/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        job = svc.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Job nicht gefunden")
        return job.to_dict()

    # --- Connectoren -----------------------------------------------------
    @api.get("/connector-types")
    def connector_types() -> list[dict]:
        return svc.registry.types()

    @api.get("/connections")
    def list_connections() -> list[dict]:
        return svc.connections.list()

    def _upsert_connection(conn_id: str | None, req: ConnectionRequest) -> dict:
        try:
            return svc.connections.upsert(conn_id, req.name, req.type, dict(req.config))
        except (ConnectorError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/connections", status_code=201)
    def create_connection(req: ConnectionRequest) -> dict:
        return _upsert_connection(None, req)

    @api.put("/connections/{conn_id}")
    def update_connection(conn_id: str, req: ConnectionRequest) -> dict:
        connection_or_404(conn_id)
        return _upsert_connection(conn_id, req)

    @api.delete("/connections/{conn_id}", status_code=204)
    def delete_connection(conn_id: str) -> None:
        connection_or_404(conn_id)
        svc.connections.delete(conn_id)

    def connection_or_404(conn_id: str) -> dict:
        try:
            return svc.connections.get(conn_id)
        except KeyError:
            raise HTTPException(404, "Verbindung nicht gefunden") from None

    @api.post("/connections/{conn_id}/test")
    def test_connection(conn_id: str) -> dict:
        connection_or_404(conn_id)
        try:
            return {"ok": True, "message": svc.connections.connector(conn_id).test()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}

    @api.get("/connections/{conn_id}/targets")
    def list_targets(conn_id: str) -> list[str]:
        connection_or_404(conn_id)
        try:
            return svc.connections.connector(conn_id).list_targets()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, str(exc)) from exc

    @api.get("/connections/{conn_id}/targets/{target}/schema")
    def target_schema(conn_id: str, target: str) -> TargetSchema:
        connection_or_404(conn_id)
        try:
            schema = svc.connections.connector(conn_id).get_schema(target)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, str(exc)) from exc
        if schema is None:
            raise HTTPException(404, "Für dieses Ziel ist kein Schema verfügbar")
        return schema

    # --- Mappings --------------------------------------------------------
    @api.get("/mappings")
    def list_mappings() -> list[Mapping]:
        return svc.mappings.list()

    @api.get("/mappings/{mapping_id}")
    def get_mapping(mapping_id: str) -> Mapping:
        try:
            return svc.mappings.get(mapping_id)
        except KeyError:
            raise HTTPException(404, "Mapping nicht gefunden") from None

    @api.post("/mappings", status_code=201)
    def create_mapping(m: Mapping) -> Mapping:
        m.id = None
        return svc.mappings.save(m)

    @api.put("/mappings/{mapping_id}")
    def update_mapping(mapping_id: str, m: Mapping) -> Mapping:
        get_mapping(mapping_id)
        m.id = mapping_id
        return svc.mappings.save(m)

    @api.delete("/mappings/{mapping_id}", status_code=204)
    def delete_mapping(mapping_id: str) -> None:
        get_mapping(mapping_id)
        svc.mappings.delete(mapping_id)

    @api.get("/datasets/{dataset_id}/suggested-schema")
    def suggested_schema(dataset_id: str) -> TargetSchema:
        """Zielschema-Vorschlag aus den Spalten und der Typerkennung der Analyse."""
        meta = ready_dataset(dataset_id)
        profile = svc.store.get_profile(dataset_id) or {"columns": []}
        types = {c["name"]: c for c in profile["columns"]}
        type_map = {"integer": "integer", "decimal": "decimal", "boolean": "boolean",
                    "date": "date", "timestamp": "timestamp"}
        fields = []
        for col in meta["columns"]:
            p = types.get(col)
            ftype = type_map.get(p["inferred_type"], "string") if p else "string"
            if p and ftype == "integer" and p.get("leading_zero"):
                ftype = "string"  # führende Nullen erhalten (PLZ, Nummern)
            fields.append(TargetField(
                name=col,
                type=ftype,
                required=bool(p and p["issues"]["empty"] == 0),
            ))
        return TargetSchema(name=meta["name"], fields=fields)

    @api.post("/datasets/{dataset_id}/automap")
    def automap(dataset_id: str, req: AutoMapRequest) -> list[dict]:
        meta = ready_dataset(dataset_id)
        profile = svc.store.get_profile(dataset_id)
        return [fm.model_dump() for fm in auto_map(req.target_schema, meta["columns"], profile)]

    @api.post("/datasets/{dataset_id}/mapping/validate")
    def validate_mapping(dataset_id: str, m: Mapping) -> dict:
        meta = ready_dataset(dataset_id)
        try:
            with svc.store.cursor(dataset_id) as cur:
                return validate(cur, m, meta["columns"])
        except MappingError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/datasets/{dataset_id}/mapping/preview")
    def preview_mapping(dataset_id: str, m: Mapping, limit: int = 50) -> dict:
        meta = ready_dataset(dataset_id)
        try:
            with svc.store.cursor(dataset_id) as cur:
                return preview(cur, m, meta["columns"], min(limit, 500))
        except MappingError as exc:
            raise HTTPException(400, str(exc)) from exc

    # --- Export ----------------------------------------------------------
    @api.post("/datasets/{dataset_id}/export", status_code=202)
    def export(dataset_id: str, req: ExportRequest) -> dict:
        ready_dataset(dataset_id)
        mapping = get_mapping(req.mapping_id)
        connection_or_404(req.connection_id)
        return svc.jobs.submit(
            "export",
            lambda c: run_export(c, svc.store, svc.connections, dataset_id, mapping, req),
            dataset_id=dataset_id,
        ).to_dict()

    app.include_router(api)

    # --- Frontend --------------------------------------------------------
    dist = settings.frontend_dist
    if dist.exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            file = (dist / path).resolve()
            if path and file.is_file() and file.is_relative_to(dist):
                return FileResponse(file)
            return FileResponse(dist / "index.html")

    return app


# Start: uvicorn app.main:create_app --factory
