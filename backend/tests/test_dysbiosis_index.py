"""Microbial Dysbiosis index (MD-index) service tests."""
import numpy as np
import pandas as pd
import pytest

from app.services.dysbiosis_index import run_dysbiosis_index

RNG = np.random.default_rng(11)
N_PER_GROUP = 20


def _synthetic(n_per_group: int = N_PER_GROUP):
    """Two groups with 3 planted case-enriched and 3 planted case-depleted
    features plus noise. Returns (df features x samples, metadata)."""
    n = 2 * n_per_group
    samples = [f"S{i}" for i in range(n)]
    status = ["case"] * n_per_group + ["control"] * n_per_group

    data = {}
    # enriched in case
    for k in range(3):
        data[f"enriched_{k}"] = np.concatenate([
            RNG.normal(60, 10, n_per_group), RNG.normal(20, 8, n_per_group)])
    # depleted in case
    for k in range(3):
        data[f"depleted_{k}"] = np.concatenate([
            RNG.normal(15, 6, n_per_group), RNG.normal(55, 10, n_per_group)])
    # noise
    for k in range(6):
        data[f"noise_{k}"] = RNG.normal(30, 12, n)
    df = pd.DataFrame(data, index=samples).T.clip(lower=0)
    meta = pd.DataFrame({"status": status}, index=samples)
    return df, meta


class TestDysbiosisIndex:
    def test_case_group_has_higher_index(self):
        df, meta = _synthetic()
        out = run_dysbiosis_index(df, meta, group_column="status")
        stats = out["statistics"]
        assert stats["case_group"] == "case"
        assert stats["reference_group"] == "control"
        assert stats["md_index_case_median"] > stats["md_index_reference_median"]
        assert stats["mannwhitney_pvalue"] < 0.05

    def test_planted_features_recovered(self):
        df, meta = _synthetic()
        out = run_dysbiosis_index(df, meta, group_column="status")
        stats = out["statistics"]
        assert stats["n_increased"] >= 3
        assert stats["n_depleted"] >= 3
        assert all(f"enriched_{k}" in stats["increased_features"] for k in range(3))
        assert all(f"depleted_{k}" in stats["depleted_features"] for k in range(3))

    def test_return_contract(self):
        df, meta = _synthetic()
        out = run_dysbiosis_index(df, meta, group_column="status")
        assert {"index_table", "plot_data", "screen_table", "statistics"} <= set(out)
        idx = out["index_table"]
        assert {"sample_id", "md_index", "status"} <= set(idx.columns)
        assert len(idx) == 2 * N_PER_GROUP

    def test_explicit_group_labels(self):
        df, meta = _synthetic()
        out = run_dysbiosis_index(
            df, meta, group_column="status",
            case_group="case", reference_group="control",
        )
        assert out["statistics"]["case_group"] == "case"

    def test_three_groups_rejected(self):
        df, meta = _synthetic()
        meta.loc[meta.index[:5], "status"] = "third"
        with pytest.raises(ValueError, match="exactly 2 groups"):
            run_dysbiosis_index(df, meta, group_column="status")

    def test_missing_group_column_rejected(self):
        df, meta = _synthetic()
        with pytest.raises(ValueError, match="group column"):
            run_dysbiosis_index(df, meta, group_column="nope")

    def test_no_signal_raises_honestly(self):
        # all features pure noise -> screen finds no both-direction sets
        n = 2 * N_PER_GROUP
        samples = [f"S{i}" for i in range(n)]
        df = pd.DataFrame(
            RNG.normal(30, 10, (6, n)), index=[f"f{k}" for k in range(6)],
            columns=samples).clip(lower=0)
        meta = pd.DataFrame(
            {"status": ["case"] * N_PER_GROUP + ["control"] * N_PER_GROUP},
            index=samples)
        with pytest.raises(ValueError):
            run_dysbiosis_index(df, meta, group_column="status",
                                pvalue_threshold=1e-6)
