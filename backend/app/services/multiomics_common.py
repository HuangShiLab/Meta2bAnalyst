"""
Meta2bAnalyst - shared helpers for the multi-omics modules.

The modules built for the multi-omics eight-step protocol (the analysis
order a reading guide to Muller, Bamberger & Borenstein, Nat. Microbiol.
2026, 11:1153-1167, proposes for metagenome + metabolome data; the review
itself organises methods by four research questions) share one contract,
kept here so they cannot drift apart:

* session tables arrive **features x samples** (how sessions store them) and
  every helper below works on **samples x features**; the executor binding
  transposes;
* two layers are aligned on sample IDs, or -- when the layers name the same
  sample differently -- on a *design key* built from metadata columns
  (subject, timepoint, site), never by guessing;
* confounders are handled by residualising on a numeric design matrix, so
  "adjusted for age, sex, batch" means the same thing in every module;
* every result carries an ``engine`` record saying what actually computed it.

Nothing here calls R, torch or the network.
"""
from __future__ import annotations

import logging
import math
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

#: fewer paired samples than this and no cross-omics statistic is worth reporting
MIN_PAIRED_SAMPLES = 3

#: the vocabulary every module uses to say how close it is to the published method
FIDELITY_PUBLISHED = "published software"
FIDELITY_REIMPLEMENTATION = "reimplementation"
FIDELITY_STYLE = "in the style of"
FIDELITY_APPROXIMATION = "approximation"


# ──────────────────────────────────────────────────────────────────────────────
# JSON safety and disclosure
# ──────────────────────────────────────────────────────────────────────────────

def sanitize_json(obj: Any) -> Any:
    """Recursively convert numpy / pandas objects to JSON-native types."""
    if isinstance(obj, (np.bool_, np.bool)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, np.ndarray):
        return sanitize_json(obj.tolist())
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [sanitize_json(v) for v in obj]
    if isinstance(obj, pd.DataFrame):
        return sanitize_json(obj.to_dict(orient="records"))
    if isinstance(obj, pd.Series):
        return sanitize_json(obj.to_dict())
    if isinstance(obj, (pd.Timestamp,)):
        return obj.isoformat()
    return obj


def engine_record(engine: str, fidelity: str, reference: str, note: str = "") -> Dict[str, str]:
    """What computed a result and how far it is from the published method."""
    return {"engine": engine, "fidelity": fidelity, "reference": reference, "note": note}


def top_table(df: pd.DataFrame, n: int = 10, columns: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """First ``n`` rows of a result table as records (what the PDF report renders).

    Rounds floats to 4 significant decimals so the report table stays readable.
    """
    if df is None or len(df) == 0:
        return []
    out = df.head(n)
    if columns:
        out = out[[c for c in columns if c in out.columns]]
    rows = sanitize_json(out.reset_index().to_dict(orient="records"))
    for row in rows:
        for k, v in row.items():
            if isinstance(v, float):
                row[k] = float(f"{v:.4g}")
    return rows


# ──────────────────────────────────────────────────────────────────────────────
# Orientation and alignment
# ──────────────────────────────────────────────────────────────────────────────

def to_samples_x_features(df: pd.DataFrame, name: str = "layer") -> pd.DataFrame:
    """Session table (features x samples) -> samples x features, numeric, finite."""
    if df is None or df.size == 0:
        raise ValueError(f"{name} table is empty")
    x = df.T.apply(pd.to_numeric, errors="coerce").astype(float)
    x = x.replace([np.inf, -np.inf], np.nan)
    dead = [c for c in x.columns if c not in x.dropna(axis=1, how="all").columns]
    if dead:
        x = x.drop(columns=dead)
        logger.info("%s: dropped %d all-NaN features", name, len(dead))
    if x.shape[1] == 0:
        raise ValueError(f"{name} table has no numeric features")
    x.index = [str(s) for s in x.index]
    x.columns = [str(c) for c in x.columns]
    return x


def resolve_link_columns(link_by: Optional[Sequence[str]], metadata_df: Optional[pd.DataFrame]) -> List[str]:
    """Keep only the link columns that exist in the metadata; None -> no design key.

    A single comma-separated string (``"subject,week"`` -- how an LLM agent tends
    to pass the parameter) is split into column names instead of being iterated
    character by character.
    """
    if not link_by or metadata_df is None:
        return []
    if isinstance(link_by, str):
        link_by = [p.strip() for p in link_by.split(",") if p.strip()]
    cols = {str(c).lower(): c for c in metadata_df.columns}
    out = []
    for c in link_by:
        got = cols.get(str(c).lower())
        if got is not None:
            out.append(got)
    return out


def check_orientation(df: Optional[pd.DataFrame], metadata_df: Optional[pd.DataFrame],
                      name: str = "layer") -> None:
    """Reject a session table that looks transposed.

    Session tables arrive FEATURES x SAMPLES (rows = features, columns = sample
    IDs).  When metadata is supplied there is a reliable way to detect the
    wrong orientation: the columns then hold the sample IDs and should meet the
    metadata index.  If NO column matches the metadata but most row labels do,
    the table was almost certainly passed samples x features -- which every
    downstream helper would silently transpose into feature-named "samples"
    and report misleading numbers.  Raises ValueError in that case; without
    metadata (or without any such signal) the check stays silent, because a
    table whose sample IDs simply differ from the metadata is legitimate.
    """
    if df is None or metadata_df is None or len(metadata_df) == 0 or len(df) == 0 or df.shape[1] == 0:
        return
    meta_idx = {str(s) for s in metadata_df.index}
    if len(meta_idx) < 2:
        return
    cols = {str(c) for c in df.columns}
    rows = {str(r) for r in df.index}
    if cols & meta_idx:
        return
    n_rows_in_meta = len(rows & meta_idx)
    if rows and n_rows_in_meta >= max(3, 0.5 * len(rows)):
        raise ValueError(
            f"the {name} table looks transposed: none of its columns match the metadata "
            f"sample IDs, but {n_rows_in_meta}/{len(rows)} of its row labels do.  Session "
            "tables are features x samples (rows = features, columns = sample IDs) - "
            "transpose the table before calling this module")


def missing_column_error(module: str, kind: str, column: Optional[str],
                        metadata_df: Optional[pd.DataFrame], what: str) -> ValueError:
    """A refusal a user can act on: which column parameter, what it must hold,
    and what the metadata offers (plans that omit the parameter used to get
    "Subject column 'None' not found in metadata.")."""
    given = (f"{kind} '{column}' is not in the metadata" if column
             else f"no {kind} was given (pass it as '{kind.replace(' ', '_')}')")
    have = (", ".join(str(c) for c in metadata_df.columns)
            if isinstance(metadata_df, pd.DataFrame) else "none (no metadata uploaded)")
    return ValueError(f"{module} needs a metadata column {what}; {given}. Metadata columns: {have}.")


#: the Agent modules that pair two layers through the subject instead of the sample ID
SUBJECT_PAIRED_MODULES = ("cross_site_permanova", "cross_site_network", "cross_site_concordance",
                          "gbdt_interaction", "cross_omics_gbdt")


def merged_site_hint(df1, df2, minimum: int = MIN_PAIRED_SAMPLES) -> Optional[str]:
    """``df1`` merges several body sites -- the sentence that says what to do.

    A multi-site session keeps one microbiome table whose sample IDs are the
    visit IDs plus a site suffix (``S1_gut`` / ``S1_nasal``) while the
    metabolome names the visits (``S1``). No analysis that pairs layers by
    sample ID finds a shared ID between them. Returns None when the two
    tables are not in that layout.
    """
    if df1 is None or df2 is None or df1.shape[1] == 0 or df2.shape[1] == 0:
        return None
    ids1 = [str(c) for c in df1.columns]
    ids2 = {str(c) for c in df2.columns}
    stems: Dict[str, List[str]] = {}
    for sample in ids1:
        stem = re.sub(r"_[A-Za-z0-9]+$", "", sample)
        if stem != sample:
            stems.setdefault(stem, []).append(sample)
    matched = [s for s in stems if s in ids2]
    if len(matched) < minimum:
        return None
    suffixes = sorted({sample[len(stem):] for stem in matched for sample in stems[stem]})
    first = sorted(stems[matched[0]])[0]
    return (
        f"The first table merges several body sites in one sample set: its sample IDs are those of "
        f"the second table plus a site suffix ({', '.join(suffixes[:6])}; e.g. {first} is visit "
        f"{matched[0]} at that site), and analyses that pair two layers by sample ID cannot read it. "
        "For sample-level two-layer analyses upload one body site per session, with sample IDs that "
        "match the second table. For cross-site questions use the Agent modules that pair the layers "
        f"through the subject: {', '.join(SUBJECT_PAIRED_MODULES)} "
        "(cross_omics_gbdt with its site parameter)."
    )


def site_suffixes(sample_ids, minimum: int = 3) -> List[str]:
    """The site suffixes of a table that merges body sites, or [].

    ``S1_gut`` / ``S1_nasal`` / ``S2_gut`` / …: at least ``minimum`` sample
    stems that each occur with two or more suffixes. Ordinary IDs with one
    hyphenated or underscored part (``S1_A``, ``Sample_2``) do not qualify.
    """
    stems: Dict[str, set] = {}
    for sample in sample_ids:
        sample = str(sample)
        stem = re.sub(r"_[A-Za-z0-9]+$", "", sample)
        if stem != sample:
            stems.setdefault(stem, set()).add(sample[len(stem):])
    repeated = [s for s, found in stems.items() if len(found) >= 2]
    if len(repeated) < minimum:
        return []
    return sorted({suffix for s in repeated for suffix in stems[s]})


def merged_table_note(df, minimum: int = 3) -> Optional[str]:
    """One table that merges body sites -- why a group comparison on it misleads.

    A genus of the gut is zero in every nasal row; a group difference seen
    at one site is diluted by the other site's rows (on the iPOP example:
    9 gut genera at p < 0.05 Healthy vs non-healthy, 0 once the nasal rows
    are added under the same group labels).
    """
    suffixes = site_suffixes([] if df is None else df.columns, minimum)
    if not suffixes:
        return None
    return (
        f"This table merges body sites: its sample IDs carry a site suffix ({', '.join(suffixes[:6])}), "
        "so every row of the other site(s) enters the same group comparison with a zero for a feature "
        "that does not occur there, and a difference seen at one site is diluted. Run this analysis on "
        "one body site's table (strip the suffix, or upload the per-site tables), or use a module that "
        "models the site."
    )


def shared_samples_error(df1, df2, n_common: int, minimum: int = MIN_PAIRED_SAMPLES) -> str:
    """Why a two-table analysis cannot run, with what each table holds.

    The services used to answer "Need >=3 common samples, got 0" -- true, and
    no help to someone whose microbiome table merges body sites.
    """
    ids1 = [str(c) for c in df1.columns] if df1 is not None else []
    ids2 = [str(c) for c in df2.columns] if df2 is not None else []
    text = (f"Need >= {minimum} samples shared by both tables, got {n_common}. The first table has "
            f"{len(ids1)} samples (e.g. {', '.join(ids1[:3])}) and the second has {len(ids2)} "
            f"(e.g. {', '.join(ids2[:3])}); the tables are paired by sample ID.")
    if n_common == 0:
        hint = merged_site_hint(df1, df2, minimum)
        if hint:
            text += " " + hint
    return text


def _keys(index: Sequence[str], meta: Optional[pd.DataFrame], link_by: Sequence[str]) -> pd.Series:
    """Design key per sample ID (tuple of the link columns' values); samples
    without metadata or with a missing key value are left out."""
    sub = meta.reindex(list(index))[list(link_by)]
    ok = sub.notna().all(axis=1).values
    keys = [tuple(str(v) for v in row) for row in sub.values[ok]]
    return pd.Series(keys, index=[s for s, o in zip(index, ok) if o], dtype=object)


def align_layers(
    df: Optional[pd.DataFrame],
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    link_by: Optional[Sequence[str]] = None,
    min_samples: int = MIN_PAIRED_SAMPLES,
    with_metadata: bool = False,
) -> Dict[str, Any]:
    """Restrict the layers to the samples they share, and return them samples x features.

    Sample identity is the sample ID, or -- when ``link_by`` names metadata
    columns (e.g. subject and timepoint) -- the design key built from them.
    A design key that occurs twice inside one layer is ambiguous and is
    dropped rather than paired arbitrarily; the counts are returned so the
    caller can report what was lost.

    Returns ``X`` (first layer), ``Y`` (second layer or None), ``meta``
    (metadata rows of the kept samples), ``samples`` (their IDs in layer 1)
    and the bookkeeping ``n_*`` keys.  Raises ValueError when fewer than
    ``min_samples`` samples are shared.
    """
    X = to_samples_x_features(df, "microbiome")
    Y = to_samples_x_features(df2, "metabolome") if df2 is not None else None
    # duplicate sample IDs would be expanded silently by the label-based .loc
    # alignment below (and zero distances between the twins would enter every
    # distance statistic): keep the first occurrence and count the drop
    dup1 = pd.Index(X.index).duplicated(keep="first")
    n_dup1 = int(dup1.sum())
    if n_dup1:
        logger.info("microbiome: dropped %d duplicate sample ID(s)", n_dup1)
        X = X.loc[~dup1]
    n_dup2 = 0
    if Y is not None:
        dup2 = pd.Index(Y.index).duplicated(keep="first")
        n_dup2 = int(dup2.sum())
        if n_dup2:
            logger.info("metabolome: dropped %d duplicate sample ID(s)", n_dup2)
            Y = Y.loc[~dup2]
    meta = metadata_df if metadata_df is not None else None
    if meta is not None:
        meta = meta.copy()
        meta.index = [str(s) for s in meta.index]
        meta = meta[~meta.index.duplicated(keep="first")]
    link = resolve_link_columns(link_by, meta)
    out: Dict[str, Any] = {"link_by": link, "n_duplicate_layer1": n_dup1,
                           "n_duplicate_layer2": n_dup2}

    if link:
        # the design key needs every layer's sample to be in the metadata
        def _layer(frame, total):
            keys = _keys(frame.index, meta, link)
            n_no_meta = int(total - len(keys))
            ambiguous = int(keys.duplicated(keep=False).sum())
            keys = keys[~keys.duplicated(keep=False)]
            return frame.loc[keys.index], pd.Series(list(keys.values), index=list(keys.index), dtype=object), ambiguous, n_no_meta

        X, kx, amb1, nometa1 = _layer(X, X.shape[0])
        n1 = int(X.shape[0])
        s1, s2, amb2, nometa2, n2 = list(X.index), [], 0, 0, 0
        if Y is not None:
            Y, ky, amb2, nometa2 = _layer(Y, Y.shape[0])
            n2 = int(Y.shape[0])
            common = set(kx.values) & set(ky.values)
            s1 = [s for s, k in kx.items() if k in common]
            s2 = [s for s, k in ky.items() if k in common]
            X, Y = X.loc[s1], Y.loc[s2]
            out["samples_layer2"] = s2
        if meta is not None:
            meta = meta.loc[s1]
        out.update(n_exact=0, n_by_design=int(len(s1)), n_ambiguous=int(amb1 + amb2),
                   n_without_metadata=int(nometa1 + nometa2),
                   n_unmatched_layer1=int(n1 - len(s1)), n_unmatched_layer2=int(n2 - len(s2)))
    else:
        if Y is not None:
            n1_all, n2_all = int(X.shape[0]), int(Y.shape[0])
            common = [s for s in X.index if s in set(Y.index)]
            if not common:
                out["unpaired_hint"] = merged_site_hint(X.T, Y.T, min_samples)
            X, Y = X.loc[common], Y.loc[common]
            out["samples_layer2"] = list(common)
            out["n_unmatched_layer1"] = int(n1_all - len(common))
            out["n_unmatched_layer2"] = int(n2_all - len(common))
        if meta is not None and (with_metadata or Y is None):
            # metadata is only ever *joined* here, never used to drop samples,
            # unless the caller asked for it explicitly
            keep = [s for s in X.index if s in set(meta.index)]
            if with_metadata:
                n_before = int(X.shape[0]) + (int(Y.shape[0]) if Y is not None else 0)
                X = X.loc[keep]
                if Y is not None:
                    Y = Y.loc[keep]
                meta = meta.loc[keep]
                out["n_without_metadata"] = int(n_before - int(X.shape[0])
                                                - (int(Y.shape[0]) if Y is not None else 0))
        out.update(n_exact=int(X.shape[0]), n_by_design=0, n_ambiguous=0)

    if Y is not None and not link:
        # reorder the second layer to the first layer's sample order
        Y = Y.loc[X.index]
    out["samples"] = [str(s) for s in X.index]
    out["X"], out["Y"], out["meta"] = X, Y, meta
    n = int(X.shape[0])
    out["n_samples"] = n
    if n < min_samples:
        # name the actual cause: an ambiguous design key, samples without a
        # metadata row, or simply no shared ID
        if link:
            if out.get("n_ambiguous"):
                detail = (f" (design key {link}: {out['n_ambiguous']} sample(s) share their key "
                          f"with another sample of the same layer and were left unpaired; add the "
                          f"timepoint / visit column that tells the samples apart)")
            elif out.get("n_without_metadata"):
                detail = (f" (design key {link}: {out['n_without_metadata']} sample(s) have no "
                          f"metadata row or lack a key value; the metadata must list the design "
                          f"columns for the sample IDs of both layers)")
            else:
                detail = f" (design key {link}: the two layers share no key value)"
        elif Y is not None:
            # a microbiome table that merges body sites behind a site suffix
            # is the usual reason two layers of one study share nothing
            if out.get("unpaired_hint"):
                detail = " (" + out["unpaired_hint"] + ")"
            else:
                detail = (" (the layers share no sample ID; when the two assays name the same sample "
                          "differently, pair them with link_by = [subject, timepoint])")
        else:
            detail = ""
        raise ValueError(
            f"only {n} sample(s) shared between the layers after alignment"
            + detail
            + f"; at least {min_samples} are needed")
    return out


# ──────────────────────────────────────────────────────────────────────────────
# Transformations
# ──────────────────────────────────────────────────────────────────────────────

def close_rows(X: pd.DataFrame) -> pd.DataFrame:
    """Row-normalise to proportions (a no-op for tables that already are)."""
    tot = X.sum(axis=1)
    return X.div(tot.where(tot > 0), axis=0)


def clr_transform(X: pd.DataFrame, pseudocount: Any = "halfmin") -> pd.DataFrame:
    """Centred log-ratio of a compositional table, zeros handled by multiplicative replacement.

    ``pseudocount='halfmin'`` uses half the smallest non-zero value in the
    table as the replacement delta (capped so the zeros of a row never take
    more than half its mass); a float is taken as the delta itself.  Non-zero
    parts are scaled by (1 - z * delta), z being the row's zero count
    (Martin-Fernandez et al. 2003).  Samples with no non-zero feature come
    out as NaN.
    """
    P = close_rows(X.astype(float))
    vals = P.values
    nz = vals[~np.isnan(vals) & (vals > 0)]
    if nz.size == 0:
        raise ValueError("no non-zero values to transform")
    delta = 0.5 * nz.min() if pseudocount == "halfmin" else float(pseudocount)
    z = (vals == 0).sum(axis=1, keepdims=True)
    cap = np.where(z[:, 0] > 0, 0.5 / np.maximum(z[:, 0], 1), np.inf)
    delta = float(min(delta, cap.min()))
    rep = np.where(vals == 0, delta, vals * (1.0 - z * delta))
    rep = np.where(np.isnan(vals), np.nan, rep)
    lg = np.log(rep)
    out = lg - np.nanmean(lg, axis=1, keepdims=True)
    frame = pd.DataFrame(out, index=X.index, columns=X.columns)
    #: the replacement actually used, so callers can disclose it
    frame.attrs["pseudocount"] = delta
    return frame


def prepare_metabolome(Y: pd.DataFrame, transform: str = "log", offset: float = 1.0) -> pd.DataFrame:
    """Metabolome intensities -> analysis scale.

    ``log``: log(x + offset), which needs non-negative values (the common
    case for raw or sum-normalised intensities); ``zscore``: per-feature
    standardisation, which accepts negative values; ``none``.
    """
    Y = Y.astype(float)
    if transform == "none":
        return Y
    if transform == "log":
        if (Y < 0).any().any():
            raise ValueError(
                "metabolome table holds negative values; use transform='zscore' "
                "(already-scaled data) or supply non-negative intensities")
        return np.log(Y + offset)
    if transform == "zscore":
        mu = Y.mean(axis=0)
        sd = Y.std(axis=0, ddof=0).replace(0, np.nan)
        return ((Y - mu) / sd).fillna(0.0)
    raise ValueError(f"unknown metabolome transform {transform!r}")


def fill_feature_mean(M: pd.DataFrame) -> pd.DataFrame:
    """Replace missing values by the feature mean (zeros for all-missing features)."""
    return M.fillna(M.mean(axis=0)).fillna(0.0)


# ──────────────────────────────────────────────────────────────────────────────
# Covariates
# ──────────────────────────────────────────────────────────────────────────────

def resolve_covariates(covariates: Optional[Sequence[str]], meta: Optional[pd.DataFrame]) -> List[str]:
    """Covariate columns in the given order, matched to the metadata's columns case-insensitively.

    A covariate the metadata does not hold is refused, naming it: the executor may then
    filter the list with a record (its one retry), but the module must not drop it on its
    own. It used to, silently, so a plan that asked to adjust for a column the session
    lacked ran without it and said so only in the covariates the result lists."""
    if not covariates:
        return []
    if meta is None:
        raise ValueError(f"covariates {list(covariates)} not found in the metadata: the session has no metadata; "
                         "adjustment set must be explicit")
    lookup = {str(c).lower(): c for c in meta.columns}
    missing = [c for c in covariates if lookup.get(str(c).strip().lower()) is None]
    if missing:
        raise ValueError(f"covariates {missing} not found in the metadata columns {list(meta.columns)}; "
                         "adjustment set must be explicit")
    out: List[str] = []
    for c in covariates:
        got = lookup[str(c).strip().lower()]
        if got not in out:
            out.append(got)
    return out


def design_matrix(meta: pd.DataFrame, covariates: Sequence[str]) -> Tuple[np.ndarray, List[str]]:
    """Numeric design for a covariate set, with an intercept first.

    Numeric columns enter as they are (missing -> column median, plus a
    missing indicator when anything was missing); everything else is one-hot
    encoded with the first level dropped.  A covariate that is constant after
    encoding contributes nothing and is dropped, so the design stays
    full rank whatever the metadata holds.
    """
    n = len(meta)
    cols: List[np.ndarray] = [np.ones(n)]
    labels: List[str] = ["intercept"]
    for c in covariates:
        s = meta[c]
        num = pd.to_numeric(s, errors="coerce")
        if num.notna().mean() >= 0.95 and (meta[c].dtype.kind in "if" or num.nunique(dropna=True) > 12):
            v = num.astype(float)
            med = v.median()
            if v.isna().any():
                cols.append(v.isna().astype(float).values)
                labels.append(f"{c}:missing")
            v = v.fillna(med if pd.notna(med) else 0.0)
            if v.std(ddof=0) > 0 or v.nunique() > 1:
                cols.append(v.values)
                labels.append(c)
            continue
        levels = sorted(str(v) for v in s.dropna().unique())
        if len(levels) < 2:
            continue
        for lev in levels[1:]:
            ind = (s.astype(str) == lev).astype(float).values
            if ind.std(ddof=0) > 0:
                cols.append(ind)
                labels.append(f"{c}={lev}")
    D = np.column_stack(cols)
    # drop columns that are collinear with earlier ones (QR with rank detection)
    q, r = np.linalg.qr(D)
    keep = [0]
    for j in range(1, D.shape[1]):
        trial = D[:, keep + [j]]
        if np.linalg.matrix_rank(trial, tol=1e-8) == trial.shape[1]:
            keep.append(j)
    D = D[:, keep]
    return D, [labels[j] for j in keep]


def residualise(M: np.ndarray, D: np.ndarray) -> np.ndarray:
    """Residuals of each column of ``M`` after least-squares regression on ``D``."""
    if D.shape[1] <= 1:
        return M - D @ np.linalg.lstsq(D, M, rcond=None)[0]
    beta, *_ = np.linalg.lstsq(D, M, rcond=None)
    return M - D @ beta


# ──────────────────────────────────────────────────────────────────────────────
# Association statistics
# ──────────────────────────────────────────────────────────────────────────────

def _rank2d(M: np.ndarray) -> np.ndarray:
    """Column-wise average ranks with NaN propagated (rank of NaN = NaN)."""
    out = np.full_like(M, np.nan, dtype=float)
    for j in range(M.shape[1]):
        col = M[:, j]
        ok = ~np.isnan(col)
        if ok.sum() == 0:
            continue
        out[ok, j] = pd.Series(col[ok]).rank().values
    return out


def corr_matrix(A: np.ndarray, B: np.ndarray, method: str = "spearman") -> np.ndarray:
    """Correlation of every column of ``A`` with every column of ``B`` (p x q).

    Columns are standardised pair-wise on their common non-missing rows, so
    missing values are handled without imputation.  ``pearson`` or
    ``spearman`` (Spearman = Pearson of the ranks).  Constant columns give 0.
    """
    A = _rank2d(A) if method == "spearman" else np.asarray(A, float)
    B = _rank2d(B) if method == "spearman" else np.asarray(B, float)
    p, q = A.shape[1], B.shape[1]
    out = np.zeros((p, q))
    if p * q <= 4 * A.shape[0]:
        for i in range(p):
            for j in range(q):
                ok = ~(np.isnan(A[:, i]) | np.isnan(B[:, j]))
                if ok.sum() > 2:
                    out[i, j] = _safe_corr(A[ok, i], B[ok, j])
        return out
    # dense case: impute ranks by the column mean, then one matrix product
    Ai = np.where(np.isnan(A), np.nanmean(A, axis=0, keepdims=True), A)
    Bi = np.where(np.isnan(B), np.nanmean(B, axis=0, keepdims=True), B)
    Ac = Ai - Ai.mean(axis=0, keepdims=True)
    Bc = Bi - Bi.mean(axis=0, keepdims=True)
    an = np.sqrt((Ac ** 2).sum(axis=0))
    bn = np.sqrt((Bc ** 2).sum(axis=0))
    denom = np.outer(an, bn)
    with np.errstate(divide="ignore", invalid="ignore"):
        R = (Ac.T @ Bc) / denom
    R[~np.isfinite(R)] = 0.0
    return R


def _safe_corr(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    d = math.sqrt(float(a @ a) * float(b @ b))
    return float(a @ b) / d if d > 0 else 0.0


def correlation_pvalues(R: np.ndarray, n: int, n_covariates: int = 0) -> np.ndarray:
    """Two-sided t-approximation p-values for a correlation matrix."""
    from scipy.stats import t as tdist
    df = max(n - 2 - n_covariates, 1)
    r = np.clip(np.abs(R), 0.0, 1 - 1e-12)
    stat = r * np.sqrt(df / (1 - r ** 2))
    P = 2 * tdist.sf(stat, df)
    P[~np.isfinite(P)] = 1.0
    return P


def bh_fdr(p: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg q-values (same values as statsmodels' ``fdr_bh``)."""
    p = np.asarray(p, float)
    flat = p.ravel()
    q = np.ones_like(flat)
    ok = np.isfinite(flat)
    idx = np.where(ok)[0]
    if idx.size:
        order = idx[np.argsort(flat[idx], kind="mergesort")]
        ranked = flat[order] * len(order) / (np.arange(len(order)) + 1)
        q[order] = np.minimum.accumulate(ranked[::-1])[::-1]
    return np.clip(q, 0, 1).reshape(p.shape)


def variance_partition(y: np.ndarray, x: np.ndarray, D: np.ndarray) -> Dict[str, float]:
    """How much of ``y`` the covariates explain, and how much ``x`` adds on top."""
    r_y = residualise(y.reshape(-1, 1), D).ravel()
    r_x = residualise(x.reshape(-1, 1), D).ravel()
    sst = float(np.var(y)) or float("nan")
    r2_cov = 1 - float(np.var(r_y)) / sst if sst else float("nan")
    r = _safe_corr(r_x, r_y)
    return {"r2_covariates": r2_cov, "partial_r": r, "partial_r2": r * r}


# ──────────────────────────────────────────────────────────────────────────────
# Distances
# ──────────────────────────────────────────────────────────────────────────────

def gower_distance(meta: pd.DataFrame) -> np.ndarray:
    """Gower dissimilarity between samples over every usable metadata column.

    Numeric columns contribute |difference| / range; categorical columns
    contribute 0 or 1.  Columns that are constant, all-missing or the sample
    ID itself are skipped.  With nothing usable the result is all zeros.
    """
    cols = []
    for c in meta.columns:
        s = meta[c]
        if s.astype(str).nunique(dropna=True) < 2:
            continue
        num = pd.to_numeric(s, errors="coerce")
        if num.notna().mean() >= 0.95:
            v = num.astype(float)
            rng = v.max() - v.min()
            cols.append(("num", v.fillna(v.median()).to_numpy(dtype=float) / (rng if rng > 0 else 1.0)))
        else:
            # pandas 3 str columns are Arrow-backed: .values is not an ndarray
            cols.append(("cat", np.asarray(s.astype(str), dtype=object)))
    n = len(meta)
    if not cols:
        return np.zeros((n, n))
    acc = np.zeros((n, n))
    for kind, v in cols:
        if kind == "num":
            acc += np.abs(v[:, None] - v[None, :])
        else:
            acc += (v[:, None] != v[None, :]).astype(float)
    return acc / len(cols)


def mantel_r(dx: np.ndarray, dy: np.ndarray, method: str = "spearman") -> float:
    """Correlation of the lower triangles of two distance matrices."""
    iu = np.tril_indices(dx.shape[0], -1)
    a, b = dx[iu], dy[iu]
    if method == "spearman":
        a = pd.Series(a).rank().values
        b = pd.Series(b).rank().values
    return _safe_corr(a, b)


def permutation_pvalue(observed: float, null: np.ndarray, alternative: str = "two-sided") -> float:
    """Permutation p-value with the +1 correction (the observed is one permutation).

    A null statistic within reduction-order noise of the observed one is a tie
    - a permuted labelling that is the observed one up to group order, for
    instance - and counts as at least as extreme. Compared exactly, which side
    of ``>=`` such a value falls on depends on how a library happened to sum
    it, and the p-value moves by one permutation between two runs.
    """
    null = np.asarray(null, float)
    null = null[np.isfinite(null)]
    if null.size == 0:
        return float("nan")
    tol = 1e-12 * max(1.0, abs(observed))
    if alternative == "greater":
        hits = (null >= observed - tol).sum()
    elif alternative == "less":
        hits = (null <= observed + tol).sum()
    else:
        hits = (np.abs(null) >= abs(observed) - tol).sum()
    return float((hits + 1) / (null.size + 1))


# ──────────────────────────────────────────────────────────────────────────────
# Prediction
# ──────────────────────────────────────────────────────────────────────────────

def group_safe_folds(
    y: np.ndarray,
    groups: np.ndarray,
    n_splits: int,
    n_repeats: int,
    seed: int,
    stratify: bool = True,
) -> List[Tuple[np.ndarray, np.ndarray]]:
    """Repeated K-fold splits in which no group lands in two folds.

    The repeats must really differ.  ``GroupKFold`` assigns groups to folds by
    group SIZE alone, so permuting rows (the earlier "rotation") left every
    repeat identical and the interval over repeats degenerate.  Labels are
    stratified with ``StratifiedGroupKFold`` (scikit-learn >= 1.0); for
    regression targets a seeded balanced assignment is used (largest groups
    first, ties broken by the shuffle, folds chosen among the smallest).

    Returns ``(train_idx, test_idx)`` pairs in the original row order,
    ``n_splits`` per repeat.
    """
    y = np.asarray(y)
    groups = np.asarray(groups)
    n = len(groups)
    splits: List[Tuple[np.ndarray, np.ndarray]] = []
    if stratify:
        from sklearn.model_selection import StratifiedGroupKFold

        for r in range(int(n_repeats)):
            cv = StratifiedGroupKFold(n_splits=int(n_splits), shuffle=True, random_state=int(seed) + r)
            splits.extend([(np.asarray(tr), np.asarray(te))
                           for tr, te in cv.split(np.zeros((n, 1)), y, groups)])
        return splits
    uniq, counts = np.unique(groups, return_counts=True)
    size_of = dict(zip(uniq.tolist(), counts.tolist()))
    for r in range(int(n_repeats)):
        rng = np.random.default_rng(int(seed) + r)
        order = uniq[np.argsort(-(counts + rng.random(counts.shape)), kind="stable")]
        fold_of: Dict[Any, int] = {}
        fold_n = np.zeros(int(n_splits), dtype=int)
        for g in order.tolist():
            lightest = np.flatnonzero(fold_n == fold_n.min())
            f = int(rng.choice(lightest))
            fold_of[g] = f
            fold_n[f] += size_of[g]
        assignment = np.array([fold_of[g] for g in groups.tolist()])
        for f in range(int(n_splits)):
            te = np.flatnonzero(assignment == f)
            tr = np.flatnonzero(assignment != f)
            if len(te) and len(tr):
                splits.append((tr, te))
    return splits


def repeated_cv_scores(
    X: np.ndarray,
    y: np.ndarray,
    fit_predict: Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray],
    n_splits: int = 5,
    n_repeats: int = 5,
    seed: int = 42,
    score: Callable[[np.ndarray, np.ndarray], float] = None,
    groups: Optional[np.ndarray] = None,
    stratify: bool = True,
) -> Dict[str, Any]:
    """Repeated K-fold out-of-fold predictions with one scorer.

    ``fit_predict(train_idx, test_idx) -> predictions`` is called for every
    test fold; everything that learns from data (scaling, feature selection,
    the model itself) must happen inside it.  Returns the per-repeat scores,
    their mean and percentile interval.  With ``groups`` no group is split
    across folds (``group_safe_folds``; the repeats differ).
    """
    from sklearn.model_selection import RepeatedStratifiedKFold, RepeatedKFold

    X = np.asarray(X)
    y = np.asarray(y)
    n = len(y)
    n_splits = int(max(2, min(n_splits, (len(np.unique(groups)) if groups is not None else n) // 2)))
    splits: List[Tuple[np.ndarray, np.ndarray]] = []
    if groups is not None:
        splits = group_safe_folds(y, np.asarray(groups), n_splits, n_repeats, seed, stratify)
    else:
        cv = (RepeatedStratifiedKFold if stratify else RepeatedKFold)(n_splits=n_splits, n_repeats=n_repeats, random_state=seed)
        splits.extend(list(cv.split(X, y if stratify else None)))
    scores, per_repeat = [], []
    n_per_repeat = max(1, len(splits) // max(n_repeats, 1))
    preds = np.full((len(splits), n), np.nan)
    for k, (tr, te) in enumerate(splits):
        p = np.asarray(fit_predict(tr, te), float).ravel()
        preds[k, te] = p
        s = score(y[te], preds[k, te]) if score is not None else float("nan")
        scores.append(s)
        if (k + 1) % n_per_repeat == 0:
            per_repeat.append(float(np.nanmean(scores[-n_per_repeat:])))
    arr = np.asarray([s for s in per_repeat if np.isfinite(s)], float)
    return {
        "scores": per_repeat,
        "mean": float(arr.mean()) if arr.size else float("nan"),
        "ci_low": float(np.percentile(arr, 2.5)) if arr.size else float("nan"),
        "ci_high": float(np.percentile(arr, 97.5)) if arr.size else float("nan"),
        "n_splits": n_splits,
        "n_repeats": n_repeats,
    }


def paired_difference(a: np.ndarray, b: np.ndarray, n_boot: int = 2000, seed: int = 42) -> Dict[str, float]:
    """Mean paired difference ``a - b`` with a percentile bootstrap interval and a two-sided p.

    The p-value comes from the bootstrap distribution re-centred under the
    null (each resample mean minus the observed mean), so an effect that is
    positive in every pair is not reported as insignificant merely because
    ordinary resamples cannot cross zero.
    """
    d = np.asarray(a, float) - np.asarray(b, float)
    d = d[np.isfinite(d)]
    if d.size == 0:
        return {"mean": float("nan"), "ci_low": float("nan"), "ci_high": float("nan"), "pvalue": float("nan"), "n": 0}
    rng = np.random.default_rng(seed)
    boots = np.array([rng.choice(d, size=d.size, replace=True).mean() for _ in range(n_boot)])
    centred = boots - d.mean()
    p = float((np.sum(np.abs(centred) >= abs(d.mean())) + 1) / (n_boot + 1))
    return {"mean": float(d.mean()), "ci_low": float(np.percentile(boots, 2.5)),
            "ci_high": float(np.percentile(boots, 97.5)), "pvalue": p, "n": int(d.size)}


# ──────────────────────────────────────────────────────────────────────────────
# Cluster stability
# ──────────────────────────────────────────────────────────────────────────────

def cluster_stability(
    cluster_fn: Callable[[np.ndarray, int], np.ndarray],
    n_samples: int,
    k_range: Sequence[int],
    n_bootstrap: int = 50,
    seed: int = 42,
) -> Dict[str, Any]:
    """Bootstrap stability of a clustering for every k in ``k_range``.

    ``cluster_fn(idx, k)`` returns labels for the samples ``idx`` at k
    clusters.  Each bootstrap resamples the samples with replacement, the
    clustering is recomputed, and every base cluster's Jaccard agreement with
    its best match is recorded.  A cluster that is chance will not re-form
    and scores near 0; one that is real scores near 1.

    A resample of a small data set can hold fewer distinct samples than
    clusters (12 samples drawn with replacement give 6-9 distinct ones); such
    a resample cannot be clustered and is skipped -- the count is reported as
    ``n_resamples_skipped`` per k, and the stability is the mean over the rest.
    """
    rng = np.random.default_rng(seed)
    all_idx = np.arange(n_samples)
    out: Dict[str, Any] = {"per_k": {}, "k_range": [int(k) for k in k_range]}
    for k in k_range:
        k = int(k)
        base = np.asarray(cluster_fn(all_idx, k))
        sizes = {int(c): int((base == c).sum()) for c in np.unique(base)}
        jacc = {int(c): [] for c in sizes}
        ari = []
        n_skipped = 0
        for _ in range(n_bootstrap):
            # resample WITH replacement: a sample drawn twice counts twice, in
            # both the base labels and the bootstrap labels
            boot = rng.choice(all_idx, size=n_samples, replace=True)
            if len(np.unique(boot)) <= k:
                n_skipped += 1
                continue
            lab = np.asarray(cluster_fn(boot, k))
            for c in sizes:
                in_base = base[boot] == c
                if in_base.sum() < 2:
                    continue
                # best Jaccard between the base cluster and any bootstrap cluster
                best = 0.0
                for b in np.unique(lab):
                    in_boot = lab == b
                    inter = float((in_base & in_boot).sum())
                    union = float((in_base | in_boot).sum())
                    if union:
                        best = max(best, inter / union)
                jacc[c].append(best)
            ari.append(_ari(base[boot], lab))
        per_cluster = {c: (float(np.mean(v)) if v else 0.0) for c, v in jacc.items()}
        out["per_k"][k] = {
            "sizes": sizes,
            "jaccard_per_cluster": per_cluster,
            "jaccard_mean": float(np.mean(list(per_cluster.values()))) if per_cluster else 0.0,
            "jaccard_min": float(np.min(list(per_cluster.values()))) if per_cluster else 0.0,
            "ari_mean": float(np.nanmean(ari)) if ari else 0.0,
            "n_resamples_used": int(len(ari)),
            "n_resamples_skipped": int(n_skipped),
        }
    return out


def _ari(a: np.ndarray, b: np.ndarray) -> float:
    from sklearn.metrics import adjusted_rand_score
    return float(adjusted_rand_score(a, b))


def consensus_matrix(cluster_fn: Callable[[np.ndarray, int], np.ndarray], n_samples: int, k: int,
                     n_bootstrap: int = 50, seed: int = 42) -> np.ndarray:
    """Fraction of bootstrap resamples in which two samples share a cluster."""
    rng = np.random.default_rng(seed)
    idx = np.arange(n_samples)
    co = np.zeros((n_samples, n_samples))
    cnt = np.zeros(n_samples)
    for _ in range(n_bootstrap):
        boot = rng.choice(idx, size=n_samples, replace=True)
        lab = np.asarray(cluster_fn(boot, int(k)))
        same = (lab[:, None] == lab[None, :]).astype(float)
        np.add.at(co, (np.repeat(boot, n_samples), np.tile(boot, n_samples)), same.ravel())
        cnt += np.bincount(boot, minlength=n_samples)
    with np.errstate(divide="ignore", invalid="ignore"):
        c = co / np.maximum(np.minimum(cnt[:, None], cnt[None, :]), 1)
    np.fill_diagonal(c, 1.0)
    return np.clip(c, 0, 1)
