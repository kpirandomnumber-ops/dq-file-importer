import { useEffect, useState } from "react";
import { api, fmt, formatBytes, uploadFile, type CsvOptions, type Dataset, type Job, type SniffResult } from "../api";
import { useJob } from "../hooks";
import { JobProgress } from "./JobProgress";

type Source = { upload_id?: string; server_path?: string; name: string; size: number };

const DELIMS: [string, string][] = [
  ["", "Automatisch"],
  [",", "Komma ,"],
  [";", "Semikolon ;"],
  ["\t", "Tabulator"],
  ["|", "Pipe |"],
];

function fromSniff(res: SniffResult): CsvOptions {
  return {
    encoding: "utf-8",
    delimiter: res.detected.delimiter ?? null,
    header: res.detected.header ?? null,
    enclosures: res.enclosures,
  };
}

export function ImportPanel({ onImported }: { onImported: (datasetId: string) => void }) {
  const [source, setSource] = useState<Source | null>(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [options, setOptions] = useState<CsvOptions>({ encoding: "utf-8" });
  const [sniffed, setSniffed] = useState<SniffResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const [serverFiles, setServerFiles] = useState<{ path: string; size: number }[]>([]);

  useEffect(() => {
    api.get<{ path: string; size: number }[]>("/server-files").then(setServerFiles).catch(() => {});
  }, []);

  const job = useJob(jobId, (j: Job) => {
    if (j.status === "done" && datasetId) onImported(datasetId);
  });

  const runSniff = async (src: Source, opts: CsvOptions) => {
    setError(null);
    try {
      const res = await api.post<SniffResult>("/sniff", {
        upload_id: src.upload_id,
        server_path: src.server_path,
        options: opts,
      });
      setSniffed(res);
      return res;
    } catch (e) {
      setError(String((e as Error).message));
      return null;
    }
  };

  const onFile = async (file: File) => {
    setError(null);
    setSniffed(null);
    setUploadPct(0);
    try {
      const up = await uploadFile(file, setUploadPct);
      const src = { upload_id: up.upload_id, name: up.filename, size: up.size };
      setSource(src);
      setName(up.filename);
      const res = await runSniff(src, { encoding: "utf-8" });
      if (res) setOptions(fromSniff(res));
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setUploadPct(null);
    }
  };

  const onServerFile = async (path: string) => {
    const f = serverFiles.find((x) => x.path === path);
    if (!f) return;
    const src = { server_path: f.path, name: f.path, size: f.size };
    setSource(src);
    setName(f.path.split("/").pop() || f.path);
    const res = await runSniff(src, { encoding: "utf-8" });
    if (res) setOptions(fromSniff(res));
  };

  const update = (patch: Partial<CsvOptions>) => {
    const next = { ...options, ...patch };
    setOptions(next);
    if (source) runSniff(source, next);
  };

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
      {error && <div className="alert error">{error}</div>}

      {source && sniffed && (
        <>
          <div className="row options">
            <label>
              Trennzeichen
              <select value={options.delimiter ?? ""} onChange={(e) => update({ delimiter: e.target.value || null })}>
                {DELIMS.map(([v, l]) => (
                  <option key={l} value={v}>
                    {l}
                  </option>
                ))}
                {options.delimiter && !DELIMS.some(([v]) => v === options.delimiter) && (
                  <option value={options.delimiter}>{options.delimiter}</option>
                )}
              </select>
            </label>
            <label>
              Kopfzeile
              <select
                value={options.header == null ? "" : String(options.header)}
                onChange={(e) => update({ header: e.target.value === "" ? null : e.target.value === "true" })}
              >
                <option value="">Automatisch</option>
                <option value="true">Ja</option>
                <option value="false">Nein</option>
              </select>
            </label>
            <label>
              Zeichensatz
              <select value={options.encoding} onChange={(e) => update({ encoding: e.target.value })}>
                <option value="utf-8">UTF-8</option>
                <option value="latin-1">Latin-1 / Windows</option>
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
              />
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={!!options.ignore_errors}
                onChange={(e) => update({ ignore_errors: e.target.checked })}
              />
              Defekte Zeilen überspringen
            </label>
          </div>
          <EnclosurePicker
            found={sniffed.detected.enclosures ?? []}
            selected={options.enclosures ?? sniffed.enclosures}
            onChange={(enclosures) => update({ enclosures })}
          />
          <h3>Vorschau (erste {sniffed.rows.length} Zeilen)</h3>
          <div className="table-wrap preview">
            <table>
              <thead>
                <tr>
                  {sniffed.columns.map((c) => (
                    <th key={c}>{c}</th>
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
          <div className="row">
            <label>
              Name
              <input value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <button className="primary" onClick={startImport} disabled={!!importing}>
              Importieren
            </button>
          </div>
          <JobProgress job={job} label="Import" />
        </>
      )}
    </div>
  );
}

const COMMON_PAIRS: [string, string][] = [
  ['""', 'Gerade doppelte "…"'],
  ["''", "Gerade einfache '…'"],
  ["„“", "Deutsch „…“"],
  ["“”", "Englisch “…”"],
  ["«»", "Französisch «…»"],
  ["»«", "Deutsch »…«"],
  ["‚‘", "Deutsch einfach ‚…‘"],
  ["‘’", "Englisch einfach ‘…’"],
];

/** Auswahl der feldumschließenden Anführungszeichen (erkannte und gängige Paare). */
function EnclosurePicker({
  found,
  selected,
  onChange,
}: {
  found: { key: string; label: string; fields: number }[];
  selected: string[];
  onChange: (keys: string[]) => void;
}) {
  const shown = new Map<string, string>();
  for (const f of found) shown.set(f.key, f.label);
  for (const [k, l] of COMMON_PAIRS) if (!shown.has(k)) shown.set(k, l);
  for (const k of selected) if (!shown.has(k)) shown.set(k, k);
  const counts = new Map(found.map((f) => [f.key, f.fields]));
  const toggle = (k: string, on: boolean) => onChange(on ? [...selected, k] : selected.filter((x) => x !== k));
  return (
    <div className="enclosures">
      <span className="label">Feldumschließende Anführungszeichen</span>
      {found.length === 0 && <span className="muted">keine erkannt</span>}
      {[...shown.entries()].map(([k, label]) => (
        <label key={k} className={`check pill ${counts.has(k) ? "found" : ""}`}>
          <input type="checkbox" checked={selected.includes(k)} onChange={(e) => toggle(k, e.target.checked)} />
          {label}
          {counts.has(k) && <small> · {fmt.format(counts.get(k)!)} Felder</small>}
        </label>
      ))}
    </div>
  );
}
