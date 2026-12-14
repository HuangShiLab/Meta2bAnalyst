"""Cross-study entity-resolution probes.

Rule: meta2banalyst-paper/results/planner_benchmark/ENTITY_CROSS_STUDY_PROBES_PREREGISTRATION.md
(fixed before this was first run). Every grouping column of every bundled
metadata schema is resolved against the columns of every other bundled schema,
with the resolver and the grouping-variable synonym set the executor uses. A
hit on a schema that holds no column of the same equivalence class is a false
hit.

Run inside a backend container that holds the application tree, with the
metadata files under /work/sample_data:

    docker cp scripts/entity_cross_study_probes.py <container>:/app/
    docker exec <container> python /app/entity_cross_study_probes.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, "/app")
from app.agent.entity_resolver import _norm_key, resolve_column  # noqa: E402
from app.agent.executor import _COLUMN_SYNONYMS  # noqa: E402

DATA = Path("/work/sample_data")
OUT = Path("/work/entity_cross_study_probes.json")
SCHEMAS = {
    "gingival_261": ("multi-omics/Matched_metadata_261.tsv", "\t"),
    "hmp2_ibdmdb": ("collections/hmp2_ibdmdb_2019/data/hmp2_metadata_mgx_mbx.tsv", "\t"),
    "agp_2018": ("collections/agp_2018/data/agp_healthy_fecal_metadata.tsv", "\t"),
    "thomas2019_crc": ("collections/thomas2019_crc_shotgun/data/thomas_metadata.tsv", "\t"),
    "emp_release1": ("collections/emp_release1_2017/data/emp_qiime_mapping_subset_2k.tsv", "\t"),
    "moving_pictures": ("collections/moving_pictures_2011/data/sample_metadata.tsv", "\t"),
    "saliva_multisite": ("multi-site-multi-omics/Saliva_metadata.txt", None),
    "urine_multisite": ("multi-site-multi-omics/Urine_metadata.txt", None),
}
CLASSES = {"age": {"age", "age_years", "consent_age", "age_corrected"}, "sex": {"gender", "sex"}, "diagnosis": {"diagnosis", "ibd"}}
ID_LIKE = ("id", "accession", "barcode", "primer", "description", "title", "doi", "run_date", "date")
SYNONYMS = _COLUMN_SYNONYMS["group_column"]


def klass(column: str):
    key = _norm_key(column)
    return next((name for name, members in CLASSES.items() if key in members), None)


def grouping_columns(df: pd.DataFrame, first_column: str) -> list:
    out = []
    for c in df.columns:
        if c == first_column or any(t in _norm_key(c) for t in ID_LIKE):
            continue
        s = df[c].dropna()
        if s.empty:
            continue
        if s.dtype == object or s.nunique() <= 12:
            out.append(c)
    return out


def main() -> None:
    tables, columns = {}, {}
    for name, (rel, sep) in SCHEMAS.items():
        df = (pd.read_csv(DATA / rel, sep=sep, engine="python") if sep is None
              else pd.read_csv(DATA / rel, sep=sep, low_memory=False))
        tables[name] = df
        columns[name] = [c for c in df.columns]
    probes = []
    for s_name, s_df in tables.items():
        for c in grouping_columns(s_df, s_df.columns[0]):
            for t_name, t_cols in columns.items():
                if t_name == s_name:
                    continue
                res = resolve_column(c, t_cols, SYNONYMS)
                has_counterpart = any(klass(x) == klass(c) and klass(c) for x in t_cols)
                hit = res.name if res else None
                if has_counterpart:
                    verdict = "right hit" if res and klass(res.name) == klass(c) else "miss"
                else:
                    verdict = "false hit" if res else "no hit"
                probes.append({"source": s_name, "column": c, "class": klass(c), "target": t_name,
                               "counterpart_in_target": has_counterpart, "hit": hit,
                               "method": res.method if res else None, "verdict": verdict})
    n = len(probes)
    by = {}
    for p in probes:
        d = by.setdefault(p["verdict"], 0)
        by[p["verdict"]] = d + 1
    with_c = [p for p in probes if p["counterpart_in_target"]]
    without = [p for p in probes if not p["counterpart_in_target"]]
    methods = {}
    for p in probes:
        if p["hit"]:
            methods[p["method"]] = methods.get(p["method"], 0) + 1
    summary = {
        "n_schemas": len(tables), "n_probes": n, "by_verdict": by,
        "probes_with_counterpart": len(with_c), "right_hits": sum(1 for p in with_c if p["verdict"] == "right hit"),
        "misses": sum(1 for p in with_c if p["verdict"] == "miss"),
        "probes_without_counterpart": len(without), "false_hits": sum(1 for p in without if p["verdict"] == "false hit"),
        "false_hit_rate": round(sum(1 for p in without if p["verdict"] == "false hit") / len(without), 4) if without else None,
        "hit_methods": methods,
        "grouping_columns_per_schema": {s: grouping_columns(df, df.columns[0]) for s, df in tables.items()},
        "columns_per_schema": columns,
    }
    OUT.write_text(json.dumps({"summary": summary, "probes": probes}, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1)[:3000])


if __name__ == "__main__":
    main()
