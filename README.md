# DQ File Importer

Web-Anwendung zum Einlesen, Betrachten, Prüfen und Weiterleiten tabellarischer Dateien
(CSV, TSV und ähnliche). Ausgelegt auf Dateien im GB-Bereich und auf den Betrieb als
Server, läuft aber genauso lokal.

## Funktionen

- **Import**: Upload per Browser (gestreamt, mit Fortschritt) oder direkt aus einem
  Serververzeichnis. Trennzeichen, Kopfzeile und Zeichensatz werden erkannt und können
  vor dem Import mit Vorschau angepasst werden. Defekte Zeilen lassen sich überspringen.
- **Anführungszeichen in allen Sprachvarianten**: feldumschließende Anführungszeichen
  werden erkannt, auch typografische wie „…“, “…”, ‚…‘, «…», »…«, ‹…›, ”…”, 「…」, 『…』
  und Vollbreite-Varianten. Trennzeichen und Anführungszeichen werden gemeinsam erkannt;
  Trennzeichen innerhalb umschlossener Felder bleiben Teil des Werts. In der Vorschau lässt
  sich das Paar per Auswahlliste festlegen; alle nicht festgelegten Optionen werden bei
  jeder Änderung neu erkannt.
- **Tabellenansicht**: serverseitig paginiert, Sortierung (auch mehrspaltig, numerisch
  bei Zahlenspalten), Filter pro Spalte, Volltextsuche, Markierung auffälliger Zellen.
- **Datenqualitäts-Analyse** pro Spalte über *alle* Zeilen: erkannter Typ, leere Felder,
  Leerzeichen am Rand, Werte mit abweichendem Typ, abweichende Formate (Musteranalyse),
  numerische Ausreißer (IQR), häufigste Werte und Formate. Jede Auffälligkeit ist direkt
  als Filter in der Tabelle abrufbar.
- **Generisches Mapping** auf ein frei definierbares Zieldatenmodell: Schema aus den
  Dateispalten vorschlagen, aus einem Ziel lesen (z. B. DB-Tabelle) oder manuell anlegen.
  Zuordnung mit Transformationen (Trim, Dezimalkomma, Datumsformat, Ersetzen, Standardwert …),
  Validierung über alle Zeilen mit Fehlerbericht und Vorschau. Mappings sind speicherbar.
- **Connectoren** für den Export, konfigurierbar in der Oberfläche:
  - Datei (CSV, Parquet, JSON Lines)
  - SQL-Datenbank über SQLAlchemy (PostgreSQL, MySQL, SQL Server, Oracle, SQLite …)
  - eigene Connectoren als Plugin (siehe unten)

## Architektur

```
Browser (React + TypeScript)
   │  REST /api
FastAPI ── Jobs (Hintergrund-Threads: Import, Analyse, Export)
   │
   ├─ DuckDB je Datensatz (data/datasets/<id>/data.duckdb)
   │     alle Spalten als Text → Rohwerte bleiben erhalten, Typen erst im Mapping
   ├─ Mapping → wird in DuckDB-SQL übersetzt (Validierung/Export ohne Python-Schleifen)
   └─ Connector-Registry → Datei / SQL / Plugins
```

DuckDB verarbeitet Dateien, die größer als der Arbeitsspeicher sind, und parallelisiert
über alle Kerne. Typografische Anführungszeichen kann DuckDB nicht direkt lesen; solche
Dateien werden vorher gestreamt in Standard-CSV umgeschrieben (ca. 20–25 MB/s, also
rund 45 s je GB zusätzlich). Richtwert auf 4 Kernen: 800 MB / 10 Mio. Zeilen in ca. 17 s importiert,
vollständige Analyse (8 Spalten) ca. 45 s, gefilterte und sortierte Seite < 1 s.

| Pfad | Inhalt |
| --- | --- |
| `backend/app/importer.py` | CSV-Erkennung und Import |
| `backend/app/quotes.py` | Erkennung und Vereinheitlichung von Anführungszeichen |
| `backend/app/query.py` | Paging, Filter, Sortierung, Zellmarkierungen |
| `backend/app/profiling.py` | Datenqualitäts-Analyse |
| `backend/app/mapping.py` | Zielschema, Mapping, Validierung |
| `backend/app/connectors/` | Connector-Schnittstelle und Implementierungen |
| `backend/app/export.py` | Export-Job |
| `frontend/src/` | Web-Oberfläche |

## Starten

### Mit Docker

```bash
docker compose up --build
# http://localhost:8000
```

Große Dateien in `./import` ablegen, dann sind sie in der Oberfläche unter
„Datei vom Server“ wählbar, ohne Upload.

### Lokal (Entwicklung)

Voraussetzungen: Python ≥ 3.11, Node.js ≥ 20.

```bash
# Backend
python -m venv .venv && source .venv/bin/activate
pip install -e "./backend[dev]"
cd backend && uvicorn app.main:create_app --factory --reload --port 8000

# Frontend (zweites Terminal), mit Proxy auf das Backend
cd frontend && npm install && npm run dev
# http://localhost:5173
```

Für einen lokalen Einzelprozess `npm run build` im Frontend ausführen; das Backend
liefert dann `frontend/dist` unter http://localhost:8000 mit aus.

### Konfiguration (Umgebungsvariablen)

| Variable | Standard | Bedeutung |
| --- | --- | --- |
| `DQI_DATA_DIR` | `./data` | Datensätze, Mappings, Verbindungen |
| `DQI_IMPORT_DIR` | – | Serververzeichnis für Direktimport (leer = aus) |
| `DQI_MAX_WORKERS` | `2` | parallele Hintergrund-Jobs |
| `DQI_DUCKDB_MEMORY_LIMIT` | – | z. B. `4GB` |
| `DQI_FRONTEND_DIST` | `frontend/dist` | gebautes Frontend |

Für Datenbanktreiber das passende Paket installieren, z. B. `psycopg[binary]`
(PostgreSQL, im Docker-Image enthalten), `pymysql`, `pyodbc`, `oracledb`.

## Eigener Connector

```python
from app.connectors.base import Connector, WriteResult
from pydantic import BaseModel, Field

class MeinConfig(BaseModel):
    endpoint: str = Field(..., title="Endpoint")
    token: str = Field(..., title="Token", json_schema_extra={"secret": True})

class MeinConnector(Connector):
    type = "mein_backend"
    label = "Mein Backend"
    Config = MeinConfig

    def test(self) -> str: ...
    def list_targets(self) -> list[str]: ...
    def get_schema(self, target): ...          # optional: Zielschema liefern
    def write(self, target, schema, batches, mode, on_progress) -> WriteResult:
        n = 0
        for batch in batches:                  # Listen von Tupeln in Feldreihenfolge
            ...                                # senden
            n += len(batch); on_progress(n)
        return WriteResult(rows_written=n, target=target)
```

Registrierung im eigenen Paket über einen Entry Point:

```toml
[project.entry-points."dq_importer.connectors"]
mein_backend = "mein_paket.connector:MeinConnector"
```

Die Konfigurationsmaske in der Oberfläche wird automatisch aus dem Pydantic-Modell
erzeugt; Felder mit `secret` werden maskiert.

## Tests

```bash
cd backend && pytest
```

## Noch offen

- Anmeldung und Benutzerrechte für den Mehrbenutzerbetrieb
- Verschlüsselte Ablage von Zugangsdaten (aktuell `data/connections.json` im Klartext)
- Streaming-Connector (z. B. Kafka), sobald das Zielsystem feststeht
- Excel-Import, verteilte Job-Queue für mehrere Serverinstanzen
