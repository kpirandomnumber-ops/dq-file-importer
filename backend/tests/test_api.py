import sqlite3

from conftest import SAMPLE


def wait(client, job_id):
    job = client.services.jobs.wait(job_id, timeout=30)
    assert job.status == "done", job.error
    return job


def import_sample(client, text=SAMPLE):
    r = client.put("/api/uploads", params={"filename": "kunden.csv"}, content=text.encode())
    assert r.status_code == 200
    up = r.json()
    assert up["size"] == len(text.encode())
    r = client.post("/api/sniff", json={"upload_id": up["upload_id"]})
    assert r.status_code == 200, r.text
    sn = r.json()
    assert sn["detected"]["delimiter"] == ";"
    r = client.post("/api/datasets", json={"upload_id": up["upload_id"]})
    assert r.status_code == 202, r.text
    body = r.json()
    wait(client, body["job"]["id"])
    dsid = body["dataset"]["id"]
    # Analyse-Job wird automatisch nach dem Import gestartet
    for j in client.get("/api/jobs", params={"dataset_id": dsid}).json():
        if j["kind"] == "profile":
            wait(client, j["id"])
    return dsid


def test_import_query_and_profile(client):
    dsid = import_sample(client)
    meta = client.get(f"/api/datasets/{dsid}").json()
    assert meta["status"] == "ready"
    assert meta["row_count"] == 10
    assert meta["columns"] == ["id", "name", "plz", "betrag", "datum", "aktiv"]

    prof = {c["name"]: c for c in client.get(f"/api/datasets/{dsid}/profile").json()["columns"]}
    assert prof["id"]["inferred_type"] == "integer"
    assert prof["name"]["issues"]["empty"] == 1
    assert prof["name"]["issues"]["whitespace"] == 1
    assert prof["betrag"]["inferred_type"] == "decimal"
    assert prof["betrag"]["issues"]["type_mismatch"] == 1  # "abc"
    assert prof["betrag"]["issues"]["outlier"] == 1  # 9999
    assert prof["datum"]["inferred_type"] == "date"
    assert prof["datum"]["issues"]["type_mismatch"] == 1  # "kein datum"
    assert prof["aktiv"]["inferred_type"] == "boolean"

    # Paging + numerische Sortierung
    r = client.post(f"/api/datasets/{dsid}/query",
                    json={"sort": [{"column": "id", "direction": "desc"}], "limit": 3, "offset": 0})
    assert r.status_code == 200, r.text
    q = r.json()
    assert q["total"] == 10
    assert [row["values"][0] for row in q["rows"]] == ["10", "9", "8"]

    # Filter
    r = client.post(f"/api/datasets/{dsid}/query",
                    json={"filters": [{"column": "betrag", "op": "issue", "value": "outlier"}]})
    assert [row["values"][1] for row in r.json()["rows"]] == ["Dora"]
    r = client.post(f"/api/datasets/{dsid}/query",
                    json={"filters": [{"column": "name", "op": "contains", "value": "AN"}]})
    assert {row["values"][1] for row in r.json()["rows"]} == {"Anna", "Hans"}
    r = client.post(f"/api/datasets/{dsid}/query",
                    json={"filters": [{"column": "id", "op": "gt", "value": "8"}]})
    assert r.json()["total"] == 2
    r = client.post(f"/api/datasets/{dsid}/query", json={"search": "emil"})
    assert r.json()["total"] == 1

    # Zellmarkierungen
    r = client.post(f"/api/datasets/{dsid}/query", json={"limit": 10})
    issues = r.json()["issues"]
    assert "type_mismatch" in issues["6"]["betrag"]
    assert "outlier" in issues["5"]["betrag"]

    # ungültige Spalte
    r = client.post(f"/api/datasets/{dsid}/query", json={"sort": [{"column": "x"}]})
    assert r.status_code == 400


def _mapping(conn_target=None):
    return {
        "name": "Kunden",
        "target_schema": {"name": "kunden", "fields": [
            {"name": "kunden_id", "type": "integer", "required": True},
            {"name": "name", "type": "string", "required": True},
            {"name": "betrag", "type": "decimal"},
            {"name": "datum", "type": "date"},
            {"name": "aktiv", "type": "boolean"},
            {"name": "quelle", "type": "string"},
        ]},
        "fields": [
            {"target": "kunden_id", "source": "id"},
            {"target": "name", "source": "name", "transforms": [{"op": "trim"}]},
            {"target": "betrag", "source": "betrag", "transforms": [{"op": "decimal_comma"}]},
            {"target": "datum", "source": "datum", "transforms": [{"op": "date_format", "args": {"format": "%d.%m.%Y"}}]},
            {"target": "aktiv", "source": "aktiv"},
            {"target": "quelle", "constant": "csv-import"},
        ],
    }


def test_mapping_validate_and_export(client, tmp_path):
    dsid = import_sample(client)
    m = client.post("/api/mappings", json=_mapping()).json()
    assert m["id"]

    r = client.post(f"/api/datasets/{dsid}/mapping/validate", json=m)
    assert r.status_code == 200, r.text
    rep = r.json()
    errs = {(e["field"], e["type"]): e["count"] for e in rep["errors"]}
    assert errs[("betrag", "cast_failed")] == 1
    assert errs[("name", "required_missing")] == 1
    assert ("betrag", "required_missing") not in errs
    assert errs[("datum", "cast_failed")] == 1  # "kein datum"; ISO-Datum wird akzeptiert
    assert rep["invalid_rows"] == 3  # Zeile 4 hat zwei Fehler
    assert rep["valid_rows"] == 7

    r = client.post(f"/api/datasets/{dsid}/mapping/preview", json=m)
    pv = r.json()
    assert pv["columns"][0] == "kunden_id"
    assert pv["rows"][0] == [1, "Anna", 12.5, "2024-02-01", True, "csv-import"]
    assert pv["rows"][2][1] == "Carla"

    # Verbindung: SQLite über den generischen SQL-Connector
    db = tmp_path / "ziel.db"
    types = {t["type"] for t in client.get("/api/connector-types").json()}
    assert {"sql", "file"} <= types
    r = client.post("/api/connections", json={"name": "Test-DB", "type": "sql",
                                              "config": {"url": f"sqlite:///{db}"}})
    assert r.status_code == 201, r.text
    conn = r.json()
    assert conn["config"]["url"] == "••••••"
    assert client.post(f"/api/connections/{conn['id']}/test").json()["ok"]

    # abort bei Fehlern
    r = client.post(f"/api/datasets/{dsid}/export", json={
        "mapping_id": m["id"], "connection_id": conn["id"], "target": "kunden"})
    job = client.services.jobs.wait(r.json()["id"])
    assert job.status == "failed"

    r = client.post(f"/api/datasets/{dsid}/export", json={
        "mapping_id": m["id"], "connection_id": conn["id"], "target": "kunden",
        "on_error": "skip_invalid"})
    job = wait(client, r.json()["id"])
    assert job.result["rows_written"] == 7
    rows = sqlite3.connect(db).execute("SELECT kunden_id, name, betrag FROM kunden ORDER BY 1").fetchall()
    assert rows[0] == (1, "Anna", 12.5)
    assert len(rows) == 7

    # Schema aus der Zieltabelle lesen
    assert client.get(f"/api/connections/{conn['id']}/targets").json() == ["kunden"]
    sch = client.get(f"/api/connections/{conn['id']}/targets/kunden/schema").json()
    assert [f["name"] for f in sch["fields"]][:2] == ["kunden_id", "name"]
    assert sch["fields"][0]["type"] == "integer"

    # Secret bleibt beim Update erhalten
    r = client.put(f"/api/connections/{conn['id']}", json={"name": "Neu", "type": "sql",
                                                          "config": {"url": "••••••"}})
    assert r.status_code == 200
    assert client.post(f"/api/connections/{conn['id']}/test").json()["ok"]

    # Datei-Connector
    out = tmp_path / "out"
    fc = client.post("/api/connections", json={"name": "Export", "type": "file",
                                               "config": {"directory": str(out), "format": "csv"}}).json()
    r = client.post(f"/api/datasets/{dsid}/export", json={
        "mapping_id": m["id"], "connection_id": fc["id"], "target": "kunden",
        "mode": "replace", "on_error": "skip_invalid"})
    job = wait(client, r.json()["id"])
    text = (out / "kunden.csv").read_text()
    assert text.splitlines()[0] == "kunden_id;name;betrag;datum;aktiv;quelle"
    assert len(text.splitlines()) == 8


def test_suggested_schema_and_automap(client):
    dsid = import_sample(client)
    sch = client.get(f"/api/datasets/{dsid}/suggested-schema").json()
    types = {f["name"]: f["type"] for f in sch["fields"]}
    assert types["id"] == "integer" and types["betrag"] == "decimal"
    assert types["plz"] == "string"  # führende Nullen
    fm = {f["target"]: f for f in client.post(f"/api/datasets/{dsid}/automap", json={"target_schema": sch}).json()}
    assert [t["op"] for t in fm["betrag"]["transforms"]] == ["decimal_comma"]
    assert fm["datum"]["transforms"] == [{"op": "date_format", "args": {"format": "%d.%m.%Y"}}]
    assert [t["op"] for t in fm["name"]["transforms"]] == ["trim"]
    fm = client.post(f"/api/datasets/{dsid}/automap", json={"target_schema": {
        "name": "x", "fields": [{"name": "Name"}, {"name": "PLZ"}, {"name": "fehlt"}]}}).json()
    assert [f["source"] for f in fm] == ["name", "plz", None]


def test_server_import(client, settings):
    (settings.import_dir / "a.csv").write_text("x,y\n1,2\n3,4\n")
    assert client.get("/api/server-files").json()[0]["path"] == "a.csv"
    r = client.post("/api/datasets", json={"server_path": "a.csv"})
    wait(client, r.json()["job"]["id"])
    assert (settings.import_dir / "a.csv").exists()  # Serverdateien bleiben erhalten
    r = client.post("/api/datasets", json={"server_path": "../secret.csv"})
    assert r.status_code == 404


def test_delete_dataset(client):
    dsid = import_sample(client)
    assert client.delete(f"/api/datasets/{dsid}").status_code == 204
    assert client.get(f"/api/datasets/{dsid}").status_code == 404


def test_rare_patterns_on_larger_file(client):
    lines = ["plz;datum"] + [f"{10000 + i};{(i % 28) + 1:02d}.03.2024" for i in range(200)]
    lines += ["1234;2024-03-05", "ABCDE;05.03.2024"]
    dsid = import_sample(client, "\n".join(lines) + "\n")
    prof = {c["name"]: c for c in client.get(f"/api/datasets/{dsid}/profile").json()["columns"]}
    assert prof["plz"]["issues"]["rare_pattern"] == 2
    assert prof["plz"]["issues"]["type_mismatch"] == 1  # ABCDE
    assert prof["datum"]["issues"]["rare_pattern"] == 1
    r = client.post(f"/api/datasets/{dsid}/query",
                    json={"filters": [{"column": "plz", "op": "issue", "value": "rare_pattern"}]})
    assert sorted(row["values"][0] for row in r.json()["rows"]) == ["1234", "ABCDE"]
