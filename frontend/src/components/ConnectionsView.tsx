import { useCallback, useEffect, useState } from "react";
import { api, type Connection, type ConnectorType, type JsonSchemaProp } from "../api";

function propType(p: JsonSchemaProp): string {
  if (p.enum) return "enum";
  if (p.type) return p.type;
  return p.anyOf?.find((x) => x.type && x.type !== "null")?.type ?? "string";
}

function defaults(t: ConnectorType): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, p] of Object.entries(t.config_schema.properties)) if (p.default != null) out[k] = p.default;
  return out;
}

/** Formular, das aus dem JSON-Schema eines Connectors erzeugt wird. */
export function ConfigForm({
  type,
  value,
  onChange,
}: {
  type: ConnectorType;
  value: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
}) {
  const props = type.config_schema.properties;
  const required = new Set(type.config_schema.required ?? []);
  return (
    <div className="form">
      {Object.entries(props).map(([key, p]) => {
        const t = propType(p);
        const v = value[key] ?? p.default ?? "";
        const set = (nv: unknown) => onChange({ ...value, [key]: nv });
        return (
          <label key={key}>
            {p.title ?? key}
            {required.has(key) && " *"}
            {t === "enum" ? (
              <select value={String(v)} onChange={(e) => set(e.target.value)}>
                {p.enum!.map((o) => (
                  <option key={o}>{o}</option>
                ))}
              </select>
            ) : t === "boolean" ? (
              <input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} />
            ) : t === "integer" || t === "number" ? (
              <input type="number" value={String(v)} onChange={(e) => set(e.target.value === "" ? null : Number(e.target.value))} />
            ) : (
              <input
                type={p.secret ? "password" : "text"}
                value={String(v ?? "")}
                onChange={(e) => set(e.target.value === "" ? null : e.target.value)}
              />
            )}
            {p.description && <small className="muted">{p.description}</small>}
          </label>
        );
      })}
    </div>
  );
}

export function ConnectionsView() {
  const [types, setTypes] = useState<ConnectorType[]>([]);
  const [conns, setConns] = useState<Connection[]>([]);
  const [edit, setEdit] = useState<Partial<Connection> | null>(null);
  const [msg, setMsg] = useState<Record<string, { ok: boolean; message: string }>>({});
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api.get<Connection[]>("/connections").then(setConns), []);
  useEffect(() => {
    api.get<ConnectorType[]>("/connector-types").then(setTypes);
    load();
  }, [load]);

  const save = async () => {
    if (!edit) return;
    setError(null);
    try {
      const body = { name: edit.name, type: edit.type, config: edit.config ?? {} };
      if (edit.id) await api.put(`/connections/${edit.id}`, body);
      else await api.post(`/connections`, body);
      setEdit(null);
      load();
    } catch (e) {
      setError(String((e as Error).message));
    }
  };

  const test = async (c: Connection) => {
    const r = await api.post<{ ok: boolean; message: string }>(`/connections/${c.id}/test`);
    setMsg({ ...msg, [c.id]: r });
  };

  const remove = async (c: Connection) => {
    if (!confirm(`Verbindung „${c.name}“ löschen?`)) return;
    await api.del(`/connections/${c.id}`);
    load();
  };

  const editType = types.find((t) => t.type === edit?.type);

  return (
    <div className="card">
      <div className="row">
        <h2>Verbindungen</h2>
        <span className="spacer" />
        {types.map((t) => (
          <button key={t.type} onClick={() => setEdit({ name: t.label, type: t.type, config: defaults(t) })}>
            + {t.label}
          </button>
        ))}
      </div>
      <p className="muted">
        Verbindungen sind Ziele für den Export. Weitere Connector-Typen lassen sich als Plugin ergänzen.
      </p>
      {conns.length > 0 && (
        <table className="list">
          <thead>
            <tr>
              <th>Name</th>
              <th>Typ</th>
              <th>Status</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {conns.map((c) => (
              <tr key={c.id}>
                <td>{c.name}</td>
                <td>{types.find((t) => t.type === c.type)?.label ?? c.type}</td>
                <td className={msg[c.id] ? (msg[c.id].ok ? "ok" : "danger") : "muted"}>
                  {msg[c.id]?.message ?? "–"}
                </td>
                <td className="actions">
                  <button className="link" onClick={() => test(c)}>
                    Testen
                  </button>
                  <button className="link" onClick={() => setEdit(structuredClone(c))}>
                    Bearbeiten
                  </button>
                  <button className="link danger" onClick={() => remove(c)}>
                    Löschen
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {edit && editType && (
        <div className="card inner">
          <h3>
            {edit.id ? "Verbindung bearbeiten" : "Neue Verbindung"}: {editType.label}
          </h3>
          <p className="muted">{editType.description}</p>
          <div className="form">
            <label>
              Name *
              <input value={edit.name ?? ""} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
            </label>
          </div>
          <ConfigForm type={editType} value={edit.config ?? {}} onChange={(config) => setEdit({ ...edit, config })} />
          {error && <div className="alert error">{error}</div>}
          <div className="row">
            <button className="primary" onClick={save}>
              Speichern
            </button>
            <button onClick={() => setEdit(null)}>Abbrechen</button>
          </div>
        </div>
      )}
    </div>
  );
}
