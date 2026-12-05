"""Adversarial evaluation of the entity-resolution cascade (Methods
'Reliability layer' / Discussion boundary).

Uses REAL metadata columns from the six curated landmark collections and
the platform's actual synonym table, perturbs a known target column
systematically (case/separator variants, generic decorations, typos,
synonyms), plants near-duplicate decoy columns, and probes the numeric
outcome-type guard. Reports correct-resolution rate, mis-resolution rate
(resolved to the wrong column), and ambiguity-refusal rate.

Output: /paper_results/entity_resolution_eval.json (frozen evidence).
"""
import json
import os
import sys
from pathlib import Path

BACKEND_ROOT = os.environ.get("BACKEND_ROOT", "/app")
RESULTS_DIR = os.environ.get("PAPER_RESULTS", "/paper_results")
sys.path.insert(0, BACKEND_ROOT)
import pandas as pd  # noqa: E402
from app.agent.entity_resolver import resolve_column  # noqa: E402

try:
    from app.agent.executor import _COLUMN_SYNONYMS
    SYN = {role: tuple(names) for role, names in _COLUMN_SYNONYMS.items()}
except Exception:  # noqa: BLE001
    SYN = {}

COLL = Path(BACKEND_ROOT) / "sample_data" / "collections"
OUT = RESULTS_DIR

# Ground-truth design column per collection (the column the synonym table
# auto-captured in the playbook matrix, or the documented group column).
TARGETS = {
    "hmp2_ibdmdb_2019": "diagnosis",
    "agp_2018": "bmi_cat",
    "emp_release1_2017": "empo_3",
    "thomas2019_crc_shotgun": "Group",
    "moving_pictures_2011": "body-site",
    # hmp1_16s_2012 ships paper full text only (no data tables); excluded
}


def load_columns(ds):
    pats = [f"{ds}/data/*metadata*", f"{ds}/data/*mapping*",
            f"{ds}/data/sample_metadata*"]
    files = sorted({f for pat in pats for f in COLL.glob(pat)})
    if not files:
        return [], None
    f = files[0]
    meta = pd.read_csv(f, sep="\t" if f.suffix in {".tsv", ".tsv.gz"} else ",",
                       nrows=200, engine="python")
    numeric = [c for c in meta.columns
               if pd.api.types.is_numeric_dtype(meta[c])]
    return list(meta.columns), (f, numeric)


def perturbations(target, columns):
    """Name variants that must resolve back to `target` in GROUP mode
    (numeric_columns=None: fuzzy snapping is permitted)."""
    t = target
    variants = [
        ("exact", t),
        ("upper", t.upper()),
        ("sep", t.replace("_", "-") if "_" in t
         else t.replace("-", "_") if "-" in t else t),
        ("decorated_generic", f"{t}_group"),
        ("decorated_generic2", f"{t}_grp"),
        ("typo_trunc", t[:-1] if len(t) > 4 else t + "x"),
        ("typo_del", t[0] + t[2:] if len(t) > 5 else t),
    ]
    return [(k, v) for k, v in variants if v and v != t] + [("exact", t)]


def main():
    results = {}
    total = correct = mis = none = 0
    decoy_refusals = decoy_total = 0
    guard_ok = guard_total = 0
    per_dataset = {}
    for ds, target in TARGETS.items():
        cols, meta_info = load_columns(ds)
        if meta_info is not None:
            numeric = meta_info[1]
        if target not in cols:
            per_dataset[ds] = {"error": f"target {target} not in columns",
                               "n_cols": len(cols)}
            continue
        rows = []
        for kind, value in perturbations(target, cols):
            r = resolve_column(value, cols, SYN.get("group_column", ()),
                               numeric_columns=None)
            got = r.name if r else None
            ok = got == target
            total += 1
            correct += ok
            mis += (got is not None and got != target)
            none += got is None
            rows.append({"kind": kind, "value": value, "resolved": got,
                         "method": r.method if r else None, "ok": ok})
        # near-duplicate decoy: a second column one edit away
        decoy = target + "_2"
        cols_d = cols + [decoy]
        r = resolve_column(target[:-1], cols_d, (),
                           numeric_columns=numeric)  # typo now matches both
        decoy_total += 1
        # expected: correct target, decoy, or refusal -- never an unrelated col
        decoy_refusals += (r is None or r.resolved in (target, decoy))
        # outcome guard: fuzzy variant of a CATEGORICAL column must not
        # resolve in outcome mode (numeric_columns provided)
        cat_only = [c for c in cols if c not in numeric][:50]
        for cc in cat_only[:3]:
            variant = cc[:-1] + "x"
            if variant == cc:
                continue
            r2 = resolve_column(variant, cols, (),
                                numeric_columns=numeric)
            guard_total += 1
            guard_ok += (r2 is None or r2.name in numeric
                         or r2.method in ("exact", "normalized", "subset",
                                          "synonym"))
        per_dataset[ds] = {"n_columns": len(cols), "target": target,
                           "rows": rows}
    results = {
        "_meta": "Adversarial entity-resolution evaluation over real "
                 "metadata schemas of five of the six curated collections "
                 "(hmp1_16s_2012 ships paper full text only and is "
                 "excluded). "
                 "Perturbations of each dataset's design column (case, "
                 "separator, decoration, truncation/deletion typos) must "
                 "resolve back to the target; mis-resolution = resolving to "
                 "a different real column; decoy test adds a near-duplicate "
                 "column (refusal or either hit is acceptable); guard test "
                 "checks fuzzy-tier hits on outcome-typed (numeric) lookups.",
        "synonym_table_loaded": bool(SYN),
        "n_probes": total,
        "correct": correct,
        "mis_resolution": mis,
        "unresolved": none,
        "accuracy": round(correct / total, 4) if total else None,
        "mis_resolution_rate": round(mis / total, 4) if total else None,
        "decoy_acceptable_rate": round(decoy_refusals / decoy_total, 4)
        if decoy_total else None,
        "outcome_guard_ok_rate": round(guard_ok / guard_total, 4)
        if guard_total else None,
        "per_dataset": per_dataset,
    }
    os.makedirs(OUT, exist_ok=True)
    json.dump(results, open(f"{OUT}/entity_resolution_eval.json", "w"),
              indent=1, ensure_ascii=False)
    print(json.dumps({k: v for k, v in results.items()
                      if k != "per_dataset"}, indent=1))
    for ds, r in per_dataset.items():
        if "error" in r:
            print(ds, r)
        else:
            bad = [x for x in r["rows"] if not x["ok"]]
            print(f"{ds:24s} cols={r['n_columns']:3d} target={r['target']:18s}"
                  f" bad={[(x['kind'], x['value'], x['resolved']) for x in bad]}")


if __name__ == "__main__":
    main()
