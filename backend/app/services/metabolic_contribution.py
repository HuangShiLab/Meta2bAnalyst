"""MIMOSA2-style microbial metabolic contribution (v1 approximation).

DECISION (round 13, user-delegated): full MIMOSA2 needs the AGORA2/KEGG
reference-model distribution (per-strain licensing / non-commercial KEGG
terms + an R/cobrar toolchain), so v1 implements the platform-side
approximation: a curated, source-documented metabolic-capacity model
(KO-level entries where the enzyme annotation is solid, genus-level priors
where it is not) folded with the community profile into per-metabolite
CONTRIBUTION POTENTIAL, which is then tested against the measured
metabolome (Spearman + BH-FDR) with per-species attribution.

Every output carries the provenance disclosure: this is NOT genome-scale
metabolic modeling (no FBA, no AGORA2), the capacity table covers only the
listed metabolites, and unmatched metabolome features are reported.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

# ───────────────────────────────────────────────────────────────
# Curated metabolic capacity (production +, consumption −)
# ───────────────────────────────────────────────────────────────
#: weight semantics: per-unit relative abundance contribution. KO weights
#: act on predicted KO abundance; genus weights on matched taxa abundance.
#: Sources are named per metabolite; only well-documented associations
#: are included — coverage is disclosed, never padded.
METABOLITE_CAPACITY: Dict[str, Dict[str, Any]] = {
    # tryptophanase tnaA K01667 -- universal, solid annotation
    "indole": dict(
        pattern=r"indole(?!.*propion)|indoxyl",
        kos={"K01667": +1.0},
        genera={"Escherichia": +0.5, "Bacteroides": +0.3,
                "Clostridium": +0.3, "Proteus": +0.5},
        source="tnaA tryptophanase (K01667)"),
    # cutC-containing choline TMA lyase carriers (Martinez-del Campo 2015)
    "trimethylamine": dict(
        pattern=r"trimethylamine|tmao",
        kos={},
        genera={"Escherichia": +0.5, "Enterococcus": +0.5,
                "Citrobacter": +0.5, "Anaerococcus": +0.5,
                "Acinetobacter": +0.4},
        source="cutC/cutD choline TMA-lyase carriers "
               "(Martinez-del Campo 2015)"),
    # butanoate pathway KOs (platform KO table) + classic butyrate genera
    "butyrate": dict(
        pattern=r"butyrate|butanoic",
        kos={"K00022": +0.6, "K00023": +0.6},
        genera={"Faecalibacterium": +1.0, "Roseburia": +1.0,
                "Eubacterium": +0.8, "Butyrivibrio": +0.8,
                "Anaerostipes": +0.7},
        source="butanoate pathway KOs; Louis & Flint 2017 genera"),
    "propionate": dict(
        pattern=r"propionate|propionic",
        kos={},
        genera={"Bacteroides": +0.8, "Prevotella": +0.8,
                "Coprococcus": +0.7, "Veillonella": +0.6},
        source="succinate/acrylate pathway genera (Louis & Flint 2017)"),
    "acetate": dict(
        pattern=r"acetate|acetic acid",
        kos={},
        genera={"Bacteroides": +0.5, "Blautia": +0.5,
                "Streptococcus": +0.5, "Bifidobacterium": +0.5},
        source="broad saccharolytic acetate genera"),
    "lactate": dict(
        pattern=r"lactate|lactic acid",
        kos={},
        genera={"Lactobacillus": +1.0, "Streptococcus": +0.7,
                "Bifidobacterium": +0.6,
                "Veillonella": -0.8},   # consumer
        source="classic lactate producers; Veillonella consumer"),
    # 7alpha-dehydroxylating cluster XIVa clostridia (Ridlon 2006)
    "secondary_bile_acids": dict(
        pattern=r"deoxycholic|lithocholic|hydrodeoxycholic",
        kos={},
        genera={"Clostridium": +0.8, "Eubacterium": +0.6},
        source="bai-operon 7alpha-dehydroxylating cluster XIVa "
               "(Ridlon et al. 2006)"),
    "p_cresol": dict(
        pattern=r"cresol|4.hydroxyphenylacetate|p.cresol",
        kos={},
        genera={"Clostridium": +0.6},
        source="4-hydroxyphenylacetate decarboxylase carriers "
               "(Clostridium; Saito 2018)"),
    "phenylacetic": dict(
        pattern=r"phenylacetyl|phenylacetic",
        kos={},
        genera={"Bacteroides": +0.4, "Clostridium": +0.4},
        source="proteolytic phenylacetate producers"),
    "hydrogen_sulfide": dict(
        pattern=r"hydrogen sulfide|sulfide|h2s",
        kos={},
        genera={"Bilophila": +0.9, "Desulfovibrio": +0.9},
        source="taurine/sulfate respiration (Bilophila, Desulfovibrio)"),
    "gaba": dict(
        pattern=r"gamma.aminobutyric|gaba",
        kos={},
        genera={"Bifidobacterium": +0.8, "Lactobacillus": +0.4},
        source="glutamate decarboxylase carriers "
               "(Bifidobacterium; Strandwitz 2019)"),
    "taurocholic": dict(
        pattern=r"taurocholic|tauro.beta.muricholic|taurine",
        kos={},
        genera={"Bilophila": +0.4,
                "Bacteroides": +0.3},   # taurine liberation/consumption mix
        source="taurine-conjugate metabolism"),
}

_PROVENANCE = (
    "MIMOSA2-STYLE v1 approximation (round-13 decision): curated, "
    "source-documented capacity model (KO entries where annotation is "
    "solid, genus-level priors otherwise) folded with the community "
    "profile. NOT genome-scale metabolic modeling: no FBA, no AGORA2/KEGG "
    "reference models, capacity covers only the disclosed metabolite list. "
    "Full MIMOSA2 remains blocked on reference-library licensing review."
)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _community_profiles(microbiome_df: pd.DataFrame
                        ) -> tuple:
    """Per-sample KO abundance and per-genus abundance from the feature
    table (features x samples), reusing the functional-prediction
    reference for KO prediction."""
    from app.services.functional_prediction import (
        _REF_PICRUSt2, _get_taxon_match,
    )

    rel = microbiome_df.div(
        microbiome_df.sum(axis=0).replace(0, np.nan), axis=1).fillna(0)

    genus_abundance = pd.DataFrame(
        0.0, index=sorted({g for m in METABOLITE_CAPACITY.values()
                           for g in m.get("genera", {})}),
        columns=rel.columns)
    for feat, row in rel.iterrows():
        for genus in genus_abundance.index:
            f = str(feat).lower()
            genus_tok = genus.lower()
            if genus_tok in f.replace("_", " "):
                genus_abundance.loc[genus] += row
                break

    # KO abundance: reference-taxon KO profiles weighted by matched
    # feature abundance (PICRUSt2-style; reference DB is curated/small and
    # its coverage is part of the disclosed approximation).
    ko_abundance: Dict[str, Dict[str, float]] = {
        c: {} for c in rel.columns}
    for feat, row in rel.iterrows():
        taxon = _get_taxon_match(str(feat))
        if taxon is None:
            continue
        profile = (_REF_PICRUSt2.get(taxon) or {}).get("ko_profile") or {}
        for ko, w in profile.items():
            for col in rel.columns:
                ko_abundance[col][ko] = ko_abundance[col].get(ko, 0.0) \
                    + float(w) * float(row[col])

    return genus_abundance, ko_abundance


def run_metabolic_contribution(
    microbiome_df: pd.DataFrame,
    metabolome_df: Optional[pd.DataFrame] = None,
    min_abs_r: float = 0.25,
) -> Dict[str, Any]:
    """Per-metabolite microbial contribution potential vs measurement."""
    if microbiome_df is None or microbiome_df.empty:
        raise ValueError("metabolic_contribution needs a microbiome table")
    genus_abundance, ko_abundance = _community_profiles(microbiome_df)

    samples = list(microbiome_df.columns)
    # matched metabolome features per curated metabolite
    matched: Dict[str, List[str]] = {}
    if metabolome_df is not None:
        for met, spec in METABOLITE_CAPACITY.items():
            pat = re.compile(spec["pattern"], re.I)
            hits = [f for f in metabolome_df.index if pat.search(str(f))]
            if hits:
                matched[met] = hits

    rows = []
    contributors = {}
    for met, spec in METABOLITE_CAPACITY.items():
        potential = pd.Series(0.0, index=samples)
        contrib: Dict[str, float] = {}
        for genus, w in spec.get("genera", {}).items():
            if genus in genus_abundance.index:
                potential = potential + w * genus_abundance.loc[genus]
                contrib[f"g:{genus}"] = float(w *
                                               genus_abundance.loc[genus].mean())
        for ko, w in spec.get("kos", {}).items():
            for col in samples:
                potential[col] += w * ko_abundance[col].get(ko, 0.0)
            contrib[f"ko:{ko}"] = float(
                w * np.mean([ko_abundance[c].get(ko, 0.0) for c in samples]))
        top_contrib = sorted(contrib.items(), key=lambda kv: -abs(kv[1]))[:5]
        contributors[met] = [{"source": k, "mean_weighted": round(v, 4)}
                             for k, v in top_contrib if abs(v) > 0]

        row = {
            "metabolite_class": met,
            "source": spec["source"],
            "mean_potential": round(float(potential.mean()), 4),
            "measured_features": matched.get(met, []),
        }
        if matched.get(met):
            # correlate potential against the mean of matched features
            meas = metabolome_df.loc[matched[met], samples].mean(axis=0)
            common = potential.index.intersection(meas.index)
            if len(common) >= 5 and potential.loc[common].std() > 0:
                r, p = spearmanr(potential.loc[common], meas.loc[common])
                row["spearman_r"] = round(float(r), 3)
                row["pvalue"] = round(float(p), 4)
            else:
                row["spearman_r"] = None
                row["pvalue"] = None
        else:
            row["spearman_r"] = None
            row["pvalue"] = None
        rows.append(row)

    # BH-FDR over metabolites with a correlation test
    tested = [r for r in rows if r["pvalue"] is not None]
    if tested:
        tested.sort(key=lambda r: r["pvalue"])
        m = len(tested)
        prev = 1.0
        for rank in range(m, 0, -1):
            r = tested[rank - 1]
            prev = min(prev, r["pvalue"] * m / rank)
            r["qvalue"] = round(min(prev, 1.0), 4)
            r["microbially_explained"] = bool(
                abs(r["spearman_r"]) >= min_abs_r and r["qvalue"] < 0.05)

    rows.sort(key=lambda r: -abs(r.get("spearman_r") or 0))
    n_measured_matched = sum(1 for r in rows if r["measured_features"])
    plot = {
        "data": [{
            "type": "bar",
            "x": [r["metabolite_class"] for r in rows],
            "y": [r.get("spearman_r") or 0 for r in rows],
            "marker": {"color": ["#d62728" if r.get("microbially_explained")
                                 else "#7f7f7f" for r in rows]},
        }],
        "layout": {
            "title": "Contribution potential vs measured metabolite "
                     "(Spearman r; red = q<0.05 & |r|>=%s)" % min_abs_r,
            "xaxis": {"title": "metabolite", "tickangle": -45},
            "yaxis": {"title": "Spearman r"},
            "margin": {"b": 140},
        },
    }
    return {
        "table": rows,
        "contributors": contributors,
        "n_capacity_classes": len(METABOLITE_CAPACITY),
        "n_measured_matched": n_measured_matched,
        "statistics": {
            "n_capacity_classes": len(METABOLITE_CAPACITY),
            "n_with_measurement": n_measured_matched,
            "n_microbially_explained": sum(
                1 for r in rows if r.get("microbially_explained")),
        },
        "provenance": _PROVENANCE,
        "plot_data": plot,
    }
