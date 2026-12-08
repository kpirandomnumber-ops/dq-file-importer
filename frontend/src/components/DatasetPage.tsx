import { useCallback, useEffect, useState } from "react";
import { api, fmt, formatBytes, type Dataset, type Filter, type IssueType, type Job, type Profile } from "../api";
import { useJob } from "../hooks";
import { DataGrid } from "./DataGrid";
import { JobProgress } from "./JobProgress";
import { MappingView } from "./MappingView";
import { ProfileView } from "./ProfileView";

type Tab = "data" | "profile" | "mapping";

export function DatasetPage({ id }: { id: string }) {
  const [ds, setDs] = useState<Dataset | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [tab, setTab] = useState<Tab>("data");
  const [filters, setFilters] = useState<Filter[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadProfile = useCallback(
    () => api.get<Profile>(`/datasets/${id}/profile`).then(setProfile).catch(() => setProfile(null)),
    [id],
  );

  const load = useCallback(async () => {
    try {
      const d = await api.get<Dataset>(`/datasets/${id}`);
      setDs(d);
      // laufende Jobs (Import/Analyse) aufnehmen
      const jobs = await api.get<Job[]>(`/jobs?dataset_id=${id}`);
      const running = jobs.find((j) => j.status === "running" || j.status === "queued");
      if (running) setJobId(running.id);
      if (d.status === "ready") loadProfile();
    } catch (e) {
      setError(String((e as Error).message));
    }
  }, [id, loadProfile]);

  useEffect(() => {
    load();
  }, [load]);

  const job = useJob(jobId, () => {
    setJobId(null);
    load();
  });

  const rerun = async () => {
    const j = await api.post<Job>(`/datasets/${id}/profile`);
    setJobId(j.id);
  };

  const showIssue = (column: string, issue: IssueType) => {
    setFilters([{ column, op: issue === "empty" ? "empty" : "issue", value: issue }]);
    setTab("data");
  };

  if (error) return <div className="alert error">{error}</div>;
  if (!ds) return <p className="muted">lädt…</p>;

  return (
    <>
      <div className="dataset-head">
        <div>
          <a href="#/" className="muted">
            ← Alle Dateien
          </a>
          <h1>{ds.name}</h1>
          <span className="muted">
            {ds.source.filename} · {formatBytes(ds.source.size)}
            {ds.row_count != null && ` · ${fmt.format(ds.row_count)} Zeilen · ${ds.columns.length} Spalten`}
            {!!ds.rejected_rows && ` · ${fmt.format(ds.rejected_rows)} defekte Zeilen übersprungen`}
          </span>
        </div>
        <nav className="tabs">
          <button className={tab === "data" ? "active" : ""} onClick={() => setTab("data")}>
            Daten
          </button>
          <button className={tab === "profile" ? "active" : ""} onClick={() => setTab("profile")}>
            Analyse
          </button>
          <button className={tab === "mapping" ? "active" : ""} onClick={() => setTab("mapping")}>
            Mapping & Export
          </button>
        </nav>
      </div>
      <JobProgress job={job} label={job?.kind === "import" ? "Import" : "Analyse"} />
      {ds.status === "failed" && <div className="alert error">Import fehlgeschlagen: {ds.error}</div>}
      {ds.status === "ready" && (
        <>
          {tab === "data" && (
            <DataGrid datasetId={id} columns={ds.columns} filters={filters} setFilters={setFilters} hasProfile={!!profile} />
          )}
          {tab === "profile" &&
            (profile ? (
              <ProfileView profile={profile} onShowIssue={showIssue} onRerun={rerun} running={!!jobId} />
            ) : (
              <div className="card">
                <p className="muted">{jobId ? "Analyse läuft…" : "Noch keine Analyse vorhanden."}</p>
                {!jobId && <button onClick={rerun}>Analyse starten</button>}
              </div>
            ))}
          {tab === "mapping" && <MappingView datasetId={id} columns={ds.columns} />}
        </>
      )}
    </>
  );
}
