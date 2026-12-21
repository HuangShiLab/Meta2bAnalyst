"""
Meta2bAnalyst - sample linkage across omics layers (eight-step multi-omics protocol, step 1)
============================================================================================

Step 1 of Meta2bAnalyst's eight-step multi-omics protocol, which follows a
Chinese reading guide to Muller, Bamberger & Borenstein (Nat. Microbiol. 2026,
11:1153-1167): before any integration, check that each microbiome sample and
each metabolome sample come from the same subject, timepoint and sample type;
samples from different times or tissues must be labelled separately.  (The
review itself organises its methods by research question and defines no
step-wise protocol; it is cited here only for the question this step serves.)

The module is deterministic bookkeeping, not a model:

* layer-1 samples pair with layer-2 samples by **exact sample ID**, or --
  when the IDs differ -- by a *design key* built from metadata columns
  (subject, timepoint, site; or the columns named in ``link_by``);
* a design key that occurs more than once inside one layer is **ambiguous**
  and is never paired (the pairing would be a guess);
* paired samples whose metadata agree on subject but not on timepoint/site
  are flagged -- pairing on a key without the time column can silently join
  different visits;
* everything that cannot be paired is counted and listed; nothing is dropped
  silently, and unmatched is a *finding*, not an error.

Engine: a platform QC check (``in the style of``): the pairing rules above are
the platform's own deterministic heuristics; there is no published software
implementation to reproduce.

References
----------
- Muller, Bamberger & Borenstein. Nat. Microbiol. 11:1153-1167 (2026), the review
  whose cross-layer sample-correspondence question this check serves (it defines
  no step-wise protocol). doi:10.1038/s41564-026-02328-0
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from app.services.multiomics_common import (
    FIDELITY_STYLE, check_orientation, engine_record, resolve_link_columns,
    sanitize_json, to_samples_x_features, top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "sample-linkage"
MODULE = "sample_linkage"
REFERENCE = ("Muller, Bamberger & Borenstein, Nat. Microbiol. 11:1153-1167 (2026), the review "
             "whose cross-layer sample-correspondence question this check serves (its analysis "
             "order is not a protocol); doi:10.1038/s41564-026-02328-0")
FIDELITY_NOTE = ("platform QC check: deterministic sample-ID / design-key bookkeeping, no model "
                 "fitting; the pairing rules are the platform's own heuristics")

_SUBJECT_HINTS = ("subject",)
_TIME_HINTS = ("timepoint", "time_point", "time", "visit")
_SITE_HINTS = ("site", "tissue")

_TABLE_COLUMNS = ["sample_layer1", "sample_layer2", "match_type", "subject", "timepoint", "site", "flags"]


# ──────────────────────────────────────────────────────────────────────────────
# small local helpers (re-implemented here, not imported privately)
# ──────────────────────────────────────────────────────────────────────────────

def _find_col(meta: Optional[pd.DataFrame], name: Optional[str]) -> Optional[Any]:
    """Exact case-insensitive match of a metadata column name, else None."""
    if meta is None or name is None:
        return None
    lookup = {str(c).strip().lower(): c for c in meta.columns}
    return lookup.get(str(name).strip().lower())


def _guess_col(meta: Optional[pd.DataFrame], hints: Sequence[str]) -> Optional[Any]:
    """First metadata column whose lower-cased name contains one of ``hints``
    (used only to *label* rows and flag mismatches, never to build keys)."""
    if meta is None:
        return None
    lows = {c: str(c).lower() for c in meta.columns}
    for hint in hints:
        for c in meta.columns:
            if hint in lows[c]:
                return c
    return None


def _prep_meta(metadata_df: Optional[pd.DataFrame]) -> Tuple[Optional[pd.DataFrame], int]:
    if metadata_df is None or len(metadata_df) == 0:
        return None, 0
    meta = metadata_df.copy()
    meta.index = [str(s) for s in meta.index]
    dup = meta.index.duplicated(keep="first")
    n_dup = int(dup.sum())
    if n_dup:
        meta = meta.loc[~dup]
    return meta, n_dup


def _load_layer(df: pd.DataFrame, name: str) -> Tuple[pd.DataFrame, int]:
    """Session table (features x samples) -> samples x features; duplicate
    sample IDs are dropped (kept first) and counted."""
    X = to_samples_x_features(df, name)
    dup = pd.Index(X.index).duplicated(keep="first")
    n_dup = int(dup.sum())
    if n_dup:
        logger.info("%s: dropped %d duplicate sample ID(s)", name, n_dup)
        X = X.loc[~dup]
    return X, n_dup


def _cell(meta: Optional[pd.DataFrame], sample: str, col: Optional[Any]) -> Any:
    """Metadata value of one sample/column, or None when unavailable."""
    if meta is None or col is None or sample not in set(meta.index):
        return None
    v = meta.at[sample, col]
    return None if pd.isna(v) else v


def _design_keys(samples: Sequence[str], meta: Optional[pd.DataFrame],
                 cols: Sequence[Any]) -> Dict[str, Tuple[str, ...]]:
    """sample -> tuple of str key values; samples outside the metadata or with
    missing key values get no key."""
    out: Dict[str, Tuple[str, ...]] = {}
    if meta is None or not cols:
        return out
    idx = set(meta.index)
    for s in samples:
        if s not in idx:
            continue
        row = meta.loc[s, list(cols)]
        if bool(row.isna().any()):
            continue
        out[s] = tuple(str(v) for v in row.tolist())
    return out


def _mismatch_flags(meta: Optional[pd.DataFrame], s1: str, s2: str,
                    subj_col: Optional[Any], time_col: Optional[Any],
                    site_col: Optional[Any]) -> List[str]:
    """Flags for a formed pair: shares a subject but not the timepoint/site
    (only possible when that column is not part of the key)."""
    flags: List[str] = []
    if meta is None or subj_col is None:
        return flags
    idx = set(meta.index)
    if s1 not in idx or s2 not in idx:
        return flags
    subj1, subj2 = meta.at[s1, subj_col], meta.at[s2, subj_col]
    if pd.isna(subj1) or pd.isna(subj2) or str(subj1) != str(subj2):
        return flags
    for col, flag in ((time_col, "timepoint_mismatch"), (site_col, "site_mismatch")):
        if col is None:
            continue
        a, b = meta.at[s1, col], meta.at[s2, col]
        if pd.notna(a) and pd.notna(b) and str(a) != str(b):
            flags.append(flag)
    return flags


def _coverage_rows(samples: Sequence[str], meta: Optional[pd.DataFrame],
                   subj_col: Optional[Any], time_col: Optional[Any]) -> Tuple[pd.DataFrame, Counter]:
    """Per-sample metadata coverage + subject x timepoint duplicate bookkeeping."""
    idx = set(meta.index) if meta is not None else set()
    key_counts: Counter = Counter()
    for s in samples:
        subj, tp = _cell(meta, s, subj_col), _cell(meta, s, time_col)
        if subj is not None and tp is not None:
            key_counts[(str(subj), str(tp))] += 1
    rows = []
    for s in samples:
        subj, tp = _cell(meta, s, subj_col), _cell(meta, s, time_col)
        dup = subj is not None and tp is not None and key_counts[(str(subj), str(tp))] > 1
        rows.append({"sample": s, "in_metadata": s in idx, "subject": subj,
                     "timepoint": tp, "duplicate_subject_time": bool(dup)})
    return pd.DataFrame(rows), key_counts


def _smart_sort(values: Sequence[str]) -> List[str]:
    vals = sorted({str(v) for v in values})
    try:
        return sorted(vals, key=float)
    except ValueError:
        return vals


# ──────────────────────────────────────────────────────────────────────────────
# plots
# ──────────────────────────────────────────────────────────────────────────────

def _bar(title: str, labels: Sequence[str], values: Sequence[int]) -> Dict[str, Any]:
    colors = ["#2E86AB", "#67B7DC", "#C73E3A", "#E8A33D"]
    vals = [int(v) for v in values]
    fig = go.Figure(go.Bar(x=list(labels), y=vals, marker_color=colors[:len(labels)],
                           text=vals, textposition="outside"))
    fig.update_layout(title=title, template="plotly_white", yaxis_title="samples",
                      width=680, height=420)
    return fig.to_dict()


def _coverage_matrix(cov: pd.DataFrame) -> Optional[Tuple[List[str], List[str], np.ndarray]]:
    c = cov[cov["subject"].notna() & cov["timepoint"].notna()]
    if c.empty:
        return None
    ct = pd.crosstab(c["subject"].astype(str), c["timepoint"].astype(str))
    subjects, times = _smart_sort(ct.index), _smart_sort(ct.columns)
    ct = ct.reindex(index=subjects, columns=times, fill_value=0)
    return subjects, times, ct.to_numpy()


def _subject_time_heatmap(cov1: pd.DataFrame, cov2: Optional[pd.DataFrame],
                          layer1: str = "microbiome", layer2: str = "metabolome") -> Optional[Dict[str, Any]]:
    """Subject x timepoint coverage, one subplot per layer."""
    from plotly.subplots import make_subplots
    m1 = _coverage_matrix(cov1)
    m2 = _coverage_matrix(cov2) if cov2 is not None else None
    panels = [p for p in ((m1, f"{layer1} layer"), (m2, f"{layer2} layer")) if p[0] is not None]
    if not panels:
        return None
    fig = make_subplots(rows=1, cols=len(panels), subplot_titles=[t for _, t in panels])
    for i, (m, _) in enumerate(panels, start=1):
        subjects, times, z = m
        fig.add_trace(go.Heatmap(z=z, x=times, y=subjects, colorscale="Blues",
                                 showscale=(i == 1), xgap=2, ygap=2,
                                 colorbar=dict(title="samples")), row=1, col=i)
    fig.update_layout(title="Subject x timepoint coverage per layer (cell = number of samples)",
                      template="plotly_white", width=880,
                      height=max(340, 16 * max(len(p[0]) for p in panels) + 140))
    return fig.to_dict()


# ──────────────────────────────────────────────────────────────────────────────
# main entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_sample_linkage(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    subject_column: Optional[str] = None,
    time_column: Optional[str] = None,
    site_column: Optional[str] = None,
    link_by: Optional[Sequence[str]] = None,
    layer1: str = "microbiome",
    layer2: str = "metabolome",
) -> Dict[str, Any]:
    """Check how the samples of the two omics layers correspond (eight-step protocol, step 1).

    Args:
        df: microbiome table, features x samples (as sessions store it).
        df2: optional metabolome table, features x samples.  When ``None`` the
            module reports metadata coverage of the microbiome layer only.
        metadata_df: samples x variables, sample IDs as index.
        subject_column, time_column, site_column: metadata columns forming the
            default design key (used as given; only columns present in the
            metadata are kept).  They also label the linkage table and drive
            the timepoint/site mismatch flags (common name variants are
            recognised when the parameter is not given).
        link_by: explicit design-key columns; overrides the subject/time/site
            trio when given.  A single comma-separated string
            (``"subject,week"``) is accepted as a column list.
        layer1, layer2: what the two tables are.  A session without a
            microbiome hands its metabolome as ``df``; calling that
            "microbiome" mislabelled every sentence of the report.

    Returns:
        dict with the full ``linkage_table`` (one row per layer-1 sample),
        per-sample ``metadata_coverage``, match counts and diagnostics.
    """
    # a transposed table (samples x features) would otherwise produce a silently
    # wrong "nothing pairs" finding
    check_orientation(df, metadata_df, layer1)
    if df2 is not None:
        check_orientation(df2, metadata_df, layer2)
    if isinstance(link_by, str):                          # "subject,week" -> column list
        link_by = [p.strip() for p in link_by.split(",") if p.strip()]

    X1, n_dup1 = _load_layer(df, layer1)
    X2, n_dup2 = (None, 0) if df2 is None else _load_layer(df2, layer2)
    samples1 = [str(s) for s in X1.index]
    samples2 = [] if X2 is None else [str(s) for s in X2.index]
    meta, n_dup_meta = _prep_meta(metadata_df)
    if n_dup1 or n_dup2 or n_dup_meta:
        logger.info("sample_linkage: duplicates dropped (layer1 %d, layer2 %d, metadata %d)",
                    n_dup1, n_dup2, n_dup_meta)

    # ── resolve the columns to use ──
    requested = [c for c in (subject_column, time_column, site_column, *(link_by or [])) if c is not None]
    unresolved = sorted({str(c) for c in requested if _find_col(meta, c) is None})
    if link_by:
        design_cols = list(dict.fromkeys(resolve_link_columns(link_by, meta)))
    else:
        design_cols = list(dict.fromkeys(
            resolve_link_columns([subject_column, time_column, site_column], meta)))
    # subject/time/site are needed even when the key comes from link_by, to
    # label rows and flag mismatches; fall back to common column names
    subj_col = _find_col(meta, subject_column) or _guess_col(meta, _SUBJECT_HINTS)
    time_col = _find_col(meta, time_column) or _guess_col(meta, _TIME_HINTS)
    site_col = _find_col(meta, site_column) or _guess_col(meta, _SITE_HINTS)
    key_label = "+".join(str(c) for c in design_cols)

    # ── pair the layers: exact IDs first, design key for the remainder ──
    exact_pairs: Dict[str, str] = {}
    design_pairs: Dict[str, str] = {}
    amb1: List[str] = []
    amb2: List[str] = []
    k1: Dict[str, Tuple[str, ...]] = {}
    if X2 is not None:
        s2set = set(samples2)
        exact_pairs = {s: s for s in samples1 if s in s2set}
        if design_cols:
            rem1 = [s for s in samples1 if s not in exact_pairs]
            rem2 = [s for s in samples2 if s not in set(exact_pairs.values())]
            k1 = _design_keys(rem1, meta, design_cols)
            k2 = _design_keys(rem2, meta, design_cols)
            c1, c2 = Counter(k1.values()), Counter(k2.values())
            amb1 = [s for s, k in k1.items() if c1[k] > 1]
            amb2 = [s for s, k in k2.items() if c2[k] > 1]
            amb1set, amb2set = set(amb1), set(amb2)
            open2: Dict[Tuple[str, ...], str] = {}
            for s, k in k2.items():
                if s not in amb2set:
                    open2.setdefault(k, s)
            for s, k in k1.items():
                if s not in amb1set and k in open2:
                    design_pairs[s] = open2[k]

    # ── one linkage row per layer-1 sample ──
    meta_idx = set(meta.index) if meta is not None else set()
    amb1set = set(amb1)
    rows: List[Dict[str, Any]] = []
    for s in samples1:
        s2 = exact_pairs.get(s, design_pairs.get(s))
        flags: List[str] = []
        in_meta = s in meta_idx
        if meta is not None and not in_meta:
            flags.append("missing_metadata")
        if s in amb1set:
            mtype = "ambiguous"
            flags.append("duplicate_subject_time")
        elif s in exact_pairs:
            mtype = "exact_id"
        elif s in design_pairs:
            mtype = "by_design_key"
        else:
            mtype = "unmatched"
            if meta is not None and design_cols and X2 is not None and in_meta and s not in k1:
                # the sample is in the metadata but its design key is incomplete
                flags.append("missing_metadata")
        if s2 is not None:
            flags += _mismatch_flags(meta, s, s2, subj_col, time_col, site_col)
        rows.append({
            "sample_layer1": s,
            "sample_layer2": s2,
            "match_type": mtype,
            "subject": _cell(meta, s, subj_col),
            "timepoint": _cell(meta, s, time_col),
            "site": _cell(meta, s, site_col),
            "flags": flags,
        })

    # ── counts and statistics ──
    n1, n2 = len(samples1), len(samples2)
    n_exact, n_by_design = len(exact_pairs), len(design_pairs)
    n_paired = n_exact + n_by_design
    n_unmatched1 = sum(1 for r in rows if r["match_type"] == "unmatched")
    paired2 = set(exact_pairs.values()) | set(design_pairs.values())
    unmatched2 = [s for s in samples2 if s not in paired2]
    n_ambiguous, n_amb2 = len(amb1), len(amb2)
    n_tm = sum(1 for r in rows if "timepoint_mismatch" in r["flags"])
    n_sm = sum(1 for r in rows if "site_mismatch" in r["flags"])
    n_missing_meta = sum(1 for r in rows if "missing_metadata" in r["flags"])
    n_missing_meta2 = (len([s for s in samples2 if s not in meta_idx])) if meta is not None else 0

    cov1, key_counts = _coverage_rows(samples1, meta, subj_col, time_col)
    cov2 = None if X2 is None else _coverage_rows(samples2, meta, subj_col, time_col)[0]
    n_in_meta = int(cov1["in_metadata"].sum()) if meta is not None else 0
    dup_rows = int(cov1["duplicate_subject_time"].sum()) if subj_col is not None and time_col is not None else 0
    dup_keys = int(sum(1 for v in key_counts.values() if v > 1)) if subj_col is not None and time_col is not None else 0
    n_subjects = int(cov1["subject"].dropna().astype(str).nunique()) if subj_col is not None else 0
    n_timepoints = int(cov1["timepoint"].dropna().astype(str).nunique()) if time_col is not None else 0

    if X2 is None or n_paired == 0:
        pairing_method = "none"
    elif n_by_design > 0:
        pairing_method = f"design_key:{key_label}"
    else:
        pairing_method = "exact_id"
    recommended = key_label if n_by_design > 0 else ""

    stats: Dict[str, Any] = {
        "n_samples_layer1": int(n1),
        "n_samples_layer2": int(n2),
        "n_duplicate_ids_layer1": int(n_dup1),
        "n_duplicate_ids_layer2": int(n_dup2),
        "n_duplicate_metadata_ids": int(n_dup_meta),
        "n_exact": int(n_exact),
        "n_by_design": int(n_by_design),
        "n_paired": int(n_paired),
        "n_unmatched_layer1": int(n_unmatched1),
        "n_unmatched_layer2": int(len(unmatched2)),
        "n_ambiguous": int(n_ambiguous + n_amb2),
        "n_ambiguous_layer1": int(n_ambiguous),
        "n_ambiguous_layer2": int(n_amb2),
        "fraction_paired": round(n_paired / n1, 4) if n1 else 0.0,
        "n_timepoint_mismatch": int(n_tm),
        "n_site_mismatch": int(n_sm),
        "n_missing_metadata": int(n_missing_meta),
        "n_missing_metadata_layer2": int(n_missing_meta2),
        "n_duplicate_subject_time": int(dup_rows),
        "n_in_metadata": int(n_in_meta),
        "n_subjects": int(n_subjects),
        "n_timepoints": int(n_timepoints),
        "pairing_method": pairing_method,
        "recommended_link_by": recommended,
    }
    if X2 is None:
        stats["n_duplicate_subject_time_keys"] = int(dup_keys)

    # ── plots ──
    if X2 is not None:
        bar = _bar(f"Sample linkage: how {layer1} samples pair with {layer2} samples",
                   ["exact ID", "by design key", "unmatched (layer 1)", "ambiguous (both layers)"],
                   [n_exact, n_by_design, n_unmatched1, n_ambiguous + n_amb2])
    else:
        bar = _bar(f"Metadata coverage of the {layer1} layer",
                   ["in metadata", "missing from metadata", "duplicate subject-time rows"],
                   [n_in_meta, n1 - n_in_meta, dup_rows])
    heatmap = None
    if subj_col is not None and time_col is not None:
        heatmap = _subject_time_heatmap(cov1, cov2, layer1, layer2)
    plots: Dict[str, Any] = {"match_counts": bar}
    if heatmap is not None:
        plots["subject_time_heatmap"] = heatmap

    # ── report text ──
    dup_note = ""
    if n_dup1 or n_dup2 or n_dup_meta:
        dup_note = (f" Dropped as duplicates (first occurrence kept): {n_dup1} {layer1} and "
                    f"{n_dup2} {layer2} sample ID(s), {n_dup_meta} metadata row(s).")
    if X2 is not None:
        paired_desc = f"{n_exact} by exact sample ID"
        if n_by_design:
            paired_desc += f", {n_by_design} by design key ({key_label})"
        texts = [
            f"Sample correspondence (eight-step protocol, step 1): {n1} {layer1} sample(s) vs {n2} "
            f"{layer2} sample(s); {n_paired} paired ({paired_desc}); fraction paired "
            f"{stats['fraction_paired']:.2f}.{dup_note}",
            f"Lost or flagged: {n_unmatched1} {layer1} and {len(unmatched2)} {layer2} sample(s) unpaired; "
            f"{n_ambiguous + n_amb2} sample(s) sit on duplicated design keys and were never paired; "
            f"{n_tm} timepoint and {n_sm} site mismatch flag(s); {n_missing_meta} {layer1} and "
            f"{n_missing_meta2} {layer2} sample(s) missing metadata.",
        ]
        if n_paired and n_by_design == 0:
            texts.append("Sample IDs match across layers: no link_by is needed for the integration modules.")
        elif n_by_design:
            texts.append(f"Sample IDs differ between layers; pairing by {key_label} worked for {n_by_design} "
                         f"sample(s) - pass link_by={design_cols!r} to the integration modules.")
        else:
            texts.append("No pairing was possible: supply metadata with subject/timepoint/site columns "
                         "(or link_by), or use identical sample IDs across layers.")
        if n_tm or n_sm:
            texts.append("Pairs flagged timepoint/site mismatch share a subject but were recorded at different "
                         "times or sites; per the eight-step protocol (step 1), label different times or tissues "
                         "separately and do not average them.")
    else:
        if meta is not None:
            texts = [f"Single-layer metadata coverage: {n1} {layer1} sample(s); {n_in_meta} present in the "
                     f"metadata, {n1 - n_in_meta} missing.{dup_note}"]
        else:
            texts = [f"Single layer only ({n1} {layer1} sample(s)); no metadata supplied, so subject/timepoint "
                     f"coverage cannot be checked.{dup_note}"]
        if subj_col is not None and time_col is not None:
            texts.append(f"{n_subjects} subject(s) x {n_timepoints} timepoint(s); {dup_rows} sample(s) carry a "
                         f"subject+timepoint combination that occurs more than once ({dup_keys} duplicated "
                         "key(s)) - such keys are ambiguous for cross-layer pairing.")
        else:
            texts.append("No subject/timepoint columns resolved - pass subject_column/time_column to check "
                         "subject-time duplicates.")
        # name the layer this session lacks, whichever slot the present one came from
        if layer1 == "microbiome":
            how = f"the {layer2} table as df2"
        else:
            how = "the microbiome table as df and this table as df2"
        texts.append(f"Run the module again with {how} to check cross-layer sample "
                     "correspondence (exact IDs, or a design key from metadata columns).")
    texts.append(f"Engine: {ENGINE} (platform QC check - deterministic ID/design-key bookkeeping, no model "
                 f"fitting). Reference: {REFERENCE}")

    # ── result tables ──
    linkage_table = pd.DataFrame(rows, columns=_TABLE_COLUMNS)
    prio = {"ambiguous": 0, "unmatched": 1, "by_design_key": 2, "exact_id": 3}
    problems = [r for r in rows if r["match_type"] in ("unmatched", "ambiguous") or r["flags"]]
    problems.sort(key=lambda r: prio[r["match_type"]])          # stable: keeps layer-1 order
    n_problems = len(problems)
    show = pd.DataFrame(problems[:10], columns=_TABLE_COLUMNS) if problems else linkage_table.head(10)
    significant = top_table(show, n=10, columns=_TABLE_COLUMNS)

    return sanitize_json({
        "method": MODULE,
        "module": MODULE,
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_STYLE, REFERENCE, FIDELITY_NOTE),
        "parameters": {
            "subject_column": subject_column, "time_column": time_column,
            "site_column": site_column, "link_by": list(link_by or []),
            "resolved": {"design_key_columns": [str(c) for c in design_cols],
                         "subject": subj_col, "timepoint": time_col, "site": site_col},
            "unresolved_requested_columns": unresolved,
        },
        "n_samples": int(n1),
        "statistics": stats,
        "linkage_table": linkage_table,
        "metadata_coverage": cov1,
        "metadata_coverage_layer2": cov2,
        "unmatched_layer1_samples": [r["sample_layer1"] for r in rows if r["match_type"] == "unmatched"],
        "unmatched_layer2_samples": unmatched2,
        "ambiguous_samples": {"layer1": amb1, "layer2": amb2},
        "duplicate_subject_time_keys": int(dup_keys),
        "report_table": {"title": f"Sample linkage (one row per {layer1} sample)", "rows": linkage_table},
        "significant_features": significant,
        "n_significant": int(n_problems),
        "plot_data": bar,
        "plots": plots,
        "report_text": texts,
    })
