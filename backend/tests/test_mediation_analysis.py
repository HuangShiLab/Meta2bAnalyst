"""Bidirectional mediation analysis service tests."""
import numpy as np
import pandas as pd
import pytest

from app.services.mediation_analysis import run_bidirectional_mediation

RNG = np.random.default_rng(23)
N = 60


def _synthetic(n: int = N):
    """Plant one X -> M -> Y chain plus noise features in both layers.
    Returns (df layer1, df2 layer2, metadata)."""
    samples = [f"S{i}" for i in range(n)]
    x = RNG.normal(size=n)
    m = 0.8 * x + RNG.normal(scale=0.2, size=n)
    y = 0.7 * m + RNG.normal(scale=0.2, size=n)

    layer1 = {"X1": x}
    layer2 = {"M1": m}
    for k in range(4):
        layer1[f"x_noise_{k}"] = RNG.normal(size=n)
        layer2[f"m_noise_{k}"] = RNG.normal(size=n)
    df = pd.DataFrame(layer1, index=samples).T
    df2 = pd.DataFrame(layer2, index=samples).T
    meta = pd.DataFrame({"outcome": y}, index=samples)
    return df, df2, meta


class TestBidirectionalMediation:
    def test_planted_chain_detected_forward(self):
        df, df2, meta = _synthetic()
        out = run_bidirectional_mediation(
            df, df2, meta, outcome_column="outcome",
            n_bootstrap=200, random_state=5)
        sig = out["significant_table"]
        fwd = sig[sig["direction"] == "forward"]
        planted = fwd[(fwd["exposure"] == "X1") & (fwd["mediator"] == "M1")]
        assert not planted.empty, "planted X1 -> M1 -> Y chain not significant"
        row = planted.iloc[0]
        assert row["indirect_effect"] > 0
        assert row["ci_low"] > 0

    def test_return_contract(self):
        df, df2, meta = _synthetic()
        out = run_bidirectional_mediation(
            df, df2, meta, outcome_column="outcome",
            n_bootstrap=200, random_state=5)
        assert {"mediation_table", "significant_table", "sankey_plot",
                "statistics"} <= set(out)
        stats = out["statistics"]
        for key in ("n_samples", "n_triplets_screened", "n_significant_forward",
                    "n_significant_reverse", "interpretation"):
            assert key in stats
        assert stats["n_samples"] == N
        # bootstrap runs both directions for every screened triplet
        med = out["mediation_table"]
        assert {"forward", "reverse"} <= set(med["direction"].unique())

    def test_missing_second_layer_rejected(self):
        df, df2, meta = _synthetic()
        with pytest.raises(ValueError, match="two omics layers"):
            run_bidirectional_mediation(df, None, meta, outcome_column="outcome")

    def test_missing_outcome_column_rejected(self):
        df, df2, meta = _synthetic()
        with pytest.raises(ValueError, match="not in metadata"):
            run_bidirectional_mediation(df, df2, meta, outcome_column="nope")

    def test_too_few_shared_samples_rejected(self):
        df, df2, meta = _synthetic()
        with pytest.raises(ValueError, match=">=10 samples"):
            run_bidirectional_mediation(
                df.iloc[:, :5], df2.iloc[:, :5], meta.iloc[:5],
                outcome_column="outcome")

    def test_no_signal_raises_honestly(self):
        samples = [f"S{i}" for i in range(N)]
        df = pd.DataFrame(RNG.normal(size=(4, N)),
                          index=[f"x{k}" for k in range(4)], columns=samples)
        df2 = pd.DataFrame(RNG.normal(size=(4, N)),
                           index=[f"m{k}" for k in range(4)], columns=samples)
        meta = pd.DataFrame({"outcome": RNG.normal(size=N)}, index=samples)
        with pytest.raises(ValueError, match="prescreen"):
            run_bidirectional_mediation(
                df, df2, meta, outcome_column="outcome",
                screen_threshold=1e-6, n_bootstrap=100)

    def test_binary_outcome_accepted(self):
        df, df2, meta = _synthetic()
        y = (meta["outcome"] > meta["outcome"].median()).map(
            {True: "case", False: "ctrl"})
        meta = meta.assign(binary=y)
        out = run_bidirectional_mediation(
            df, df2, meta, outcome_column="binary",
            n_bootstrap=100, random_state=5)
        assert out["statistics"]["n_samples"] == N
