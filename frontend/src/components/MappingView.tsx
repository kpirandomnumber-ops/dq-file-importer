import { useEffect, useState } from "react";
import {
  api, fmt, TYPE_LABELS,
  type Connection, type FieldMapping, type FieldType, type Job, type Mapping, type TargetSchema,
  type Transform, type ValidationReport,
} from "../api";
import { useJob } from "../hooks";
import { JobProgress } from "./JobProgress";

const FIELD_TYPES: FieldType[] = ["string", "integer", "decimal", "boolean", "date", "timestamp"];

// [op, Bezeichnung, Argumente]
const TRANSFORMS: [string, string, string[]][] = [
  ["trim", "Leerzeichen entfernen", []],
  ["upper", "GROSS", []],
  ["lower", "klein", []],
  ["decimal_comma", "Dezimalkomma (1.234,5)", []],
  ["date_format", "Datumsformat", ["format"]],
  ["replace", "Ersetzen", ["from", "to"]],
  ["regex_replace", "Regex ersetzen", ["pattern", "replacement"]],
  ["default", "Standardwert", ["value"]],
  ["null_if", "Leer wenn", ["value"]],
  ["substring", "Teilstring", ["start", "length"]],
];
const DEFAULT_ARGS: Record<string, Record<string, string>> = { date_format: { format: "%d.%m.%Y" }, substring: { start: "1" } };

const ERROR_LABELS: Record<string, string> = {
  cast_failed: "Wert nicht umwandelbar",
  required_missing: "Pflichtfeld leer",
  too_long: "Zu lang",
};

const emptyMapping = (): Mapping => ({ name: "Neues Mapping", target_schema: { name: "ziel", fields: [] }, fields: [] });

export function MappingView({ datasetId, columns }: { datasetId: string; columns: string[] }) {
  const [mapping, setMapping] = useState<Mapping>(emptyMapping);
  const [saved, setSaved] = useState<Mapping[]>([]);
  const [conns, setConns] = useState<Connection[]>([]);
  const [schemaConn, setSchemaConn] = useState("");
  const [targets, setTargets] = useState<string[]>([]);
  const [schemaTarget, setSchemaTarget] = useState("");
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [preview, setPreview] = useState<{ columns: string[]; rows: unknown[][] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [exp, setExp] = useState({ connection_id: "", target: "", mode: "append", on_error: "abort" });
  const [expTargets, setExpTargets] = useState<string[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId);

  useEffect(() => {
    api.get<Mapping[]>("/mappings").then(setSaved);
    api.get<Connection[]>("/connections").then(setConns);
  }, []);

  useEffect(() => {
    setTargets([]);
    if (schemaConn) api.get<string[]>(`/connections/${schemaConn}/targets`).then(setTargets).catch(() => {});
  }, [schemaConn]);
  useEffect(() => {
    setExpTargets([]);
    if (exp.connection_id)
      api.get<string[]>(`/connections/${exp.connection_id}/targets`).then(setExpTargets).catch(() => {});
  }, [exp.connection_id]);

  const wrap = async (fn: () => Promise<void>) => {
    setError(null);
    setInfo(null);
    try {
      await fn();
    } catch (e) {
      setError(String((e as Error).message));
    }
  };

  const applySchema = async (schema: TargetSchema, extra: Partial<Mapping> = {}) => {
    const fields = await api.post<FieldMapping[]>(`/datasets/${datasetId}/automap`, { target_schema: schema });
    setMapping({ ...mapping, ...extra, target_schema: schema, fields });
    setReport(null);
    setPreview(null);
  };

  const fieldMap = (name: string): FieldMapping =>
    mapping.fields.find((f) => f.target === name) ?? { target: name, source: null, transforms: [] };

  const setFieldMap = (name: string, patch: Partial<FieldMapping>) => {
    const others = mapping.fields.filter((f) => f.target !== name);
    setMapping({ ...mapping, fields: [...others, { ...fieldMap(name), ...patch }] });
  };

  const setField = (i: number, patch: Partial<TargetSchema["fields"][number]>) => {
    const fields = mapping.target_schema.fields.map((f, j) => (i === j ? { ...f, ...patch } : f));
    let fms = mapping.fields;
    if (patch.name !== undefined) {
      const old = mapping.target_schema.fields[i].name;
      fms = fms.map((fm) => (fm.target === old ? { ...fm, target: patch.name! } : fm));
    }
    setMapping({ ...mapping, target_schema: { ...mapping.target_schema, fields }, fields: fms });
  };

  const save = () =>
    wrap(async () => {
      const m = mapping.id
        ? await api.put<Mapping>(`/mappings/${mapping.id}`, mapping)
        : await api.post<Mapping>(`/mappings`, mapping);
      setMapping(m);
      setSaved(await api.get<Mapping[]>("/mappings"));
      setInfo("Mapping gespeichert.");
    });

  const validate = () =>
    wrap(async () => {
      setReport(await api.post<ValidationReport>(`/datasets/${datasetId}/mapping/validate`, mapping));
      setPreview(await api.post(`/datasets/${datasetId}/mapping/preview`, mapping));
    });

  const startExport = () =>
    wrap(async () => {
      let m = mapping;
      if (!m.id) m = await api.post<Mapping>(`/mappings`, mapping);
      else m = await api.put<Mapping>(`/mappings/${m.id}`, mapping);
      setMapping(m);
      const j = await api.post<Job>(`/datasets/${datasetId}/export`, { ...exp, mapping_id: m.id });
      setJobId(j.id);
    });

  const fields = mapping.target_schema.fields;

  return (
    <>
      <div className="card">
        <div className="row">
          <h2>Mapping</h2>
          <select
            value={mapping.id ?? ""}
            onChange={(e) =>
              setMapping(e.target.value ? structuredClone(saved.find((m) => m.id === e.target.value)!) : emptyMapping())
            }
          >
            <option value="">Neues Mapping</option>
            {saved.map((m) => (
              <option key={m.id!} value={m.id!}>
                {m.name}
              </option>
            ))}
          </select>
          <input value={mapping.name} onChange={(e) => setMapping({ ...mapping, name: e.target.value })} />
          <span className="spacer" />
          <button onClick={save}>Speichern</button>
        </div>

        <h3>Zieldatenmodell</h3>
        <div className="row">
          <button onClick={() => wrap(async () => applySchema(await api.get(`/datasets/${datasetId}/suggested-schema`)))}>
            Aus Dateispalten vorschlagen
          </button>
          <span className="muted">oder aus Verbindung:</span>
          <select value={schemaConn} onChange={(e) => setSchemaConn(e.target.value)}>
            <option value="">Verbindung…</option>
            {conns.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          <input list="schema-targets" placeholder="Ziel (z. B. Tabelle)" value={schemaTarget} onChange={(e) => setSchemaTarget(e.target.value)} />
          <datalist id="schema-targets">
            {targets.map((t) => (
              <option key={t} value={t} />
            ))}
          </datalist>
          <button
            disabled={!schemaConn || !schemaTarget}
            onClick={() =>
              wrap(async () =>
                applySchema(
                  await api.get(`/connections/${schemaConn}/targets/${encodeURIComponent(schemaTarget)}/schema`),
                  { connection_id: schemaConn, target: schemaTarget },
                ),
              )
            }
          >
            Schema laden
          </button>
          <button
            onClick={() =>
              setMapping({
                ...mapping,
                target_schema: {
                  ...mapping.target_schema,
                  fields: [...fields, { name: `feld_${fields.length + 1}`, type: "string", required: false }],
                },
              })
            }
          >
            + Feld
          </button>
          {fields.length > 0 && (
            <button onClick={() => wrap(async () => applySchema(mapping.target_schema))}>Automatisch zuordnen</button>
          )}
        </div>

        {fields.length > 0 && (
          <table className="list mapping">
            <thead>
              <tr>
                <th>Zielfeld</th>
                <th>Typ</th>
                <th>Pflicht</th>
                <th>Quelle</th>
                <th>Transformationen</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {fields.map((f, i) => {
                const fm = fieldMap(f.name);
                const srcVal = fm.source ? `col:${fm.source}` : fm.constant != null ? "const" : "";
                return (
                  <tr key={i}>
                    <td>
                      <input value={f.name} onChange={(e) => setField(i, { name: e.target.value })} />
                    </td>
                    <td>
                      <select value={f.type} onChange={(e) => setField(i, { type: e.target.value as FieldType })}>
                        {FIELD_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {TYPE_LABELS[t]}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="center">
                      <input type="checkbox" checked={f.required} onChange={(e) => setField(i, { required: e.target.checked })} />
                    </td>
                    <td>
                      <select
                        value={srcVal}
                        onChange={(e) => {
                          const v = e.target.value;
                          if (v === "const") setFieldMap(f.name, { source: null, constant: "" });
                          else if (v) setFieldMap(f.name, { source: v.slice(4), constant: null });
                          else setFieldMap(f.name, { source: null, constant: null });
                        }}
                      >
                        <option value="">– nicht zugeordnet –</option>
                        {columns.map((c) => (
                          <option key={c} value={`col:${c}`}>
                            {c}
                          </option>
                        ))}
                        <option value="const">(fester Wert)</option>
                      </select>
                      {srcVal === "const" && (
                        <input
                          placeholder="Wert"
                          value={fm.constant ?? ""}
                          onChange={(e) => setFieldMap(f.name, { constant: e.target.value })}
                        />
                      )}
                    </td>
                    <td>
                      <TransformEditor value={fm.transforms} onChange={(transforms) => setFieldMap(f.name, { transforms })} />
                    </td>
                    <td>
                      <button
                        className="link danger"
                        onClick={() =>
                          setMapping({
                            ...mapping,
                            target_schema: { ...mapping.target_schema, fields: fields.filter((_, j) => j !== i) },
                            fields: mapping.fields.filter((x) => x.target !== f.name),
                          })
                        }
                      >
                        ✕
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {error && <div className="alert error">{error}</div>}
        {info && <div className="alert ok">{info}</div>}
        {fields.length > 0 && (
          <div className="row">
            <button className="primary" onClick={validate}>
              Prüfen und Vorschau
            </button>
          </div>
        )}
      </div>

      {report && (
        <div className="card">
          <h2>Prüfergebnis</h2>
          <p>
            <strong>{fmt.format(report.valid_rows)}</strong> von {fmt.format(report.total)} Zeilen gültig,{" "}
            <strong className={report.invalid_rows ? "danger" : ""}>{fmt.format(report.invalid_rows)}</strong> fehlerhaft.
            {report.unmapped_fields.length > 0 && (
              <span className="muted"> Nicht zugeordnet: {report.unmapped_fields.join(", ")}</span>
            )}
          </p>
          {report.errors.length > 0 && (
            <table className="list">
              <thead>
                <tr>
                  <th>Feld</th>
                  <th>Fehler</th>
                  <th className="num">Anzahl</th>
                  <th>Beispiele (Zeile: Wert)</th>
                </tr>
              </thead>
              <tbody>
                {report.errors.map((e) => (
                  <tr key={e.field + e.type}>
                    <td>{e.field}</td>
                    <td>{ERROR_LABELS[e.type] ?? e.type}</td>
                    <td className="num">{fmt.format(e.count)}</td>
                    <td className="mono small">
                      {e.examples
                        .slice(0, 5)
                        .map((x) => `${x.row}: ${x.value ?? "∅"}`)
                        .join(" · ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {preview && (
            <>
              <h3>Vorschau der gemappten Daten</h3>
              <div className="table-wrap preview">
                <table>
                  <thead>
                    <tr>
                      {preview.columns.map((c) => (
                        <th key={c}>{c}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((r, i) => (
                      <tr key={i}>
                        {r.map((v, j) => (
                          <td key={j} className={v == null ? "null" : ""}>
                            {v == null ? "∅" : String(v)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      )}

      {fields.length > 0 && (
        <div className="card">
          <h2>Export</h2>
          {conns.length === 0 ? (
            <p className="muted">
              Noch keine Verbindung angelegt. <a href="#/connections">Verbindung anlegen</a>
            </p>
          ) : (
            <div className="row">
              <select value={exp.connection_id} onChange={(e) => setExp({ ...exp, connection_id: e.target.value })}>
                <option value="">Verbindung…</option>
                {conns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <input
                list="export-targets"
                placeholder="Ziel (Tabelle, Datei…)"
                value={exp.target}
                onChange={(e) => setExp({ ...exp, target: e.target.value })}
              />
              <datalist id="export-targets">
                {expTargets.map((t) => (
                  <option key={t} value={t} />
                ))}
              </datalist>
              <select value={exp.mode} onChange={(e) => setExp({ ...exp, mode: e.target.value })}>
                <option value="append">Anhängen</option>
                <option value="replace">Ersetzen</option>
              </select>
              <select value={exp.on_error} onChange={(e) => setExp({ ...exp, on_error: e.target.value })}>
                <option value="abort">Bei Fehlern abbrechen</option>
                <option value="skip_invalid">Fehlerhafte Zeilen überspringen</option>
              </select>
              <button
                className="primary"
                disabled={!exp.connection_id || !exp.target || job?.status === "running"}
                onClick={startExport}
              >
                Exportieren
              </button>
            </div>
          )}
          <JobProgress job={job} label="Export" />
          {job?.status === "done" && (
            <div className="alert ok">
              Export abgeschlossen: {fmt.format((job.result as { rows_written: number }).rows_written)} Zeilen nach{" "}
              {(job.result as { target: string }).target}
              {(job.result as { skipped_rows: number }).skipped_rows > 0 &&
                `, ${fmt.format((job.result as { skipped_rows: number }).skipped_rows)} übersprungen`}
              .
            </div>
          )}
        </div>
      )}
    </>
  );
}

function TransformEditor({ value, onChange }: { value: Transform[]; onChange: (t: Transform[]) => void }) {
  return (
    <div className="transforms">
      {value.map((t, i) => {
        const def = TRANSFORMS.find((x) => x[0] === t.op);
        return (
          <span className="transform" key={i}>
            {def?.[1] ?? t.op}
            {def?.[2].map((a) => (
              <input
                key={a}
                placeholder={a}
                value={t.args[a] ?? ""}
                onChange={(e) => onChange(value.map((x, j) => (j === i ? { ...x, args: { ...x.args, [a]: e.target.value } } : x)))}
              />
            ))}
            <button className="link danger" onClick={() => onChange(value.filter((_, j) => j !== i))}>
              ✕
            </button>
          </span>
        );
      })}
      <select
        value=""
        onChange={(e) => e.target.value && onChange([...value, { op: e.target.value, args: { ...(DEFAULT_ARGS[e.target.value] ?? {}) } }])}
      >
        <option value="">+</option>
        {TRANSFORMS.map(([op, label]) => (
          <option key={op} value={op}>
            {label}
          </option>
        ))}
      </select>
    </div>
  );
}
