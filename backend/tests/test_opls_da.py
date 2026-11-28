"""OPLS-DA service tests."""
import numpy as np
import pandas as pd
import pytest

from app.services.opls_da import run_opls_da

RNG = np.random.default_rng(31)
N_PER_GROUP = 25


def _synthetic(n_per_group: int = N_PER_GROUP, n_discriminative: int = 8,
               n_noise: int = 40, separation: float = 2.0):
    """Two groups with planted discriminative features (samples x features)."""
    n = 2 * n_per_group
    samples = [f"S{i}" for i in range(n)]
    status = ["case"] * n_per_group + ["control"] * n_per_group

    data = {}
    for k in range(n_discriminative):
        direction = 1.0 if k % 2 == 0 else -1.0
        data[f"disc_{k}"] = np.concatenate([
            RNG.normal(direction * separation, 1.0, n_per_group),
            RNG.normal(0.0, 1.0, n_per_group)])
    for k in range(n_noise):
        data[f"noise_{k}"] = RNG.normal(0, 1, n)
    df = pd.DataFrame(data, index=samples)
    # metabolomics-like positive intensities not required; service scales
    meta = pd.DataFrame({"phenotype": status}, index=samples)
    return df, meta


class TestOplsDa:
    def test_separation_detected(self):
        df, meta = _synthetic()
        out = run_opls_da(df, meta, group_column="phenotype",
                          n_permutations=50, random_state=3)
        stats = out["statistics"]
        assert stats["r2y"] > 0.7
        assert stats["q2y"] > 0.5
        assert stats["permutation_p_q2y"] < 0.1

    def test_discriminative_features_top_vip(self):
        df, meta = _synthetic()
        out = run_opls_da(df, meta, group_column="phenotype",
                          n_permutations=50, random_state=3)
        top_features = set(out["vip_table"].head(8)["feature"])
        planted = {f"disc_{k}" for k in range(8)}
        assert len(top_features & planted) >= 6

    def test_case_scores_higher(self):
        df, meta = _synthetic()
        out = run_opls_da(df, meta, group_column="phenotype",
                          n_permutations=50, random_state=3)
        sc = out["score_table"]
        assert sc.loc[sc["phenotype"] == "case", "t_predictive"].mean() > \
               sc.loc[sc["phenotype"] == "control", "t_predictive"].mean()

    def test_no_signal_not_significant(self):
        df, meta = _synthetic(separation=0.0)
        out = run_opls_da(df, meta, group_column="phenotype",
                          n_permutations=50, random_state=3)
        stats = out["statistics"]
        assert stats["q2y"] < 0.4
        assert stats["permutation_p_q2y"] > 0.05

    def test_return_contract(self):
        df, meta = _synthetic()
        out = run_opls_da(df, meta, group_column="phenotype",
                          n_permutations=50, random_state=3)
        assert {"score_table", "vip_table", "splot_table", "plot_data",
                "vip_plot", "splot_plot", "statistics"} <= set(out)
        stats = out["statistics"]
        for key in ("r2y", "q2y", "permutation_p_q2y", "scaling",
                    "provenance", "interpretation"):
            assert key in stats
        assert "in-house" in stats["provenance"].lower()

    def test_reference_level_autodetect(self):
        df, meta = _synthetic()
        out = run_opls_da(df, meta, group_column="phenotype",
                          n_permutations=50, random_state=3)
        stats = out["statistics"]
        assert stats["case_group"] == "case"
        assert stats["reference_group"] == "control"

    def test_explicit_group_labels(self):
        df, meta = _synthetic()
        out = run_opls_da(df, meta, group_column="phenotype",
                          case_group="control", reference_group="case",
                          n_permutations=50, random_state=3)
        stats = out["statistics"]
        assert stats["case_group"] == "control"
        # flipped class definition flips score sign, not model quality
        sc = out["score_table"]
        assert sc.loc[sc["phenotype"] == "control", "t_predictive"].mean() > \
               sc.loc[sc["phenotype"] == "case", "t_predictive"].mean()

    def test_three_groups_rejected(self):
        df, meta = _synthetic()
        meta.loc[meta.index[:5], "phenotype"] = "third"
        with pytest.raises(ValueError, match="exactly 2 groups"):
            run_opls_da(df, meta, group_column="phenotype")

    def test_missing_group_column_rejected(self):
        df, meta = _synthetic()
        with pytest.raises(ValueError, match="group column"):
            run_opls_da(df, meta, group_column="nope")

    def test_uv_and_center_scaling_accepted(self):
        df, meta = _synthetic()
        for sc_method in ("uv", "center"):
            out = run_opls_da(df, meta, group_column="phenotype",
                              scaling=sc_method, n_permutations=50,
                              random_state=3)
            assert out["statistics"]["scaling"] == sc_method

    def test_bad_scaling_rejected(self):
        df, meta = _synthetic()
        with pytest.raises(ValueError, match="scaling"):
            run_opls_da(df, meta, group_column="phenotype", scaling="robust")
