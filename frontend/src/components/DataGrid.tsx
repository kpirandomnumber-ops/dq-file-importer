import { useEffect, useState } from "react";
import { api, fmt, ISSUE_LABELS, type Filter, type IssueType, type QueryResult, type Sort } from "../api";

export const OPS: [string, string, boolean][] = [
  // [op, Bezeichnung, braucht Wert]
  ["contains", "enthält", true],
  ["not_contains", "enthält nicht", true],
  ["equals", "ist gleich", true],
  ["not_equals", "ist ungleich", true],
  ["starts_with", "beginnt mit", true],
  ["ends_with", "endet mit", true],
  ["gt", ">", true],
  ["gte", "≥", true],
  ["lt", "<", true],
  ["lte", "≤", true],
  ["regex", "Regex", true],
  ["empty", "ist leer", false],
  ["not_empty", "ist nicht leer", false],
  ["issue", "Auffälligkeit", true],
];

const ISSUE_OPTIONS: [string, string][] = [
  ["any", "Beliebige Auffälligkeit"],
  ...(Object.entries(ISSUE_LABELS) as [string, string][]),
];

interface Props {
  datasetId: string;
  columns: string[];
  filters: Filter[];
  setFilters: (f: Filter[]) => void;
  hasProfile: boolean;
}

export function DataGrid({ datasetId, columns, filters, setFilters, hasProfile }: Props) {
  const [sort, setSort] = useState<Sort[]>([]);
  const [search, setSearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(100);
  const [data, setData] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setPage(0), [filters, appliedSearch, pageSize, sort]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    const complete = filters.filter((f) => !OPS.find((o) => o[0] === f.op)?.[2] || (f.value ?? "") !== "");
    api
      .post<QueryResult>(`/datasets/${datasetId}/query`, {
        filters: complete,
        sort,
        search: appliedSearch || null,
        offset: page * pageSize,
        limit: pageSize,
      })
      .then((r) => {
        if (!active) return;
        setData(r);
        setError(null);
      })
      .catch((e) => active && setError(String(e.message)))
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [datasetId, filters, sort, appliedSearch, page, pageSize]);

  const toggleSort = (col: string, multi: boolean) => {
    const existing = sort.find((s) => s.column === col);
    let next: Sort[];
    if (!existing) next = [...(multi ? sort : []), { column: col, direction: "asc" }];
    else if (existing.direction === "asc")
      next = (multi ? sort : [existing]).map((s) => (s.column === col ? { ...s, direction: "desc" } : s));
    else next = multi ? sort.filter((s) => s.column !== col) : [];
    setSort(next);
  };

  const updateFilter = (i: number, patch: Partial<Filter>) =>
    setFilters(filters.map((f, j) => (i === j ? { ...f, ...patch } : f)));

  const pages = data ? Math.max(1, Math.ceil(data.total / pageSize)) : 1;

  return (
    <div className="grid-view">
      <div className="toolbar">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setAppliedSearch(search);
          }}
        >
          <input
            className="search"
            placeholder="In allen Spalten suchen…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </form>
        <button onClick={() => setFilters([...filters, { column: columns[0], op: "contains", value: "" }])}>
          + Filter
        </button>
        {(filters.length > 0 || sort.length > 0 || appliedSearch) && (
          <button
            className="link"
            onClick={() => {
              setFilters([]);
              setSort([]);
              setSearch("");
              setAppliedSearch("");
            }}
          >
            Alles zurücksetzen
          </button>
        )}
        <span className="spacer" />
        {loading && <span className="muted">lädt…</span>}
      </div>

      {filters.map((f, i) => {
        const needsValue = OPS.find((o) => o[0] === f.op)?.[2];
        return (
          <div className="filter-row" key={i}>
            <select value={f.column} onChange={(e) => updateFilter(i, { column: e.target.value })}>
              {columns.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <select
              value={f.op}
              onChange={(e) =>
                updateFilter(i, { op: e.target.value, value: e.target.value === "issue" ? "any" : f.value })
              }
            >
              {OPS.filter((o) => o[0] !== "issue" || hasProfile).map(([op, label]) => (
                <option key={op} value={op}>
                  {label}
                </option>
              ))}
            </select>
            {f.op === "issue" ? (
              <select value={f.value} onChange={(e) => updateFilter(i, { value: e.target.value })}>
                {ISSUE_OPTIONS.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            ) : (
              needsValue && (
                <input value={f.value ?? ""} onChange={(e) => updateFilter(i, { value: e.target.value })} />
              )
            )}
            <button className="link danger" onClick={() => setFilters(filters.filter((_, j) => j !== i))}>
              ✕
            </button>
          </div>
        );
      })}

      {error && <div className="alert error">{error}</div>}

      <div className="table-wrap grid">
        <table>
          <thead>
            <tr>
              <th className="rownum">#</th>
              {(data?.columns ?? columns).map((c) => {
                const s = sort.findIndex((x) => x.column === c);
                return (
                  <th
                    key={c}
                    onClick={(e) => toggleSort(c, e.shiftKey)}
                    title="Klicken zum Sortieren, Umschalt+Klick für mehrere Spalten"
                    className="sortable"
                  >
                    {c}
                    {s >= 0 && (
                      <span className="sort">
                        {sort[s].direction === "asc" ? "▲" : "▼"}
                        {sort.length > 1 && s + 1}
                      </span>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {data?.rows.map((r) => {
              const rowIssues = data.issues?.[String(r.row)] ?? {};
              return (
                <tr key={r.row}>
                  <td className="rownum">{r.row}</td>
                  {r.values.map((v, j) => {
                    const iss = rowIssues[data.columns[j]] as IssueType[] | undefined;
                    const cls = [v == null || v.trim() === "" ? "null" : "", iss ? `issue issue-${iss[0]}` : ""];
                    return (
                      <td
                        key={j}
                        className={cls.join(" ")}
                        title={iss ? iss.map((x) => ISSUE_LABELS[x]).join(", ") : undefined}
                      >
                        {v ?? ""}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
        {data && data.rows.length === 0 && <p className="muted center">Keine Zeilen gefunden.</p>}
      </div>

      <div className="pager">
        <span>{data ? `${fmt.format(data.total)} Zeilen` : ""}</span>
        <span className="spacer" />
        <select value={pageSize} onChange={(e) => setPageSize(Number(e.target.value))}>
          {[50, 100, 250, 500, 1000].map((n) => (
            <option key={n} value={n}>
              {n} pro Seite
            </option>
          ))}
        </select>
        <button disabled={page === 0} onClick={() => setPage(0)}>
          «
        </button>
        <button disabled={page === 0} onClick={() => setPage(page - 1)}>
          ‹
        </button>
        <span>
          Seite{" "}
          <input
            className="page-input"
            type="number"
            min={1}
            max={pages}
            value={page + 1}
            onChange={(e) => setPage(Math.min(pages - 1, Math.max(0, Number(e.target.value) - 1)))}
          />{" "}
          von {fmt.format(pages)}
        </span>
        <button disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>
          ›
        </button>
        <button disabled={page >= pages - 1} onClick={() => setPage(pages - 1)}>
          »
        </button>
      </div>
    </div>
  );
}
