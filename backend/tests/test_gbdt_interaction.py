"""Cross-layer interaction GBDT service tests (Zhang 2026 section:
"GBDT with interaction factors")."""
import numpy as np
import pandas as pd
import pytest

from app.services.cross_site_omics import gbdt_interaction_analysis

# Shared fast settings: enough repeats for a stable group decomposition
# without the paper-scale cost.
KW = dict(
    cv_folds=3, n_repeats=3, n_permutations=2,
    top_features_per_site=3, max_interactions=20,
    n_estimators=300, learning_rate=0.05,
)


def _layers(n=60, seed=7, correlated=True):
    """Two samples-x-features layers plus three targets.

    A2 and B2 are strongly Spearman-correlated (so the in-fold pair filter
    keeps them) while carrying NO main effect on y_int -- y_int depends on
    their product only, the pure-interaction ground truth.
    """
    rng = np.random.default_rng(seed)
    a2 = rng.normal(0, 3, n)                      # high-variance layer-A feature
    if correlated:
        b2 = 0.8 * a2 + rng.normal(0, 1, n)       # correlated layer-B partner
    else:
        b2 = rng.normal(0, 2.7, n)                # independent partner
    prod = a2 * b2
    prod_z = (prod - prod.mean()) / prod.std()

    samples = [f"S{i}" for i in range(n)]
    noise_a = [rng.normal(0, 1, n) for _ in range(4)]
    noise_b = [rng.normal(0, 1, n) for _ in range(4)]
    # Null target resampled until clean of any incidental correlation with
    # the planted pair -- with n=60 a random draw can carry |r| ~ 0.15 which
    # a 300-tree GBDT happily turns into a "significant" held-out R2.
    y_null = rng.normal(0, 1, n)
    for _ in range(500):
        cand = rng.normal(0, 1, n)
        worst = max(abs(np.corrcoef(cand, v)[0, 1])
                    for v in [a2, b2, *noise_a, *noise_b])
        if worst < 0.08:
            y_null = cand
            break

    layer_a = pd.DataFrame(
        {**{f"a_noise_{k}": v for k, v in enumerate(noise_a)}, "A2": a2},
        index=samples)
    layer_b = pd.DataFrame(
        {**{f"b_noise_{k}": v for k, v in enumerate(noise_b)}, "B2": b2},
        index=samples)
    targets = pd.DataFrame(
        {
            # pure interaction target (no A2 / B2 main effect)
            "y_int": 5.0 * prod_z + rng.normal(0, 1, n),
            # pure layer-A main-effect target
            "y_main": 3.0 * (a2 - a2.mean()) / a2.std() + rng.normal(0, 0.5, n),
            # pure noise target
            "y_null": y_null,
        },
        index=samples,
    )
    return layer_a, layer_b, targets


class TestGbdtInteraction:

    def test_planted_interaction_dominates(self):
        a, b, t = _layers()
        out = gbdt_interaction_analysis(a, b, t, **KW)
        by = {r["target"]: r for r in out["results"]}
        r = by["y_int"]
        # held-out prediction must actually work on the interaction signal
        assert r["mean_r2"] > 0.3
        assert (r["t_pvalue"] or 1.0) < 0.05
        # and the decomposition must attribute it to the interaction group
        share = r["group_share"]
        assert share["interaction"] > 0.5, share
        assert share["interaction"] > share["a_only"]
        assert share["interaction"] > share["b_only"]
        # the planted pair should surface among the top interactions
        pairs = " | ".join(p["pair"] for p in r["top_interactions"])
        assert "A2 x B2" in pairs

    def test_planted_main_effect_attributed_to_layer_a(self):
        a, b, t = _layers()
        out = gbdt_interaction_analysis(a, b, t, **KW)
        by = {r["target"]: r for r in out["results"]}
        share = by["y_main"]["group_share"]
        assert share["a_only"] > share["b_only"], share
        assert share["a_only"] > share["interaction"], share

    def test_no_signal_target_not_significant(self):
        a, b, t = _layers()
        out = gbdt_interaction_analysis(a, b, t, **KW)
        by = {r["target"]: r for r in out["results"]}
        r = by["y_null"]
        assert r["mean_r2"] < 0.15
        assert (r["t_pvalue"] or 0.0) > 0.05

    def test_uncorrelated_pairs_build_no_interactions(self):
        a, b, t = _layers(correlated=False)
        # y_int now depends on the product of two UNCORRELATED features --
        # the paper's pair filter must refuse to build that interaction.
        # (Noise pairs can still slip through fold-wise with |r|>0.3 by
        # chance; the paper relies on permutation importance giving them
        # ~zero contribution, so we assert no SUBSTANTIAL interaction.)
        out = gbdt_interaction_analysis(a, b, t, **KW)
        by = {r["target"]: r for r in out["results"]}
        r = by["y_int"]
        pairs = " | ".join(p["pair"] for p in r["top_interactions"])
        assert "A2 x B2" not in pairs
        # with nothing learnable all group importances hover near zero, so
        # the SHARE denominator degenerates -- only bound it loosely
        assert r["group_share"]["interaction"] < 0.4
        assert r["mean_r2"] < 0.2  # without the pair, nothing predicts y_int

    def test_return_contract(self):
        a, b, t = _layers()
        out = gbdt_interaction_analysis(a, b, t, layer_a_name="gut",
                                        layer_b_name="oral", **KW)
        assert {"method", "reference", "params", "results", "plot_data",
                "layer_a_name", "layer_b_name", "n_samples",
                "n_targets_modelled"} <= set(out)
        assert out["layer_a_name"] == "gut"
        assert out["n_samples"] == 60
        assert out["n_targets_modelled"] == 3
        r = out["results"][0]
        for key in ("target", "mean_r2", "ci95", "t_pvalue", "group_importance",
                    "group_importance_ci95", "group_share", "top_interactions"):
            assert key in r
        for g in ("a_only", "b_only", "interaction"):
            assert g in r["group_importance"]
            assert g in r["group_share"]
        # permutation-importance groups must sum consistently with the share
        assert abs(sum(r["group_share"].values()) - 1.0) < 1e-6
        assert out["plot_data"] is not None

    def test_variance_preselection_keeps_top_features(self):
        # top_features_per_site=1 keeps only the highest-variance column of
        # each layer, which is the planted pair -> interaction still found.
        a, b, t = _layers()
        out = gbdt_interaction_analysis(a, b, t, **{
            **KW, "top_features_per_site": 1})
        by = {r["target"]: r for r in out["results"]}
        assert by["y_int"]["group_share"]["interaction"] > 0.5

    def test_too_few_samples_raises(self):
        a, b, t = _layers(n=8)
        with pytest.raises(ValueError, match="shared samples"):
            gbdt_interaction_analysis(a, b, t, **KW)
