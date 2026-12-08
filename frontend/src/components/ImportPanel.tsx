import { useEffect, useRef, useState } from "react";
import { api, fmt, formatBytes, uploadFile, type CsvOptions, type Dataset, type Job, type SniffResult } from "../api";
import { useJob } from "../hooks";
import { JobProgress } from "./JobProgress";

type Source = { upload_id?: string; server_path?: string; name: string; size: number };

const DELIMS: [string, string][] = [
  [",", "Komma ,"],
  [";", "Semikolon ;"],
  ["\t", "Tabulator"],
  ["|", "Pipe |"],
];

const delimLabel = (d: string) => DELIMS.find(([v]) => v === d)?.[1] ?? JSON.stringify(d);

// Optionen enthalten nur ausdrückliche Vorgaben; nicht gesetzte Werte erkennt der Server
// bei jeder Änderung neu (z. B. passt sich die Anführungszeichen-Erkennung an ein neu
// gewähltes Trennzeichen an).
const INITIAL: CsvOptions = { encoding: "utf-8" };

export function ImportPanel({ onImported }: { onImported: (datasetId: string) => void }) {
  const [source, setSource] = useState<Source | null>(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [options, setOptions] = useState<CsvOptions>(INITIAL);
  const [sniffed, setSniffed] = useState<SniffResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const [serverFiles, setServerFiles] = useState<{ path: string; size: number }[]>([]);
  const requestSeq = useRef(0);

  useEffect(() => {
    api.get<{ path: string; size: number }[]>("/server-files").then(setServerFiles).catch(() => {});
  }, []);

  // Vorschau neu laden, sobald Datei oder Optionen sich ändern. Antworten älterer
  // Anfragen werden verworfen, damit die Ansicht immer zu den aktuellen Optionen passt.
  useEffect(() => {
    if (!source) return;
    const seq = ++requestSeq.current;
    setLoading(true);
    setError(null);
    api
      .post<SniffResult>("/sniff", { upload_id: source.upload_id, server_path: source.server_path, options })
      .then((res) => {
        if (seq !== requestSeq.current) return;
        setSniffed(res);
        setError(res.error ? `Vorschau mit diesen Einstellungen nicht lesbar: ${res.error}` : null);
      })
      .catch((e) => {
        if (seq !== requestSeq.current) return;
        setSniffed(null);
        setError(String((e as Error).message));
      })
      .finally(() => seq === requestSeq.current && setLoading(false));
  }, [source, options]);

  const job = useJob(jobId, (j: Job) => {
    if (j.status === "done" && datasetId) onImported(datasetId);
  });

  const onFile = async (file: File) => {
    setError(null);
    setSniffed(null);
    setSource(null);
    setUploadPct(0);
    try {
      const up = await uploadFile(file, setUploadPct);
      setOptions(INITIAL);
      setName(up.filename);
      setSource({ upload_id: up.upload_id, name: up.filename, size: up.size });
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setUploadPct(null);
    }
  };

  const onServerFile = (path: string) => {
    const f = serverFiles.find((x) => x.path === path);
    if (!f) return;
    setSniffed(null);
    setOptions(INITIAL);
    setName(f.path.split("/").pop() || f.path);
    setSource({ server_path: f.path, name: f.path, size: f.size });
  };

  const update = (patch: Partial<CsvOptions>) => setOptions((o) => ({ ...o, ...patch }));

  const startImport = async () => {
    if (!source) return;
    setError(null);
    try {
      const res = await api.post<{ dataset: Dataset; job: Job }>("/datasets", {
        upload_id: source.upload_id,
        server_path: source.server_path,
        name,
        options,
      });
      setDatasetId(res.dataset.id);
      setJobId(res.job.id);
    } catch (e) {
      setError(String((e as Error).message));
    }
  };

  const importing = jobId && job?.status !== "failed";
  const det = sniffed?.detected;
  const found = new Map((det?.enclosures ?? []).map((e) => [e.key, e.fields]));
  const encLabel = (key: string) =>
    key === "" ? "keine" : sniffed?.enclosure_options.find((o) => o.key === key)?.label ?? key;

  return (
    <div className="card">
      <h2>Datei importieren</h2>
      <div className="row">
        <label className="file-btn">
          Datei auswählen…
          <input
            type="file"
            accept=".csv,.tsv,.txt,.dat,.psv,text/csv"
            onChange={(e) => e.target.files?.[0] && onFile(e.target.files[0])}
            disabled={!!importing}
          />
        </label>
        {serverFiles.length > 0 && (
          <select value="" onChange={(e) => onServerFile(e.target.value)} disabled={!!importing}>
            <option value="">… oder Datei vom Server</option>
            {serverFiles.map((f) => (
              <option key={f.path} value={f.path}>
                {f.path} ({formatBytes(f.size)})
              </option>
            ))}
          </select>
        )}
        {source && (
          <span className="muted">
            {source.name} · {formatBytes(source.size)}
          </span>
        )}
      </div>
      {uploadPct != null && (
        <div className="job">
          <div className="job-label">Upload · {Math.round(uploadPct * 100)} %</div>
          <div className="bar">
            <div style={{ width: `${uploadPct * 100}%` }} />
          </div>
        </div>
      )}

      {source && (
        <>
          <div className="row options">
            <label>
              Trennzeichen
              <select
                value={options.delimiter ?? ""}
                onChange={(e) => update({ delimiter: e.target.value || null })}
                disabled={!!importing}
              >
                <option value="">Automatisch{det && !options.delimiter ? ` (${delimLabel(det.delimiter)})` : ""}</option>
                {DELIMS.map(([v, l]) => (
                  <option key={l} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Anführungszeichen
              <select
                value={options.enclosure ?? "auto"}
                onChange={(e) => update({ enclosure: e.target.value === "auto" ? null : e.target.value })}
                disabled={!!importing}
              >
                <option value="auto">
                  Automatisch{det && options.enclosure == null ? ` (${encLabel(det.enclosure)})` : ""}
                </option>
                <option value="">Keine</option>
                {(sniffed?.enclosure_options ?? []).map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                    {found.has(o.key) ? ` · ${fmt.format(found.get(o.key)!)} Felder erkannt` : ""}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Kopfzeile
              <select
                value={options.header == null ? "" : String(options.header)}
                onChange={(e) => update({ header: e.target.value === "" ? null : e.target.value === "true" })}
                disabled={!!importing}
              >
                <option value="">
                  Automatisch{det && options.header == null ? ` (${det.header ? "ja" : "nein"})` : ""}
                </option>
                <option value="true">Ja</option>
                <option value="false">Nein</option>
              </select>
            </label>
            <label>
              Zeichensatz
              <select value={options.encoding} onChange={(e) => update({ encoding: e.target.value })} disabled={!!importing}>
                <option value="utf-8">UTF-8</option>
                <option value="latin-1">Latin-1 / Windows-1252</option>
                <option value="utf-16">UTF-16</option>
              </select>
            </label>
            <label>
              Zeilen überspringen
              <input
                type="number"
                min={0}
                value={options.skip_rows ?? ""}
                onChange={(e) => update({ skip_rows: e.target.value === "" ? null : Number(e.target.value) })}
                disabled={!!importing}
              />
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={!!options.ignore_errors}
                onChange={(e) => update({ ignore_errors: e.target.checked })}
                disabled={!!importing}
              />
              Defekte Zeilen überspringen
            </label>
          </div>
          {error && <div className="alert error">{error}</div>}
          <h3>
            Vorschau{sniffed && sniffed.rows.length > 0 && ` (erste ${sniffed.rows.length} Zeilen, ${sniffed.columns.length} Spalten)`}
            {loading && <span className="muted"> · wird aktualisiert…</span>}
          </h3>
          {sniffed && sniffed.columns.length > 0 && (
            <div className={`table-wrap preview ${loading ? "stale" : ""}`}>
              <table>
                <thead>
                  <tr>
                    {sniffed.columns.map((c, i) => (
                      <th key={i}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {sniffed.rows.map((r, i) => (
                    <tr key={i}>
                      {r.map((v, j) => (
                        <td key={j} className={v == null ? "null" : ""}>
                          {v ?? ""}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="row">
            <label>
              Name
              <input value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <button className="primary" onClick={startImport} disabled={!!importing || loading || !sniffed || !!sniffed.error}>
              Importieren
            </button>
          </div>
          <JobProgress job={job} label="Import" />
        </>
      )}
      {!source && error && <div className="alert error">{error}</div>}
    </div>
  );
}
