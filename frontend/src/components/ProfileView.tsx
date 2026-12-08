import { Fragment, useState } from "react";
import { fmt, ISSUE_LABELS, TYPE_LABELS, type IssueType, type Profile } from "../api";

const ISSUE_ORDER: IssueType[] = ["empty", "whitespace", "type_mismatch", "rare_pattern", "outlier"];

function pct(n: number, total: number) {
  if (!total) return "";
  const p = (n / total) * 100;
  return p < 0.1 && n > 0 ? "<0,1 %" : `${p.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %`;
}

function num(v: number | null | undefined) {
  return v == null ? "–" : v.toLocaleString("de-DE", { maximumFractionDigits: 4 });
}

interface Props {
  profile: Profile;
  onShowIssue: (column: string, issue: IssueType) => void;
  onRerun: () => void;
  running: boolean;
}

export function ProfileView({ profile, onShowIssue, onRerun, running }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const totalIssues = profile.columns.reduce(
    (s, c) => s + c.issues.whitespace + c.issues.type_mismatch + c.issues.rare_pattern + c.issues.outlier,
    0,
  );
  return (
    <div className="card">
      <div className="row">
        <h2>Datenqualität</h2>
        <span className="muted">
          {fmt.format(profile.row_count)} Zeilen · {profile.columns.length} Spalten ·{" "}
          {fmt.format(totalIssues)} auffällige Werte (ohne leere Felder) · berechnet über alle Zeilen
        </span>
        <span className="spacer" />
        <button onClick={onRerun} disabled={running}>
          Analyse neu berechnen
        </button>
      </div>
      <table className="list profile">
        <thead>
          <tr>
            <th>Spalte</th>
            <th>Erkannter Typ</th>
            <th className="num">Verschiedene (ca.)</th>
            {ISSUE_ORDER.map((i) => (
              <th key={i} className="num">
                {ISSUE_LABELS[i]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {profile.columns.map((c) => (
            <Fragment key={c.name}>
              <tr className="clickable" onClick={() => setOpen(open === c.name ? null : c.name)}>
                <td>
                  <span className="caret">{open === c.name ? "▾" : "▸"}</span> <strong>{c.name}</strong>
                </td>
                <td>
                  {TYPE_LABELS[c.inferred_type] ?? c.inferred_type}
                  {c.type_share != null && c.inferred_type !== "text" && (
                    <span className="muted"> ({pct(c.type_share, 1)})</span>
                  )}
                </td>
                <td className="num">{fmt.format(c.distinct_approx)}</td>
                {ISSUE_ORDER.map((i) => (
                  <td key={i} className="num">
                    {c.issues[i] > 0 ? (
                      <button
                        className={`chip issue-${i}`}
                        title="In der Tabelle anzeigen"
                        onClick={(e) => {
                          e.stopPropagation();
                          onShowIssue(c.name, i);
                        }}
                      >
                        {fmt.format(c.issues[i])} <small>{pct(c.issues[i], c.total)}</small>
                      </button>
                    ) : (
                      <span className="muted">0</span>
                    )}
                  </td>
                ))}
              </tr>
              {open === c.name && (
                <tr className="details">
                  <td colSpan={3 + ISSUE_ORDER.length}>
                    <div className="detail-grid">
                      <div>
                        <h4>Häufigste Werte</h4>
                        <table className="mini">
                          <tbody>
                            {c.top_values.map((v) => (
                              <tr key={v.value}>
                                <td className="mono">{v.value}</td>
                                <td className="num">{fmt.format(v.count)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div>
                        <h4>Formate (A = Buchstaben, 9 = Ziffer)</h4>
                        <table className="mini">
                          <tbody>
                            {c.top_patterns.map((p) => (
                              <tr key={p.pattern}>
                                <td className="mono">{p.pattern}</td>
                                <td className="num">{fmt.format(p.count)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div>
                        <h4>Kennzahlen</h4>
                        <table className="mini">
                          <tbody>
                            <tr>
                              <td>Befüllt</td>
                              <td className="num">
                                {fmt.format(c.non_empty)} ({pct(c.non_empty, c.total)})
                              </td>
                            </tr>
                            <tr>
                              <td>Länge</td>
                              <td className="num">
                                {c.min_length ?? "–"} – {c.max_length ?? "–"}
                              </td>
                            </tr>
                            {Object.entries(c.kinds).map(([k, n]) => (
                              <tr key={k}>
                                <td>Werte vom Typ {TYPE_LABELS[k] ?? k}</td>
                                <td className="num">{fmt.format(n)}</td>
                              </tr>
                            ))}
                            {c.numeric && (
                              <>
                                <tr>
                                  <td>Min / Max</td>
                                  <td className="num">
                                    {num(c.numeric.min)} / {num(c.numeric.max)}
                                  </td>
                                </tr>
                                <tr>
                                  <td>Mittelwert / Median</td>
                                  <td className="num">
                                    {num(c.numeric.mean)} / {num(c.numeric.median)}
                                  </td>
                                </tr>
                                <tr>
                                  <td>Normalbereich (IQR)</td>
                                  <td className="num">
                                    {num(c.numeric.lower_fence)} – {num(c.numeric.upper_fence)}
                                  </td>
                                </tr>
                              </>
                            )}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}
