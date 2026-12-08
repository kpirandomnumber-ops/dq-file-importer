// Typen und Aufrufe der Backend-API

export interface Dataset {
  id: string;
  name: string;
  status: "importing" | "ready" | "failed";
  created_at: number;
  source: { filename: string; size: number; kind: string };
  row_count: number | null;
  columns: string[];
  error: string | null;
  rejected_rows?: number;
}

export interface Job {
  id: string;
  kind: string;
  dataset_id: string | null;
  status: "queued" | "running" | "done" | "failed";
  progress: number | null;
  message: string;
  result: unknown;
  error: string | null;
}

export interface CsvOptions {
  delimiter?: string | null;
  header?: boolean | null;
  skip_rows?: number | null;
  encoding?: string;
  comment?: string | null;
  ignore_errors?: boolean;
  enclosure?: string | null;
}

export interface EnclosureInfo {
  key: string;
  open: string;
  close: string;
  label: string;
  fields: number;
  share: number;
}

export interface SniffResult {
  detected: { delimiter: string; enclosure: string; header: boolean; enclosures: EnclosureInfo[] };
  enclosure_options: { key: string; label: string }[];
  error: string | null;
  columns: string[];
  rows: (string | null)[][];
  file_size: number;
}

export type IssueType = "empty" | "whitespace" | "type_mismatch" | "rare_pattern" | "outlier";

export interface Filter {
  column: string;
  op: string;
  value?: string;
}

export interface Sort {
  column: string;
  direction: "asc" | "desc";
}

export interface QueryResult {
  total: number;
  offset: number;
  limit: number;
  columns: string[];
  rows: { row: number; values: (string | null)[] }[];
  issues: Record<string, Record<string, IssueType[]>>;
}

export interface ColumnProfile {
  name: string;
  total: number;
  non_empty: number;
  distinct_approx: number;
  min_length: number | null;
  max_length: number | null;
  inferred_type: string;
  type_share: number | null;
  kinds: Record<string, number>;
  top_patterns: { pattern: string; count: number }[];
  top_values: { value: string; count: number }[];
  numeric: null | Record<string, number>;
  issues: Record<IssueType, number>;
}

export interface Profile {
  row_count: number;
  columns: ColumnProfile[];
}

export type FieldType = "string" | "integer" | "decimal" | "boolean" | "date" | "timestamp";

export interface TargetField {
  name: string;
  type: FieldType;
  required: boolean;
  max_length?: number | null;
  description?: string | null;
}

export interface TargetSchema {
  name: string;
  fields: TargetField[];
}

export interface Transform {
  op: string;
  args: Record<string, string>;
}

export interface FieldMapping {
  target: string;
  source?: string | null;
  constant?: string | null;
  transforms: Transform[];
}

export interface Mapping {
  id?: string | null;
  name: string;
  target_schema: TargetSchema;
  fields: FieldMapping[];
  connection_id?: string | null;
  target?: string | null;
}

export interface ValidationReport {
  total: number;
  invalid_rows: number;
  valid_rows: number;
  errors: { field: string; type: string; count: number; examples: { row: number; value: string | null }[] }[];
  unmapped_fields: string[];
}

export interface JsonSchemaProp {
  type?: string;
  anyOf?: { type?: string }[];
  enum?: string[];
  default?: unknown;
  description?: string;
  title?: string;
  secret?: boolean;
}

export interface ConnectorType {
  type: string;
  label: string;
  description: string;
  provides_schema: boolean;
  config_schema: { properties: Record<string, JsonSchemaProp>; required?: string[] };
}

export interface Connection {
  id: string;
  name: string;
  type: string;
  config: Record<string, unknown>;
}

export class ApiError extends Error {}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (data.detail) msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* ignore */
    }
    throw new ApiError(msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const api = {
  get: <T>(p: string) => request<T>("GET", p),
  post: <T>(p: string, b?: unknown) => request<T>("POST", p, b ?? {}),
  put: <T>(p: string, b?: unknown) => request<T>("PUT", p, b ?? {}),
  del: (p: string) => request<void>("DELETE", p),
};

/** Upload mit Fortschritt; der Body wird gestreamt, nicht als Multipart. */
export function uploadFile(
  file: File,
  onProgress: (fraction: number) => void,
): Promise<{ upload_id: string; filename: string; size: number }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", `/api/uploads?filename=${encodeURIComponent(file.name)}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () =>
      xhr.status < 300 ? resolve(JSON.parse(xhr.responseText)) : reject(new ApiError(xhr.responseText));
    xhr.onerror = () => reject(new ApiError("Upload fehlgeschlagen"));
    xhr.send(file);
  });
}

export function formatBytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}

export const fmt = new Intl.NumberFormat("de-DE");

export const ISSUE_LABELS: Record<IssueType, string> = {
  empty: "Leer",
  whitespace: "Leerzeichen am Rand",
  type_mismatch: "Abweichender Typ",
  rare_pattern: "Abweichendes Format",
  outlier: "Ausreißer",
};

export const TYPE_LABELS: Record<string, string> = {
  string: "Text",
  text: "Text",
  integer: "Ganzzahl",
  decimal: "Dezimalzahl",
  boolean: "Ja/Nein",
  date: "Datum",
  timestamp: "Zeitstempel",
};
