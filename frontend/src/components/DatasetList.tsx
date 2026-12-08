import { useCallback, useEffect, useState } from "react";
import { api, fmt, formatBytes, type Dataset } from "../api";
import { navigate } from "../hooks";
import { ImportPanel } from "./ImportPanel";

const STATUS: Record<string, string> = { importing: "Import läuft", ready: "Bereit", failed: "Fehler" };

export function DatasetList() {
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const load = useCallback(() => api.get<Dataset[]>("/datasets").then(setDatasets), []);
  useEffect(() => {
    load();
  }, [load]);

  const remove = async (d: Dataset) => {
    if (!confirm(`Datensatz „${d.name}“ löschen?`)) return;
    await api.del(`/datasets/${d.id}`);
    load();
  };

  return (
    <>
      <ImportPanel onImported={(id) => navigate(`/datasets/${id}`)} />
      <div className="card">
        <h2>Importierte Dateien</h2>
        {datasets.length === 0 ? (
          <p className="muted">Noch keine Dateien importiert.</p>
        ) : (
          <table className="list">
            <thead>
              <tr>
                <th>Name</th>
                <th>Datei</th>
                <th className="num">Zeilen</th>
                <th className="num">Spalten</th>
                <th>Status</th>
                <th>Importiert</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {datasets.map((d) => (
                <tr key={d.id}>
                  <td>
                    <a href={`#/datasets/${d.id}`}>{d.name}</a>
                  </td>
                  <td className="muted">
                    {d.source.filename} · {formatBytes(d.source.size)}
                  </td>
                  <td className="num">{d.row_count != null ? fmt.format(d.row_count) : "–"}</td>
                  <td className="num">{d.columns.length || "–"}</td>
                  <td>
                    <span className={`badge ${d.status}`} title={d.error ?? ""}>
                      {STATUS[d.status]}
                    </span>
                  </td>
                  <td className="muted">{new Date(d.created_at * 1000).toLocaleString("de-DE")}</td>
                  <td>
                    <button className="link danger" onClick={() => remove(d)}>
                      Löschen
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
