"""omics_qc service tests: planted defects must be caught; honest 'not tested' otherwise.

Planted, deterministic fixtures: a batch shift applied to a group of samples in
BOTH layers (PERMANOVA R^2 must rise and the cross-layer confound flag must
fire), a sparse feature (low prevalence), NaNs in the metabolome (missingness),
no batch column (not_tested), the single-layer path, the output contract,
determinism and input immutability.
"""
import json
import re
from copy import deepcopy

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from app.services.omics_qc import run_omics_qc
from tests.same_result import assert_same_result


def _planted(n=12, shift=0.0, seed=21, n_micro=15, n_metab=12):
    rng = np.random.default_rng(seed)
    batch = np.array(["B0"] * (n // 2) + ["B1"] * (n - n // 2))
    lam = np.linspace(2.0, 200.0, n_micro)
    # batch shifts the COMPOSITION: only the first third of features is boosted
    # in B1 (scaling every feature equally would not move TSS relative abundances)
    boost = np.where((batch == "B1")[:, None] & (np.arange(n_micro)[None, :] < n_micro // 3),
                     1.0 + shift, 1.0)
    micro = rng.poisson(lam[None, :] * boost).astype(float)               # samples x features
    metab = rng.normal(100.0, 10.0, size=(n, n_metab)) \
        + shift * 25.0 * (batch == "B1").astype(float)[:, None]
    samples = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro.T, index=[f"bug{j}" for j in range(n_micro)], columns=samples)   # features x samples
    Y = pd.DataFrame(metab.T, index=[f"met{j}" for j in range(n_metab)], columns=samples)
    meta = pd.DataFrame({"batch": batch, "sample_type": ["stool"] * n}, index=samples)
    return X, Y, meta


def _by_check(out):
    return {(r["layer"], r["check"]): r for r in out["qc_table"]}


class TestOmicsQc:
    def test_planted_batch_effect_is_detected_in_both_layers(self):
        X, Y, meta = _planted(shift=1.0)
        out = run_omics_qc(X, Y, meta, batch_column="batch", n_permutations=199)
        s = out["statistics"]
        assert s["microbiome_batch_R2"] > 0.2 and s["metabolome_batch_R2"] > 0.2
        assert s["microbiome_batch_p"] < 0.05 and s["metabolome_batch_p"] < 0.05
        assert s["cross_layer_batch_confound"] == 1
        rows = _by_check(out)
        assert rows[("microbiome", "batch_R2")]["status"] == "warn"
        assert rows[("metabolome", "batch_p")]["status"] == "warn"
        assert any("covariate" in t for t in out["report_text"])

    def test_sparse_feature_dominance_and_heteroscedasticity(self):
        X, Y, _ = _planted(shift=0.0, seed=22)
        X.loc["rare_bug", :] = 0.0
        X.loc["rare_bug", "S0"] = 40.0                        # present in 1/12 = 8.3% of samples
        X.loc["bug0", "S0"] = 100000.0                        # one feature dominates sample S0
        out = run_omics_qc(X, Y)
        s = out["statistics"]
        assert s["microbiome_n_low_prevalence_features"] == 1
        assert s["microbiome_dominance"] > 0.5
        assert s["microbiome_heteroscedasticity_rho"] > 0.7   # Poisson counts: SD tracks the mean
        assert s["microbiome_batch_R2"] is None and s["cross_layer_batch_confound"] == 0
        rows = _by_check(out)
        assert rows[("microbiome", "n_low_prevalence_features")]["status"] == "warn"
        assert rows[("microbiome", "dominance")]["status"] == "warn"
        assert rows[("microbiome", "batch_R2")]["status"] == "not_tested"
        assert rows[("microbiome", "library_size_min")]["value"] > 0

    def test_missing_values_in_metabolome(self):
        X, Y, meta = _planted(shift=1.0, seed=23)
        Yn = Y.copy()
        for j in range(1, 12):                                # met1..met11: 2 NaNs each
            Yn.iloc[j, 0] = np.nan
            Yn.iloc[j, 1] = np.nan
        Yn.iloc[0, :8] = np.nan                               # met0 missing in 8 of 12 samples
        out = run_omics_qc(X, Yn, meta, batch_column="batch", n_permutations=199)
        s = out["statistics"]
        assert s["metabolome_nan_fraction"] == pytest.approx(30 / 144, abs=5e-4)  # value reported rounded
        assert s["metabolome_n_features_high_missing"] == 1
        assert s["metabolome_batch_R2"] is not None           # mean-imputed before the distances
        rows = _by_check(out)
        assert rows[("metabolome", "nan_fraction")]["status"] == "info"        # 20.8% <= 50% threshold
        assert rows[("metabolome", "n_features_high_missing")]["status"] == "warn"

    def test_no_batch_column_not_tested(self):
        X, Y, _ = _planted(shift=0.0, seed=24)
        out = run_omics_qc(X, Y)                              # no metadata at all
        s = out["statistics"]
        assert s["microbiome_batch_R2"] is None and s["microbiome_batch_p"] is None
        assert s["cross_layer_batch_confound"] == 0 and s["n_shared_samples"] == 12
        rows = _by_check(out)
        for lyr in ("microbiome", "metabolome"):
            assert rows[(lyr, "batch_R2")]["status"] == "not_tested"
            assert rows[(lyr, "sample_type_check")]["status"] == "not_tested"

    def test_a_closed_table_is_recognised(self):
        """A MetaPhlAn-style table (every rank listed, each summing to 100) has the
        same 'library size' in every sample: that is a property of the table, not
        a sequencing depth, and the report must say so."""
        X, _Y, meta = _planted(n=12)
        closed = (X / X.sum(axis=0) * 100.0).round(5)         # values rounded as in a real profile
        out = run_omics_qc(closed, None, meta, batch_column="batch")
        row = _by_check(out)[("microbiome", "constant_total")]
        assert row["status"] == "info" and row["value"] == 100.0
        assert "not a sequencing depth" in row["detail"]
        assert "several taxonomic ranks" in " ".join(out["report_text"])
        # counts do not trigger it
        out2 = run_omics_qc(X, None, meta, batch_column="batch")
        assert ("microbiome", "constant_total") not in _by_check(out2)

    def test_single_layer_path(self):
        X, _, meta = _planted(shift=0.0, seed=25)
        out = run_omics_qc(X, None, meta, batch_column="batch")
        s = out["statistics"]
        assert out["n_samples"] == 12 and s["microbiome_n_samples"] == 12
        assert "metabolome_n_samples" not in s
        assert s["n_shared_samples"] == 0 and s["cross_layer_batch_confound"] == 0
        assert {r["layer"] for r in out["qc_table"]} == {"microbiome"}
        rows = _by_check(out)
        assert rows[("microbiome", "sample_type_check")]["status"] == "not_tested"
        assert s["microbiome_batch_R2"] is not None           # batch column still testable
        json.dumps(out, default=str)

    def test_output_contract_and_warnings_table(self):
        X, Y, meta = _planted(shift=1.0, seed=26)
        out = run_omics_qc(X, Y, meta, batch_column="batch", sample_type_column="sample_type",
                           n_permutations=99)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples", "statistics",
                    "report_text", "significant_features", "report_table", "n_significant",
                    "plot_data", "plots"):
            assert key in out
        assert out["module"] == "omics_qc"
        assert out["provenance"]["fidelity"] == "in the style of"
        assert "permanova" in out["provenance"]["note"].lower()
        assert 2 <= len(out["report_text"]) <= 6
        table = out["qc_table"]
        n_warn = sum(1 for r in table if r["status"] == "warn")
        assert out["n_significant"] == n_warn
        assert len(out["significant_features"]) <= 10
        assert all(r["status"] == "warn" for r in out["significant_features"])
        assert out["plot_data"]["data"]
        assert set(out["plots"]) == {"status_heatmap", "library_sizes"}
        assert out["report_table"]["title"] and len(out["report_table"]["rows"]) == len(table)
        assert _by_check(out)[("microbiome", "sample_type_check")]["status"] == "pass"
        json.dumps(out, default=str)

    def test_deterministic(self):
        X, Y, meta = _planted(shift=1.0, seed=27)
        a = run_omics_qc(X, Y, meta, batch_column="batch", n_permutations=99)
        b = run_omics_qc(X, Y, meta, batch_column="batch", n_permutations=99)
        assert_same_result(a["statistics"], b["statistics"])

    def test_inputs_not_mutated_and_empty_raises(self):
        X, Y, meta = _planted(shift=0.0, seed=28)
        X0, Y0, M0 = deepcopy(X), deepcopy(Y), deepcopy(meta)
        run_omics_qc(X, Y, meta, batch_column="batch")
        assert_frame_equal(X, X0)
        assert_frame_equal(Y, Y0)
        assert_frame_equal(meta, M0)
        with pytest.raises(ValueError):
            run_omics_qc(pd.DataFrame())
        with pytest.raises(ValueError):
            run_omics_qc(X, pd.DataFrame())


class TestRobustness:
    """LLM-agent abuse cases: degenerate data, swapped tables, duplicate IDs."""

    def test_degenerate_distances_are_not_tested(self):
        X, Y, meta = _planted(shift=1.0, seed=41)
        Xc = X.copy()
        for c in Xc.columns:                                # every sample identical
            Xc[c] = 7.0
        out = run_omics_qc(Xc, Y, meta, batch_column="batch", n_permutations=99)
        rows = _by_check(out)
        br = rows[("microbiome", "batch_R2")]
        assert br["status"] == "not_tested" and br["value"] is None
        assert rows[("microbiome", "batch_p")]["value"] is None
        assert "identical" in br["detail"] or "degenerate" in br["detail"]
        assert out["statistics"]["microbiome_batch_R2"] is None
        assert out["statistics"]["cross_layer_batch_confound"] == 0

    def test_swapped_table_raises_clear_error(self):
        X, Y, meta = _planted(shift=0.0, seed=42)
        with pytest.raises(ValueError, match="transposed"):
            run_omics_qc(X.T, Y, meta, batch_column="batch")

    def test_duplicate_sample_ids_dropped_and_disclosed(self):
        X, Y, meta = _planted(shift=0.0, seed=43)
        Xd = pd.concat([X, X[["S2"]].rename(columns={"S2": "S3"})], axis=1)
        out = run_omics_qc(Xd, Y, meta, batch_column="batch")
        s = out["statistics"]
        assert s["microbiome_n_duplicate_ids_dropped"] == 1
        assert s["microbiome_n_samples"] == 12
        assert any("duplicate" in t for t in out["report_text"])

    def test_no_misattributed_protocol_step(self):
        X, Y, _ = _planted(shift=0.0, seed=44)
        Y2 = Y.copy()
        Y2.columns = [f"M{i}" for i in range(8)] + [f"S{i}" for i in range(8, 12)]
        meta2 = pd.DataFrame({
            "sample_type": ["stool"] * 12 + ["serum"] * 8,
        }, index=[f"S{i}" for i in range(12)] + [f"M{i}" for i in range(8)])
        out = run_omics_qc(X, Y2, meta2, sample_type_column="sample_type")
        rows = _by_check(out)
        # reach the branch whose wording cites the review for a protocol step
        assert rows[("microbiome", "sample_type_check")]["status"] == "warn"
        joined = " ".join(out["report_text"]) + " " + out["provenance"]["reference"] \
            + " " + out["provenance"]["note"]
        assert not re.search(r"(?i)per Muller", joined)
        assert not re.search(r"(?i)Muller[^;]*protocol step", joined)
        assert "Muller" in out["provenance"]["reference"]      # still cited for the question
        assert "permanova" in out["provenance"]["note"].lower()  # engine names real software
