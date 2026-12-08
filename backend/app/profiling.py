"""Datenqualitäts-Analyse pro Spalte – immer über den vollständigen Datenbestand."""
from __future__ import annotations

from typing import Any

from .jobs import JobContext
from .sqlutil import COMPATIBLE_KINDS, NUMERIC_KINDS, kind_expr, numeric_expr, pattern_expr, qi
from .storage import DatasetStore

# Ein Muster gilt als "selten" (abweichend), wenn das häufigste Muster die Spalte
# dominiert (>= DOMINANT_PATTERN_SHARE) und das Muster seltener ist als
# max(RARE_PATTERN_SHARE, RARE_RELATIVE * Anteil des häufigsten Musters).
RARE_PATTERN_SHARE = 0.01
RARE_RELATIVE = 0.1
DOMINANT_PATTERN_SHARE = 0.5
IQR_FACTOR = 1.5
TOP_N = 10


def profile_column(cur, column: str, total: int) -> dict[str, Any]:
    c = qi(column)
    kind = kind_expr(c)

    empty, whitespace, distinct, min_len, max_len, leading_zero = cur.execute(
        f"""SELECT
              count(*) FILTER (WHERE {c} IS NULL OR trim({c}) = ''),
              count(*) FILTER (WHERE {c} IS NOT NULL AND trim({c}) <> '' AND {c} <> trim({c})),
              approx_count_distinct({c}),
              min(length({c})) FILTER (WHERE trim({c}) <> ''),
              max(length({c})),
              count(*) FILTER (WHERE regexp_full_match(trim({c}), '0[0-9]+'))
            FROM data"""
    ).fetchone()
    non_empty = total - empty

    kinds = dict(
        cur.execute(f"SELECT {kind} AS k, count(*) FROM data GROUP BY k").fetchall()
    )
    kinds.pop("empty", None)

    # Dominierende Wertart: die Art, mit der die meisten Werte verträglich sind
    # (z. B. Ganzzahlen zählen bei einer Dezimalspalte mit).
    inferred = "text"
    if non_empty:
        best = None
        for candidate in ("integer", "decimal", "boolean", "date", "timestamp"):
            compatible = sum(kinds.get(k, 0) for k in COMPATIBLE_KINDS[candidate])
            if compatible / non_empty >= 0.5 and (best is None or compatible > best[1]):
                best = (candidate, compatible)
        if best:
            inferred = best[0]
    conforming = sum(kinds.get(k, 0) for k in COMPATIBLE_KINDS[inferred])
    type_mismatch = non_empty - conforming

    # Muster
    pat = pattern_expr(c)
    patterns = cur.execute(
        f"""SELECT {pat} AS p, count(*) AS n FROM data
            WHERE {c} IS NOT NULL AND trim({c}) <> ''
            GROUP BY p ORDER BY n DESC LIMIT 200"""
    ).fetchall()
    common_patterns: list[str] = []
    rare_pattern_count = 0
    pattern_count_total = cur.execute(
        f"SELECT approx_count_distinct({pat}) FROM data WHERE trim({c}) <> ''"
    ).fetchone()[0]
    if non_empty and patterns and patterns[0][1] / non_empty >= DOMINANT_PATTERN_SHARE:
        threshold = max(RARE_PATTERN_SHARE, RARE_RELATIVE * patterns[0][1] / non_empty)
        common_patterns = [p for p, n in patterns if n / non_empty >= threshold]
        rare_pattern_count = non_empty - sum(
            n for p, n in patterns if p in set(common_patterns)
        )

    top_values = [
        {"value": v, "count": n}
        for v, n in cur.execute(
            f"""SELECT {c} AS v, count(*) AS n FROM data
                WHERE {c} IS NOT NULL AND trim({c}) <> ''
                GROUP BY v ORDER BY n DESC, v LIMIT {TOP_N}"""
        ).fetchall()
    ]

    numeric: dict[str, Any] | None = None
    outlier_count = 0
    if inferred in NUMERIC_KINDS:
        num = numeric_expr(c)
        row = cur.execute(
            f"""SELECT min(x), max(x), avg(x), stddev_samp(x),
                       quantile_cont(x, 0.25), quantile_cont(x, 0.5), quantile_cont(x, 0.75)
                FROM (SELECT {num} AS x FROM data) WHERE x IS NOT NULL"""
        ).fetchone()
        mn, mx, mean, std, q1, med, q3 = row
        if q1 is not None:
            iqr = q3 - q1
            lower, upper = q1 - IQR_FACTOR * iqr, q3 + IQR_FACTOR * iqr
            outlier_count = cur.execute(
                f"SELECT count(*) FROM data WHERE {num} < ? OR {num} > ?", [lower, upper]
            ).fetchone()[0]
            numeric = {
                "min": mn, "max": mx, "mean": mean, "stddev": std,
                "q1": q1, "median": med, "q3": q3,
                "lower_fence": lower, "upper_fence": upper,
            }

    issues = {
        "empty": empty,
        "whitespace": whitespace,
        "type_mismatch": type_mismatch,
        "rare_pattern": rare_pattern_count,
        "outlier": outlier_count,
    }
    return {
        "name": column,
        "total": total,
        "non_empty": non_empty,
        "distinct_approx": distinct,
        "min_length": min_len,
        # Werte mit führender Null (z. B. PLZ, Kontonummern) -> besser als Text behandeln
        "leading_zero": leading_zero,
        "max_length": max_len,
        "inferred_type": inferred,
        "type_share": (conforming / non_empty) if non_empty else None,
        "kinds": kinds,
        "pattern_count_approx": pattern_count_total,
        "top_patterns": [{"pattern": p, "count": n} for p, n in patterns[:TOP_N]],
        "common_patterns": common_patterns,
        "top_values": top_values,
        "numeric": numeric,
        "issues": issues,
    }


def run_profile(ctx: JobContext, store: DatasetStore, dataset_id: str) -> dict:
    meta = store.get(dataset_id)
    columns: list[str] = meta["columns"]
    with store.cursor(dataset_id) as cur:
        total = cur.execute("SELECT count(*) FROM data").fetchone()[0]
        result = []
        for i, col in enumerate(columns):
            ctx.progress(i / max(1, len(columns)), f"Analysiere Spalte {col}")
            result.append(profile_column(cur, col, total))
    profile = {
        "row_count": total,
        "columns": result,
        "settings": {
            "rare_pattern_share": RARE_PATTERN_SHARE,
            "rare_relative": RARE_RELATIVE,
            "dominant_pattern_share": DOMINANT_PATTERN_SHARE,
            "iqr_factor": IQR_FACTOR,
        },
    }
    store.save_profile(dataset_id, profile)
    return {"columns": len(result)}
