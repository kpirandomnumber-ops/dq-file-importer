import type { Job } from "../api";

export function JobProgress({ job, label }: { job: Job | null; label?: string }) {
  if (!job) return null;
  if (job.status === "failed") return <div className="alert error">Fehlgeschlagen: {job.error}</div>;
  if (job.status === "done") return null;
  const pct = job.progress != null ? Math.round(job.progress * 100) : null;
  return (
    <div className="job">
      <div className="job-label">
        {label ?? job.kind} {job.message && `· ${job.message}`} {pct != null && `· ${pct} %`}
      </div>
      <div className={`bar ${pct == null ? "indeterminate" : ""}`}>
        <div style={{ width: pct != null ? `${pct}%` : undefined }} />
      </div>
    </div>
  );
}
