import { useEffect, useRef, useState } from "react";
import { api, type Job } from "./api";

/** Pollt einen Job, bis er fertig ist. */
export function useJob(jobId: string | null, onDone?: (job: Job) => void): Job | null {
  const [job, setJob] = useState<Job | null>(null);
  const doneRef = useRef(onDone);
  doneRef.current = onDone;
  useEffect(() => {
    if (!jobId) {
      setJob(null);
      return;
    }
    let active = true;
    let timer: number;
    const tick = async () => {
      try {
        const j = await api.get<Job>(`/jobs/${jobId}`);
        if (!active) return;
        setJob(j);
        if (j.status === "done" || j.status === "failed") {
          doneRef.current?.(j);
          return;
        }
      } catch {
        /* erneut versuchen */
      }
      timer = window.setTimeout(tick, 700);
    };
    tick();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [jobId]);
  return job;
}

/** Hash-basiertes Routing (#/pfad). */
export function useHashRoute(): string {
  const [hash, setHash] = useState(() => window.location.hash.slice(1) || "/");
  useEffect(() => {
    const on = () => setHash(window.location.hash.slice(1) || "/");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

export function navigate(path: string) {
  window.location.hash = path;
}
