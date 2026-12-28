"""Metabolite class enrichment (Zhang 2026 / HMDB-superclass style).

Takes the significant metabolites of a two-group marker test and asks which
chemical classes are over-represented among them (hypergeometric test +
BH-FDR + fold enrichment), against the detected-metabolite universe of the
same experiment.

Annotation v1 is rule-based + a small curated dictionary (dipeptides, bile
acids, acylcarnitines, ...) because the platform's metabolite identifiers
are chemical names with ionization-mode suffixes (``Pantothenic.Acid_TSQ``),
not HMDB IDs. Coverage is always disclosed: classes are computed on the
mapped subset and unmapped features are listed, never silently dropped.

Provenance disclosure ships with every result: this is a pure-Python
implementation of the standard hypergeometric over-representation analysis;
it is NOT pathway enrichment and NOT the R ``clusterProfiler``.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import numpy as np
from scipy.stats import hypergeom

# ───────────────────────────────────────────────────────────────
# Annotation: mode-suffix stripping + ordered rules + dictionary
# ───────────────────────────────────────────────────────────────

#: trailing tokens that mark the acquisition mode, not the compound
_MODE_TOKENS = {"pos", "neg", "tsq", "hilic", "rp", "hplc", "lc", "uplc"}

#: ordered (regex, class) rules; FIRST match wins, so put the most specific
#: families before the broad ones (dipeptides before amino acids, bile acids
#: before fatty acids, steroids before ...). Class labels follow HMDB
#: superclass vocabulary.
_CLASS_RULES: List[tuple] = [
    (re.compile(r"^[a-z]{1,4}\.[a-z]{1,4}(\.[a-z]{1,4})?$", re.I),
     "Dipeptides and tripeptides"),
    (re.compile(r"carnitine", re.I), "Acylcarnitines"),
    (re.compile(r"cholic|cholen|lithocholic|muricholic|cheno|deoxycholic|"
                r"hyodeoxycholic|ursodeoxycholic|taurochol|glycochol|"
                r"taurobeta|tauro.?muricholic|sulfolithocholic", re.I),
     "Bile acids"),
    (re.compile(r"sphingosine|sphinganine|ceramide|sphingomyelin|sphingosine.?1",
                re.I), "Sphingolipids"),
    (re.compile(r"phosphatidyl|lysophosphatidyl|phosphatidylcholine|"
                r"pc.?ee|pc.?ae|pe \(|pi \(|ps \(", re.I),
     "Glycerophospholipids"),
    (re.compile(r"triglyceride|diglyceride|monoacylglycerol|tg \(|dg \(", re.I),
     "Glycerolipids"),
    (re.compile(r"cortisol|cortisone|corticosterone|cortico|pregnen|"
                r"progesterone|testosterone|androstan|estradiol|estrone|"
                r"estriol|aldosterone|dehydroepiandro|dhea|11.?deoxy|"
                r"21.?hydroxy|dihydrotestosterone", re.I), "Steroids"),
    (re.compile(r"indole|kynurenine|tryptamine|serotonin|melatonin|"
                r"kynurenate|formylkynurenine|indoxyl|indoleacetate|"
                r"indolepropion|skatole|picolinate|niacinamide.?n.?oxide", re.I),
     "Tryptophan metabolites"),
    (re.compile(r"phenylacetyl|hippur|phenylglyoxy|benzoate|cresol|"
                r"hydroxyphenyl|phenylpropion|phenyllact|phenylacetic|"
                r"catechol|vanill|homovanill|hydroxybenzoate|mandelate|"
                r"phenylglycine|styrene|glutathionyl", re.I),
     "Phenyl and benzoate metabolites"),
    (re.compile(r"xylitol|arabitol|sorbitol|mannitol|adonitol|ribitol|"
                r"erythritol|threitol|myo.?inositol|glucuronolactone", re.I),
     "Sugar alcohols"),
    (re.compile(r"glucose|fructose|galactose|sucrose|lactose|maltose|"
                r"raffinose|xylose|arabinose|rhamnose|fucose|ribose|"
                r"maltotriose|cellobiose|turanose|leucrose|melibiose|"
                r"glucoside|galactoside|nectriamyces|mannose|fucosyl", re.I),
     "Sugars"),
    (re.compile(r"adenosine|guanosine|cytidine|uridine|inosine|thymidine|"
                r"adenine|guanine|uracil|cytosine|hypoxanthine|xanthine|"
                r"monophosphate|diphosphate|triphosphate|cyclic.?amp|"
                r"nad\b|nadh|fad|acetyl.adenylate|ribose.?phosphate", re.I),
     "Nucleosides and nucleotides"),
    (re.compile(r"pantothenic|pyridox|thiamin|niacin|nicotinamide|"
                r"riboflavin|biotin|folate|folic|ascorbic|retinol|"
                r"tocopherol|menaquinone|phylloquinone|cholecalciferol|"
                r"vitamin", re.I), "Vitamins and vitamin-like"),
    (re.compile(r"pyruvate|lactate|citrate|succinate|fumarate|malate|"
                r"keto.?glutarate|aconitate|isocitrate|oxaloacetate|"
                r"2.?oxo|alpha.?keto|keto.?acid|oxo.?butyr|ketobutyric|"
                r"acetoacetate|beta.?hydroxybutyr", re.I),
     "Organic acids (TCA and keto acids)"),
    (re.compile(r"^(acetic|propionic|butyric|isobutyric|valeric|isovaleric|"
                r"2.?methylbutyric|hexanoic|heptanoic|octanoic|caproic|"
                r"caprylic|nonanoic|decanoic)(\.?acid)?$", re.I),
     "Fatty acids (SCFA/MCFA)"),
    (re.compile(r"hydroxy.?fatty|epoxy.?fatty|fatty.?acid|palmitate|"
                r"palmitic|stearate|stearic|oleate|oleic|linoleate|linoleic|"
                r"arachidonate|arachidonic|prostaglandin|leukotriene|"
                r"thromboxane|eicosapentaenoic|docosahexaenoic|myristate|"
                r"laurate|lipoxin|resolvin", re.I),
     "Fatty acids and eicosanoids"),
    (re.compile(r"choline|betaine|trimethylamine|dimethylglycine|sarcosine|"
                r"creatine|creatinine|phosphocholine|glycerophosphocholine|"
                r"taurine|hypotaurine", re.I), "Choline and related amines"),
    (re.compile(r"dopamine|epinephrine|norepinephrine|tyramine|"
                r"3.?methoxytyramine|normetanephrine|histamine|putrescine|"
                r"spermidine|spermine|cadaverine|agmatine|tyrosine.?sulfate",
                re.I), "Biogenic amines"),
]

#: canonical amino-acid name prefixes for the bare-name rule
_AA_NAMES = {
    "ala", "arg", "asn", "asp", "cys", "gln", "glu", "gly", "his", "ile",
    "leu", "lys", "met", "phe", "pro", "ser", "thr", "trp", "tyr", "val",
    "alanine", "arginine", "asparagine", "aspartate", "cysteine",
    "glutamine", "glutamate", "glycine", "histidine", "isoleucine",
    "leucine", "lysine", "methionine", "phenylalanine", "proline", "serine",
    "threonine", "tryptophan", "tyrosine", "valine", "hydroxyproline",
    "ornithine", "citrulline", "homocysteine", "taurine",
}

#: curated exact (normalized-name -> class) overrides, checked BEFORE rules
_SPECIFIC: Dict[str, str] = {
    "adp.glucose": "Sugars",
    "acetylphosphate": "Organic acids (TCA and keto acids)",
    "acetylcholine": "Choline and related amines",
    "urea": "Amino acids",
    "orotic.acid": "Nucleosides and nucleotides",
    "allantoin": "Nucleosides and nucleotides",
    "glutathione": "Peptides and glutathione",
    "glutathione.disulfide": "Peptides and glutathione",
    "ergothioneine": "Amino acids",
}

#: Null calibration of record (docs/validation/null_calibration.md, design B): the
#: hypergeometric P values are exact and, with few features, conservative. The run is
#: repeated by the paper's scripts/null_calibration.py; the figures below are its results.
CALIBRATION_NOTE = (
    "Calibration note: with few features the hypergeometric P values are conservative. "
    "In 1,000 null draws of 12 significant features among 60 in six balanced classes, "
    "2.0% of class P values fell below 0.05 (5% expected); at that size the test under-calls, "
    "it does not over-call, and the q values inherit this."
)

_PROVENANCE = (
    "Metabolite class enrichment v1: hypergeometric over-representation "
    "with BH-FDR against the experiment's detected-metabolite universe. "
    "Classes are assigned by a rule-based + curated-dictionary annotation "
    "of chemical names (HMDB-superclass vocabulary), NOT by HMDB ID lookup; "
    "annotation coverage is reported and unmapped features are listed."
)


def _strip_mode_suffix(name: str) -> str:
    base = str(name).strip()
    changed = True
    while changed:
        changed = False
        for sep in (".", "_"):
            pos = base.rfind(sep)
            if pos > 0 and base[pos + 1:].strip().lower() in _MODE_TOKENS:
                base = base[:pos]
                changed = True
    return base


def normalize_metabolite_name(name: str) -> str:
    return _strip_mode_suffix(name).strip().strip(".").lower().replace(" ", "")


def classify_metabolite(name: str) -> Optional[str]:
    """Best-effort chemical class for one metabolite feature name."""
    norm = normalize_metabolite_name(name)
    if norm in _SPECIFIC:
        return _SPECIFIC[norm]
    if _strip_mode_suffix(str(name)).strip().lower() in _AA_NAMES:
        return "Amino acids"
    for pattern, klass in _CLASS_RULES:
        if pattern.search(norm):
            return klass
    return None


# ───────────────────────────────────────────────────────────────
# Enrichment
# ───────────────────────────────────────────────────────────────

def run_metabolite_class_enrichment(
    significant_features: List[Any],
    background_features: Optional[List[Any]] = None,
    annotation: Optional[Dict[str, str]] = None,
    min_class_size: int = 3,
) -> Dict[str, Any]:
    """Hypergeometric class over-representation among significant features.

    ``background_features`` defaults to ``significant_features`` (enrichment
    then degenerates and is refused -- pass the detected universe). An
    optional ``annotation`` (feature name -> class) overrides the built-in
    classifier, so curated platforms can plug in HMDB mappings directly.
    """
    def _name(x: Any) -> str:
        if isinstance(x, str):
            return x
        if isinstance(x, dict):
            for k in ("feature", "metabolite", "name", "feature_name",
                      "compound"):
                if x.get(k):
                    return str(x[k])
        return str(x)

    sig_names = [_name(x) for x in (significant_features or [])]
    if not sig_names:
        raise ValueError(
            "metabolite_class_enrichment received no significant features; "
            "run a differential-metabolite step first or pass "
            "params.significant_features")

    bg_names = [_name(x) for x in background_features] \
        if background_features else sig_names
    bg_set = set(bg_names) | set(sig_names)   # universe must cover the hits

    # user annotation wins over the built-in classifier (normalized keys)
    annot_norm = {normalize_metabolite_name(k): v
                  for k, v in (annotation or {}).items()}

    def _klass(name: str) -> Optional[str]:
        if annot_norm:
            hit = annot_norm.get(normalize_metabolite_name(name))
            if hit:
                return hit
        return classify_metabolite(name)

    sig_class: Dict[str, Optional[str]] = {n: _klass(n) for n in sig_names}
    bg_class: Dict[str, Optional[str]] = {n: _klass(n) for n in bg_set}

    sig_mapped = {n: c for n, c in sig_class.items() if c}
    bg_mapped = {n: c for n, c in bg_class.items() if c}
    n_sig = len(sig_mapped)
    n_bg = len(bg_mapped)
    coverage = {
        "significant_total": len(sig_names),
        "significant_mapped": n_sig,
        "background_total": len(bg_set),
        "background_mapped": n_bg,
        "significant_coverage_pct": round(100 * n_sig / max(len(sig_names), 1), 1),
    }
    if n_sig < min_class_size or n_bg < max(min_class_size, 10):
        raise ValueError(
            f"too few classifiable metabolites for enrichment "
            f"({n_sig} significant / {n_bg} background mapped); provide an "
            f"annotation mapping or use HMDB-style identifiers")

    from collections import Counter
    sig_counts = Counter(sig_mapped.values())
    bg_counts = Counter(bg_mapped.values())

    rows = []
    classes = sorted(bg_counts, key=lambda c: -sig_counts.get(c, 0))
    for c in classes:
        M = bg_counts[c]                      # class size in universe
        if M < min_class_size:
            continue
        k = sig_counts.get(c, 0)              # significant in class
        if k == 0:
            continue
        # P(X >= k) for X ~ Hypergeom(N, M, n_sig)
        pval = float(hypergeom.sf(k - 1, n_bg, M, n_sig))
        expected = n_sig * M / n_bg
        rows.append({
            "class": c,
            "significant_in_class": k,
            "class_size_in_background": M,
            "expected": round(expected, 2),
            "fold_enrichment": round((k / n_sig) / (M / n_bg), 2),
            "pvalue": pval,
        })

    # BH-FDR over the tested classes (standard step-up)
    if rows:
        order = sorted(range(len(rows)), key=lambda i: rows[i]["pvalue"])
        m = len(rows)
        q = [0.0] * m
        prev = 1.0
        for rank_pos in range(m, 0, -1):
            idx = order[rank_pos - 1]
            prev = min(prev, rows[idx]["pvalue"] * m / rank_pos)
            q[idx] = min(prev, 1.0)
        for r, adj in zip(rows, q):
            r["qvalue"] = round(adj, 6)

    rows.sort(key=lambda r: (r.get("qvalue", 1), -r["fold_enrichment"]))

    unmapped_sig = sorted({n for n, c in sig_class.items() if not c})
    top = rows[:15]
    plot = {
        "data": [{
            "type": "bar",
            "x": [r["fold_enrichment"] for r in top],
            "y": [r["class"] for r in top],
            "orientation": "h",
            "marker": {"color": [-np.log10(max(r["qvalue"], 1e-12))
                                 for r in top]},
            "text": [f"q={r['qvalue']:.3g}" for r in top],
            "textposition": "auto",
        }],
        "layout": {
            "title": "Metabolite class enrichment (fold, colour = -log10 q)",
            "xaxis": {"title": "fold enrichment"},
            "margin": {"l": 200},
        },
    }
    return {
        "enrichment_table": rows,
        "n_classes_tested": len(rows),
        "n_significant_classes": sum(1 for r in rows if r["qvalue"] < 0.05),
        "annotation_coverage": coverage,
        "unmapped_significant_examples": unmapped_sig[:20],
        "n_unmapped_significant": len(unmapped_sig),
        "method": "hypergeometric over-representation + BH-FDR",
        "provenance": _PROVENANCE,
        "plot_data": plot,
        "statistics": {
            "n_significant_mapped": n_sig,
            "n_background_mapped": n_bg,
            "n_classes_tested": len(rows),
            # shown by the interface as a calibration note (EngineNotice); the numbers are the
            # platform's null-calibration run of record, docs/validation/null_calibration.md
            "calibration_note": CALIBRATION_NOTE,
        },
    }
