"""
Meta2bAnalyst - Functional Analysis (KEGG Pathway Enrichment)

Over-representation analysis (one-sided Fisher exact test, BH-FDR) of a
foreground set of KOs against the KO -> KEGG pathway map.

What makes the result trustworthy, and what this module refuses to do:

* the pathway map is the real one, fetched from the KEGG REST API
  (``link/pathway/ko`` and ``list/pathway``) and cached on disk; the
  built-in demo map is used only under an explicit ``demo_mode=true`` and
  the result then says so;
* the features must be KOs (``K#####``, optionally with a suffix such as
  ``K00001|g__Bacteroides``); a taxon abundance table cannot be mapped to
  KEGG pathways, so the module fails and says what is needed instead
  (a functional table such as HUMAnN3 KO gene families, or an upstream
  functional inference);
* the foreground set must come from somewhere real -- a differential step on
  the same table (``diff_result_data`` / ``upstream_results`` /
  ``significant_features``); there is no "demo foreground".

Before 2026-12-19 this module ran the demo pathway map unconditionally and,
when nothing mapped, assigned KOs to features by a hash of the feature name.
That behaviour is gone; ``demo_mode`` keeps the demo map for teaching only.
"""
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.stats import fisher_exact, rankdata

logger = logging.getLogger(__name__)

# ─────────────────────────────── KEGG map & feature typing

_KO_RE = re.compile(r"^(?:ko:)?(K\d{5})(?=$|[|;,\s])")
_KEGG_CACHE_DIR = Path(os.environ.get("M2B_KEGG_CACHE_DIR", Path(tempfile.gettempdir()) / "meta2banalyst_kegg_cache"))
_KEGG_CACHE_FILE = _KEGG_CACHE_DIR / "ko_pathway_map.json"
_KEGG_CACHE_TTL = 30 * 24 * 3600          # the KO -> pathway map changes rarely; refresh monthly
_KEGG_LINK_CACHE: Optional[Dict[str, Any]] = None
_KEGG_TIMEOUT = 20

#: modules whose result carries a foreground set (``significant_features``)
_DIFFERENTIAL_MODULES = (
    "microbiome_marker", "metabolome_marker", "aldex2", "ancom_bc", "maaslin3", "songbird",
    "paired_differential_test", "differential_prevalence", "deseq2", "edger", "lefse", "opls_da",
)


#: MetaCyc pathway ids (HUMAnN3 pathway-abundance rows): UNMAPPED, GLYCOLYSIS, PWY-3841
_PATHWAY_ROW = re.compile(r"^(UNMAPPED|UNINTEGRATED|PWY-\d+|[A-Z0-9]+(_[A-Z0-9]+)+)$")


def is_ko_feature(feature_id: str) -> Optional[str]:
    """The KO of a feature id such as ``K00001``, ``ko:K00001`` or ``K00001|g__Bacteroides``; None if it is not a KO."""
    m = _KO_RE.match(str(feature_id).strip())
    return m.group(1) if m else None


def _kegg_get(url: str) -> str:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "Meta2bAnalyst/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=_KEGG_TIMEOUT) as response:
            return response.read().decode("utf-8")
    except Exception as e:  # noqa: BLE001 - reported to the caller as the reason
        raise RuntimeError(f"KEGG REST request failed ({url}): {e}") from e


def _parse_kegg_map(links: str, names: str) -> Dict[str, Dict[str, Any]]:
    pathway_names = {}
    for line in names.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            pid = parts[0].replace("path:", "").strip()
            pathway_names[pid] = parts[1].strip()
    out: Dict[str, Dict[str, Any]] = {}
    for line in links.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        ko = parts[0].replace("ko:", "").strip()
        pid = parts[1].replace("path:", "").strip()
        entry = out.setdefault(pid, {"name": pathway_names.get(pid, pid), "ko_list": []})
        entry["ko_list"].append(ko)
    for entry in out.values():
        entry["ko_list"] = sorted(set(entry["ko_list"]))
    return out


def kegg_link_ko_pathway(force_refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """The real KO -> KEGG pathway map: ``{pathway_id: {"name", "ko_list"}}``.

    Fetched from the KEGG REST API and cached in memory and on disk for
    ``_KEGG_CACHE_TTL`` seconds.  When KEGG cannot be reached, a disk cache
    of any age is used and its fetch time is recorded in ``_meta``; with no
    cache at all a RuntimeError explains that the map is needed.
    """
    global _KEGG_LINK_CACHE
    if _KEGG_LINK_CACHE is not None and not force_refresh:
        return _KEGG_LINK_CACHE
    cached = None
    if _KEGG_CACHE_FILE.exists():
        try:
            cached = json.loads(_KEGG_CACHE_FILE.read_text())
        except Exception:  # noqa: BLE001 - a corrupt cache is the same as none
            cached = None
    fresh = cached is not None and (time.time() - float(cached.get("_meta", {}).get("fetched_at", 0))) < _KEGG_CACHE_TTL
    if fresh and not force_refresh:
        _KEGG_LINK_CACHE = cached
        return cached
    try:
        # KO-based pathway ids (ko00010, ...) come from link/pathway/ko; their
        # names are listed by the KO-specific listing, not by list/pathway
        # (which returns the mapXXXXX reference ids)
        links = _kegg_get("https://rest.kegg.jp/link/pathway/ko")
        names = _kegg_get("https://rest.kegg.jp/list/pathway/ko")
        parsed = _parse_kegg_map(links, names)
        n_links = sum(len(v["ko_list"]) for v in parsed.values())
        if len(parsed) < 20 or n_links < 500:
            raise RuntimeError(f"KEGG returned a suspiciously small map ({len(parsed)} pathways, {n_links} KO links)")
        parsed["_meta"] = {"source": "KEGG REST API (link/pathway/ko, list/pathway/ko)",
                          "fetched_at": time.time(), "n_pathways": len(parsed), "n_ko_links": n_links}
        try:
            _KEGG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            _KEGG_CACHE_FILE.write_text(json.dumps(parsed))
        except Exception as e:  # noqa: BLE001 - a read-only filesystem must not fail the analysis
            logger.warning(f"could not write the KEGG cache: {e}")
        _KEGG_LINK_CACHE = parsed
        return parsed
    except RuntimeError as e:
        if cached is not None:
            age_h = (time.time() - float(cached.get("_meta", {}).get("fetched_at", 0))) / 3600
            logger.warning(f"{e}; using the disk cache fetched {age_h:.1f} h ago")
            cached["_meta"]["stale_cache"] = True
            _KEGG_LINK_CACHE = cached
            return cached
        raise RuntimeError(
            f"{e}. Pathway enrichment needs the KO -> pathway map; retry when the server can reach "
            f"rest.kegg.jp, or pre-populate {_KEGG_CACHE_FILE}.") from e


def get_mock_pathway_map() -> Dict[str, Dict[str, Any]]:
    """Built-in DEMO pathway map (15 hand-typed pathways, incomplete by design).

    Used only under ``demo_mode=true``; every result built from it carries
    ``is_demo`` and an ``unvalidated::`` provenance.
    """
    return {
        "ko00010": {
            "name": "Glycolysis / Gluconeogenesis",
            "ko_list": ["K00001", "K00002", "K00003", "K00134", "K00150", "K00873", "K00927", "K01623", "K01624", "K01803"],
        },
        "ko00020": {
            "name": "Citrate cycle (TCA cycle)",
            "ko_list": ["K00031", "K00030", "K00025", "K00026", "K00164", "K00174", "K00175", "K00234", "K00239", "K00240", "K00244", "K01681", "K01682", "K01647", "K01902", "K01903", "K01899", "K01900"],
        },
        "ko00030": {
            "name": "Pentose phosphate pathway",
            "ko_list": ["K00036", "K00033", "K01783", "K01807", "K01808", "K00615", "K00616", "K11440"],
        },
        "ko00190": {
            "name": "Oxidative phosphorylation",
            "ko_list": ["K00411", "K00412", "K00413", "K00414", "K00415", "K00416", "K00417", "K00418", "K00419", "K00420", "K02132", "K02133", "K02136", "K02137"],
        },
        "ko00230": {
            "name": "Purine metabolism",
            "ko_list": ["K00088", "K00758", "K00759", "K00760", "K00761", "K00762", "K00764", "K00856", "K00942", "K00944", "K01923", "K01933", "K01939", "K01945", "K11787"],
        },
        "ko00240": {
            "name": "Pyrimidine metabolism",
            "ko_list": ["K00074", "K00611", "K00758", "K00940", "K00942", "K01409", "K01465", "K01923", "K01937", "K01938"],
        },
        "ko00500": {
            "name": "Starch and sucrose metabolism",
            "ko_list": ["K00688", "K00693", "K00703", "K00705", "K01187", "K01193", "K01194", "K01208", "K01209"],
        },
        "ko00520": {
            "name": "Amino sugar and nucleotide sugar metabolism",
            "ko_list": ["K00730", "K00736", "K00790", "K00849", "K00973", "K00975", "K01784", "K02438"],
        },
        "ko00620": {
            "name": "Pyruvate metabolism",
            "ko_list": ["K00016", "K00024", "K00025", "K00026", "K00027", "K00028", "K00029", "K00116", "K00169", "K00170", "K00172", "K00174", "K00627", "K00873", "K01647", "K01681", "K01682", "K01895", "K01958", "K01959", "K01960"],
        },
        "ko00630": {
            "name": "Glyoxylate and dicarboxylate metabolism",
            "ko_list": ["K00024", "K00025", "K00026", "K00031", "K00116", "K00161", "K00162", "K00164", "K00174", "K00175", "K00600", "K00625", "K00626", "K01595", "K01610", "K01637", "K01638", "K01745", "K01847", "K01902", "K01903"],
        },
        "ko00640": {
            "name": "Propanoate metabolism",
            "ko_list": ["K00016", "K00022", "K00024", "K00134", "K00249", "K00634", "K00932", "K01692", "K01847", "K01908", "K01909"],
        },
        "ko00650": {
            "name": "Butanoate metabolism",
            "ko_list": ["K00022", "K00023", "K00024", "K00074", "K00232", "K00248", "K00634", "K00929", "K01034", "K01035", "K01036", "K01692", "K01895", "K01909"],
        },
        "ko00720": {
            "name": "Carbon fixation pathways in prokaryotes",
            "ko_list": ["K00024", "K00025", "K00026", "K00169", "K00170", "K00171", "K00172", "K00174", "K00175", "K00176", "K00177", "K00194", "K00195", "K00197", "K00239", "K00240", "K00241", "K00242", "K00244", "K00245", "K00246", "K00247", "K00625", "K00626", "K00925", "K01595", "K01601", "K01602", "K01902", "K01903", "K02437", "K03841", "K05282", "K14164", "K14165", "K14166", "K14167", "K14168", "K14169", "K14170", "K14171"],
        },
        "ko00910": {
            "name": "Nitrogen metabolism",
            "ko_list": ["K00370", "K00371", "K00372", "K00373", "K00374", "K00362", "K00363", "K00366", "K00367", "K00368", "K00369", "K00360", "K00361", "K02567", "K02568", "K02586", "K04561", "K10944", "K10945", "K10946"],
        },
        "ko02010": {
            "name": "ABC transporters",
            "ko_list": ["K01990", "K01992", "K01993", "K02003", "K02004", "K02005", "K02006", "K02007", "K02008", "K02009", "K02010", "K02011", "K02012", "K02013", "K02014", "K02015", "K02016", "K02017", "K02018", "K02019"],
        },
        "ko02020": {
            "name": "Two-component system",
            "ko_list": ["K02483", "K02488", "K02489", "K02490", "K02491", "K02492", "K02493", "K02494", "K02495", "K03406", "K03407", "K03408", "K03412", "K03413", "K03414", "K03415", "K03416", "K07636", "K07637", "K07638", "K07639", "K07640", "K07641", "K07642", "K07643", "K07644", "K07645", "K07646", "K07647", "K07648", "K07649", "K07650", "K07651", "K07652", "K07653", "K07654", "K07655", "K07656", "K07657", "K07658", "K07659", "K07660", "K07661", "K07662", "K07663", "K07664", "K07665", "K07666", "K07667", "K07668", "K07669", "K07670"],
        },
    }


# ─────────────────────────────── Enrichment Core


def hypergeometric_enrichment(
    significant_features: List[str],
    background_features: List[str],
    pathway_map: Dict[str, Dict[str, Any]],
    ko_mapping: Optional[Dict[str, Optional[str]]] = None,
) -> pd.DataFrame:
    """Perform hypergeometric enrichment (Fisher's exact test) for KEGG pathways.

    Args:
        significant_features: List of differentially abundant feature IDs.
        background_features: List of all background feature IDs.
        pathway_map: Dict {pathway_id: {name, ko_list}}.
        ko_mapping: Optional dict mapping feature_id -> KO. If None, features
            are treated as KO identifiers directly.

    Returns:
        DataFrame with columns:
            pathway_id, pathway_name, count, background_count, ratio,
            pvalue, padj, neg_log10_p, gene_ratio, bg_ratio.
    """
    sig_set = set(significant_features)
    bg_set = set(background_features)
    n_sig = len(sig_set)
    n_bg = len(bg_set)

    if n_sig == 0 or n_bg == 0:
        return pd.DataFrame()

    results = []
    ko_map = ko_mapping or {}

    for pathway_id, info in pathway_map.items():
        pathway_kos = set(info.get("ko_list", []))
        pathway_name = info.get("name", pathway_id)

        # Map features to KO
        if ko_mapping:
            sig_kos = {ko_map.get(f) for f in sig_set if ko_map.get(f) is not None}
            bg_kos = {ko_map.get(f) for f in bg_set if ko_map.get(f) is not None}
        else:
            sig_kos = sig_set
            bg_kos = bg_set

        overlap = sig_kos & pathway_kos
        bg_overlap = bg_kos & pathway_kos

        count = len(overlap)
        bg_count = len(bg_overlap)

        if bg_count == 0:
            continue

        # Contingency table:
        #           in_pathway  not_in_pathway
        # sig           a            b
        # bg            c            d
        a = count
        c = bg_count - count
        b = n_sig - count
        d = n_bg - n_sig - c

        if a < 0 or b < 0 or c < 0 or d < 0:
            continue

        try:
            _, pvalue = fisher_exact([[a, b], [c, d]], alternative="greater")
        except Exception:
            pvalue = 1.0

        ratio = count / n_sig if n_sig > 0 else 0.0
        bg_ratio = bg_count / n_bg if n_bg > 0 else 0.0

        results.append({
            "pathway_id": pathway_id,
            "pathway_name": pathway_name,
            "count": count,
            "background_count": bg_count,
            "ratio": ratio,
            "pvalue": pvalue,
            "gene_ratio": count / bg_count if bg_count > 0 else 0.0,
            "bg_ratio": bg_ratio,
        })

    if not results:
        return pd.DataFrame()

    df = pd.DataFrame(results)

    # BH-FDR correction
    from app.services.analysis_engine import adjust_pvalues
    df["padj"] = adjust_pvalues(df["pvalue"].values, "fdr_bh")

    df["neg_log10_p"] = -np.log10(df["pvalue"].replace(0, 1e-300))
    df["neg_log10_padj"] = -np.log10(df["padj"].replace(0, 1e-300))

    df = df.sort_values("pvalue")
    return df


# ─────────────────────────────── Plotly Visualizations


def plotly_pathway_bar(enrichment_df: pd.DataFrame, top_n: int = 15) -> dict:
    """Generate horizontal bar plot of top enriched pathways (-log10 p-value).

    Args:
        enrichment_df: Enrichment result DataFrame.
        top_n: Number of top pathways to display.

    Returns:
        Plotly figure JSON dict.
    """
    if enrichment_df.empty:
        return go.Figure().update_layout(title="No enrichment results to display").to_dict()

    df = enrichment_df.head(top_n).sort_values("neg_log10_p", ascending=True)

    colors = ["#d62728" if p < 0.05 else "#1f77b4" for p in df["pvalue"]]

    fig = go.Figure(
        data=[
            go.Bar(
                x=df["neg_log10_p"].values,
                y=df["pathway_name"].values,
                orientation="h",
                marker_color=colors,
                text=[f"p={p:.2e}" for p in df["pvalue"]],
                textposition="outside",
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    "-log10(p): %{x:.2f}<br>"
                    "Count: %{customdata[0]}<br>"
                    "Gene Ratio: %{customdata[1]:.3f}<br>"
                    "<extra></extra>"
                ),
                customdata=np.stack([df["count"].values, df["gene_ratio"].values], axis=-1),
            )
        ]
    )

    fig.update_layout(
        title=f"Top {top_n} Enriched KEGG Pathways",
        xaxis_title="-log10(p-value)",
        yaxis_title="KEGG Pathway",
        template="plotly_white",
        margin=dict(l=250, r=40, t=60, b=40),
        height=max(400, top_n * 30),
    )
    return fig.to_dict()


def plotly_pathway_dot(enrichment_df: pd.DataFrame, top_n: int = 15) -> dict:
    """Generate dot plot of top enriched pathways.

    X-axis = Gene Ratio, Y-axis = Pathway, Size = Count, Color = -log10(p).

    Args:
        enrichment_df: Enrichment result DataFrame.
        top_n: Number of top pathways to display.

    Returns:
        Plotly figure JSON dict.
    """
    if enrichment_df.empty:
        return go.Figure().update_layout(title="No enrichment results to display").to_dict()

    df = enrichment_df.head(top_n).sort_values("neg_log10_p", ascending=True)

    fig = go.Figure(
        data=[
            go.Scatter(
                x=df["gene_ratio"].values,
                y=df["pathway_name"].values,
                mode="markers",
                marker=dict(
                    size=df["count"].values * 4 + 8,
                    color=df["neg_log10_p"].values,
                    colorscale="YlOrRd",
                    colorbar=dict(title="-log10(p)"),
                    showscale=True,
                ),
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    "Gene Ratio: %{x:.3f}<br>"
                    "Count: %{marker.size:.0f}<br>"
                    "-log10(p): %{marker.color:.2f}<br>"
                    "<extra></extra>"
                ),
            )
        ]
    )

    fig.update_layout(
        title=f"Top {top_n} Enriched KEGG Pathways (Dot Plot)",
        xaxis_title="Gene Ratio",
        yaxis_title="KEGG Pathway",
        template="plotly_white",
        margin=dict(l=250, r=100, t=60, b=40),
        height=max(400, top_n * 30),
    )
    return fig.to_dict()


# ─────────────────────────────── Main Runner


#: keys under which the platform's differential modules name a feature in a result row
_ID_KEYS = ("feature", "metabolite", "taxon", "taxon_name", "feature_id", "name", "ko", "gene",
            "species", "genus", "feature_name")


def _row_id(row: Any) -> Optional[str]:
    """The feature id of a differential result row, whatever key it hides under."""
    if isinstance(row, str):
        return row
    if isinstance(row, dict):
        for k in _ID_KEYS:
            if row.get(k) not in (None, ""):
                return str(row[k])
        for v in row.values():
            if isinstance(v, str) and v:
                return v
    return None


def _flagged_rows(rows: Any) -> List[str]:
    """Ids of the rows a differential module flagged significant."""
    out: List[str] = []
    for r in rows or []:
        if isinstance(r, str):
            out.append(r)
            continue
        if not isinstance(r, dict):
            continue
        flag = r.get("significant")
        if flag is None:
            q = r.get("padj", r.get("q_value", r.get("pvalue")))
            flag = isinstance(q, (int, float)) and q < 0.05
        if flag:
            rid = _row_id(r)
            if rid:
                out.append(rid)
    return out


def _significant_list(source: Any) -> List[str]:
    """The foreground set a differential module produced, as plain feature ids.

    The platform's differential modules return it in three shapes: a
    ``significant_features`` list (already filtered), ``comparisons`` per
    group with ``results`` rows carrying a ``significant`` flag, or a flat
    ``results`` list.  All three are read; anything else yields nothing, and
    the caller then refuses rather than inventing a foreground.
    """
    if not isinstance(source, dict):
        return []
    sig = source.get("significant_features")
    if isinstance(sig, list) and sig:
        got = [rid for rid in (_row_id(r) for r in sig) if rid]
        if got:
            return list(dict.fromkeys(got))
    comps = source.get("comparisons")
    if isinstance(comps, dict):
        got: List[str] = []
        for comp in comps.values():
            if isinstance(comp, dict):
                got += _flagged_rows(comp.get("results") if comp.get("results") is not None else comp.get("top_markers"))
        if got:
            return list(dict.fromkeys(got))
    if isinstance(source.get("results"), list):
        return list(dict.fromkeys(_flagged_rows(source["results"])))
    return []


def _demo_ko_assignment(features: List[str], pathway_map: Dict[str, Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """DEMO ONLY: a stable pseudo-random KO per feature (the assignment has no biology in it)."""
    import zlib

    all_kos = sorted({ko for p in pathway_map.values() for ko in p["ko_list"]})
    out: Dict[str, Optional[str]] = {}
    for feat in features:
        h = zlib.crc32(feat.encode("utf-8")) % 100
        out[feat] = all_kos[h % len(all_kos)] if (all_kos and h < 50) else None
    return out


def run_pathway_analysis(
    df: pd.DataFrame,
    diff_result_data: Optional[Dict[str, Any]] = None,
    parameters: Optional[Dict[str, Any]] = None,
    upstream_results: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Over-representation analysis of a KO foreground set against the real KEGG pathway map.

    Args:
        df: Feature table (features x samples); its features are the background.
        diff_result_data: A prior differential result carrying ``significant_features``.
        parameters:
            - pvalue_threshold: significance cutoff (default 0.05)
            - top_n_plot: number of pathways in plots (default 15)
            - significant_features: explicit foreground (list of feature / KO ids)
            - pathway_db: 'KEGG' only ('MetaCyc' is not implemented and is refused)
            - refresh_map: fetch the KO -> pathway map again (default False)
            - demo_mode: use the built-in demo map with a pseudo-random KO
              assignment (default False; the result is then flagged as a demo)
        upstream_results: Completed step results of the same plan (wired by the
            executor); the most recent differential module's significant
            features supply the foreground when nothing else does.

    Raises:
        ValueError: the features are not KOs (a taxon table cannot be mapped to
            pathways), no foreground set is available, or MetaCyc is requested.
        RuntimeError: the KEGG map is needed and cannot be fetched or found in the cache.
    """
    params = parameters or {}
    test_method = params.get("test_method", "hypergeometric")
    pvalue_threshold = params.get("pvalue_threshold", 0.05)
    top_n_plot = params.get("top_n_plot", 15)
    demo_mode = bool(params.get("demo_mode", False))
    if str(params.get("pathway_db", "KEGG")).strip().lower() not in ("kegg", ""):
        raise ValueError(
            f"pathway_db={params.get('pathway_db')!r} is not implemented: only KEGG over-representation "
            "analysis on KO-indexed features is available.")

    background_features = [str(f) for f in df.index]
    if not background_features:
        raise ValueError("the feature table has no features")
    ko_of = {f: is_ko_feature(f) for f in background_features}
    n_ko = sum(1 for k in ko_of.values() if k)

    if demo_mode:
        pathway_map = get_mock_pathway_map()
        ko_mapping = dict(ko_of)
        if n_ko < 0.5 * len(background_features):
            ko_mapping = _demo_ko_assignment(background_features, pathway_map)
        foreground = _significant_list(diff_result_data) or [str(f) for f in params.get("significant_features") or []]
        for res in reversed(upstream_results or []):
            if not foreground:
                foreground = _significant_list(res)
        if not foreground:
            # demo foreground: the features above the median mean abundance
            means = df.apply(pd.to_numeric, errors="coerce").mean(axis=1)
            foreground = [str(f) for f in means.index[means > means.median()]]
        engine = "unvalidated::pathway_kegg_demo"
        provenance = {"engine": engine, "fidelity": "demo", "is_demo": True,
                      "note": "DEMO ONLY: built-in demo pathway map (15 pathways) with a pseudo-random KO "
                              "assignment; these enrichment results have no biological meaning."}
        map_meta: Dict[str, Any] = {"source": "built-in demo map"}
    else:
        if n_ko < max(1, 0.5 * len(background_features)):
            seen = ", ".join(background_features[:5])
            head = [str(f) for f in background_features[:200]]
            if sum(1 for f in head if _PATHWAY_ROW.match(f)) >= 0.5 * len(head):
                raise ValueError(
                    f"pathway_kegg needs a KO-indexed functional table, but this table's rows are pathway ids "
                    f"(MetaCyc), e.g. {seen}: pathway abundance is already the outcome of pathway mapping and "
                    "cannot be mapped to KEGG pathways. For a KEGG enrichment upload a KO gene-families table "
                    "(HUMAnN3: humann_regroup_table -g kology on the genefamilies table) as a functional gene "
                    "table, or pass demo_mode=true for the demo map only.")
            raise ValueError(
                f"pathway_kegg needs a KO-indexed functional table, but only {n_ko} of {len(background_features)} "
                f"features look like KOs (K#####); e.g. {seen}. A taxon abundance table cannot be mapped to KEGG "
                "pathways without functional inference: supply a functional table (for example HUMAnN3 KO gene "
                "families, uploaded as a functional gene table), or pass demo_mode=true for the demo map only.")
        pathway_map = kegg_link_ko_pathway(force_refresh=bool(params.get("refresh_map", False)))
        map_meta = dict(pathway_map.get("_meta", {}))
        pathway_map = {k: v for k, v in pathway_map.items() if k != "_meta"}
        ko_mapping = dict(ko_of)
        foreground = _significant_list(diff_result_data)
        foreground_source = None
        if foreground and isinstance(diff_result_data, dict):
            # say where the foreground came from, not just its argument name
            foreground_source = " ".join(str(x) for x in (
                diff_result_data.get("test_method"),
                f"{diff_result_data.get('group1')} vs {diff_result_data.get('group2')}"
                if diff_result_data.get("group1") and diff_result_data.get("group2") else "",
                f"on '{diff_result_data.get('group_column')}'" if diff_result_data.get("group_column") else "",
            ) if x) or "diff_result_data"
        if not foreground and params.get("significant_features"):
            foreground = [str(f) for f in params["significant_features"]]
            foreground_source = "significant_features parameter"
        if not foreground:
            for res in reversed(upstream_results or []):
                got = _significant_list(res)
                if got:
                    foreground = got
                    foreground_source = f"upstream step {res.get('step_id', '')} ({res.get('test_method', 'differential')})"
                    break
        if not foreground:
            raise ValueError(
                "pathway_kegg has no foreground set: run a differential-abundance step on this KO table first "
                "(for example microbiome_marker or aldex2), or pass significant_features (a list of KO ids; "
                "the KEGG page builds it from the grouping variable you choose).")
        engine = "KEGG REST (rest.kegg.jp link/pathway/ko)"
        provenance = {"engine": engine, "fidelity": "published database", "is_demo": False,
                      "note": "Real KO -> KEGG pathway map; one-sided Fisher exact test per pathway, BH-FDR."}

    # Run enrichment
    if test_method == "hypergeometric":
        enrichment_df = hypergeometric_enrichment(
            significant_features=foreground,
            background_features=background_features,
            pathway_map=pathway_map,
            ko_mapping=ko_mapping,
        )
    else:
        raise ValueError(f"unknown enrichment test {test_method!r}; only 'hypergeometric' is implemented")

    sig_df = enrichment_df[enrichment_df["pvalue"] < pvalue_threshold] if not enrichment_df.empty else pd.DataFrame()

    bar_plot = plotly_pathway_bar(enrichment_df, top_n=top_n_plot)
    dot_plot = plotly_pathway_dot(enrichment_df, top_n=top_n_plot)

    fg_kos = {ko_mapping.get(f) for f in foreground if ko_mapping.get(f)}
    bg_kos = {k for k in ko_of.values() if k}
    in_map = {ko for p in pathway_map.values() for ko in p["ko_list"]}
    report_text = [
        (f"DEMO: {provenance['note']}" if demo_mode else
         f"KEGG pathway over-representation analysis on {len(bg_kos)} measured KOs "
         f"({len(bg_kos & in_map)} annotated in the pathway map); foreground: {len(fg_kos)} KOs"
         + (f" from {foreground_source}." if not demo_mode else ".")),
        f"{len(enrichment_df)} pathways tested, {len(sig_df)} with p < {pvalue_threshold}. "
        "Over-representation treats KOs as exchangeable (no abundance-weighting) and is sensitive to the "
        "background definition; with few foreground KOs it has little power.",
    ]
    if map_meta.get("stale_cache"):
        report_text.append(f"KEGG was unreachable; the pathway map is a disk cache fetched at {time.ctime(float(map_meta.get('fetched_at', 0)))}.")

    result: Dict[str, Any] = {
        "test_method": test_method,
        "method": "pathway_kegg",
        "module": "pathway_kegg",
        "engine": engine,
        "provenance": provenance,
        "is_demo": bool(demo_mode),
        "pathway_map": map_meta,
        "pvalue_threshold": pvalue_threshold,
        "n_significant_features": len(foreground),
        "n_background_features": len(background_features),
        "n_ko_features": len(bg_kos),
        "foreground_source": (None if demo_mode else foreground_source),
        "n_pathways_tested": len(pathway_map),
        "n_pathways_significant": len(sig_df),
        "enrichment_results": enrichment_df.to_dict(orient="records") if not enrichment_df.empty else [],
        "significant_pathways": sig_df.to_dict(orient="records") if not sig_df.empty else [],
        "significant_features": [
            {"pathway": r.get("pathway_name"), "pathway_id": r.get("pathway_id"), "count": r.get("count"),
             "gene_ratio": r.get("gene_ratio"), "pvalue": r.get("pvalue"), "padj": r.get("padj")}
            for r in sig_df.head(10).to_dict(orient="records")] if not sig_df.empty else [],
        "n_samples": int(df.shape[1]),
        "report_text": report_text,
        # the historical shape keeps both figures under plot_data; ``plots`` is
        # what the agent report generator embeds
        "plots": {"bar_plot": bar_plot, "dot_plot": dot_plot},
        "plot_data": {
            "bar_plot": bar_plot,
            "dot_plot": dot_plot,
        },
    }

    return result
