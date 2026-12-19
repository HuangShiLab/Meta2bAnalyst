"""sample_linkage service tests: pairing must be exact or by design key, never guessed.

Planted, deterministic fixtures: exact IDs, design-key pairing across different
IDs, duplicated keys that must stay ambiguous, timepoint mismatches flagged
when the time column is not part of the key, missing metadata, the single-layer
coverage path, the output contract and input immutability.
"""
import json
import re
from copy import deepcopy

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from app.services.sample_linkage import run_sample_linkage


def _table(n, prefix, seed=1, n_feats=6):
    rng = np.random.default_rng(seed)
    data = rng.integers(20, 500, size=(n_feats, n)).astype(float)
    return pd.DataFrame(data, index=[f"bug{i}" for i in range(n_feats)],
                        columns=[f"{prefix}{i}" for i in range(n)])


def _meta(subject_time_rows, index):
    """metadata: one (subject, timepoint) pair per sample id."""
    return pd.DataFrame({"subject": [s for s, _ in subject_time_rows],
                         "timepoint": [t for _, t in subject_time_rows]}, index=index)


class TestSampleLinkage:
    def test_exact_ids_pair_without_metadata(self):
        X = _table(6, "S", seed=1)
        Y = _table(6, "S", seed=2)
        out = run_sample_linkage(X, Y)
        s = out["statistics"]
        assert s["n_samples_layer1"] == 6 and s["n_samples_layer2"] == 6
        assert s["n_exact"] == 6 and s["n_by_design"] == 0 and s["n_paired"] == 6
        assert s["fraction_paired"] == 1.0
        assert s["pairing_method"] == "exact_id" and s["recommended_link_by"] == ""
        assert s["n_unmatched_layer1"] == 0 and s["n_unmatched_layer2"] == 0 and s["n_ambiguous"] == 0
        tab = out["linkage_table"]
        assert all(r["match_type"] == "exact_id" for r in tab)
        assert all(r["sample_layer2"] == r["sample_layer1"] for r in tab)
        assert all(r["flags"] == [] for r in tab)

    def test_different_ids_pair_by_subject_and_timepoint(self):
        X = _table(6, "S", seed=3)
        Y = _table(6, "M", seed=4)
        rows = [("P0", "t0"), ("P1", "t1"), ("P2", "t0"), ("P3", "t1"), ("P4", "t0"), ("P5", "t1")]
        meta = _meta(rows * 2, [f"S{i}" for i in range(6)] + [f"M{i}" for i in range(6)])
        out = run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint")
        s = out["statistics"]
        assert s["n_exact"] == 0 and s["n_by_design"] == 6 and s["n_paired"] == 6
        assert s["pairing_method"] == "design_key:subject+timepoint"
        assert s["recommended_link_by"] == "subject+timepoint"
        tab = {r["sample_layer1"]: r for r in out["linkage_table"]}
        assert tab["S3"]["sample_layer2"] == "M3"
        assert all(r["match_type"] == "by_design_key" and r["flags"] == [] for r in tab.values())
        assert s["n_timepoint_mismatch"] == 0 and s["n_ambiguous"] == 0
        assert any("link_by" in t and "subject" in t for t in out["report_text"])
        fig = out["plots"]["subject_time_heatmap"]
        assert len(fig["data"]) == 2                      # one coverage heatmap per layer

    def test_duplicate_design_keys_are_ambiguous_and_never_paired(self):
        X = _table(4, "S", seed=5)
        Y = _table(4, "M", seed=6)
        rows = [("P0", "t0"), ("P0", "t0"), ("P1", "t0"), ("P1", "t0")]
        meta = _meta(rows * 2, [f"S{i}" for i in range(4)] + [f"M{i}" for i in range(4)])
        out = run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint")
        s = out["statistics"]
        assert s["n_paired"] == 0 and s["pairing_method"] == "none"
        assert s["n_ambiguous"] == 8 and s["n_ambiguous_layer1"] == 4 and s["n_ambiguous_layer2"] == 4
        tab = out["linkage_table"]
        assert all(r["match_type"] == "ambiguous" and r["sample_layer2"] is None for r in tab)
        assert all("duplicate_subject_time" in r["flags"] for r in tab)
        assert s["n_duplicate_subject_time"] == 4

    def test_timepoint_mismatch_flagged_when_time_not_in_key(self):
        X = _table(3, "S", seed=7)
        Y = _table(3, "M", seed=8)
        meta = _meta([("P0", "t0"), ("P1", "t0"), ("P2", "t0"),
                      ("P0", "t1"), ("P1", "t0"), ("P2", "t0")],
                     [f"S{i}" for i in range(3)] + [f"M{i}" for i in range(3)])
        out = run_sample_linkage(X, Y, meta, link_by=["subject"])
        s = out["statistics"]
        assert s["n_by_design"] == 3 and s["pairing_method"] == "design_key:subject"
        assert s["n_timepoint_mismatch"] == 1
        tab = {r["sample_layer1"]: r for r in out["linkage_table"]}
        assert "timepoint_mismatch" in tab["S0"]["flags"]
        assert tab["S1"]["flags"] == [] and tab["S2"]["flags"] == []
        assert tab["S0"]["subject"] == "P0"

    def test_missing_metadata_counted(self):
        X = _table(4, "S", seed=9)
        Y = _table(4, "S", seed=10)
        meta = _meta([("P0", "t0"), ("P1", "t0"), ("P2", "t1")], ["S0", "S1", "S2"])
        out = run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint")
        s = out["statistics"]
        assert s["n_exact"] == 4 and s["n_paired"] == 4          # exact pairing needs no metadata
        assert s["n_missing_metadata"] == 1 and s["n_in_metadata"] == 3
        tab = {r["sample_layer1"]: r for r in out["linkage_table"]}
        assert "missing_metadata" in tab["S3"]["flags"]
        assert tab["S3"]["subject"] is None and tab["S3"]["match_type"] == "exact_id"

    def test_design_pairing_with_missing_metadata_leaves_sample_unmatched(self):
        X = _table(3, "S", seed=11)
        Y = _table(3, "M", seed=12)
        meta = _meta([("P0", "t0"), ("P1", "t0"), ("P2", "t0"), ("P0", "t0"), ("P1", "t0")],
                     [f"S{i}" for i in range(3)] + [f"M{i}" for i in range(2)])
        out = run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint")
        s = out["statistics"]
        assert s["n_by_design"] == 2
        assert s["n_unmatched_layer1"] == 1 and s["n_unmatched_layer2"] == 1
        tab = {r["sample_layer1"]: r for r in out["linkage_table"]}
        # S2 has complete metadata (key (P2, t0)) - its metabolome partner M2 is
        # the sample that lacks metadata, so S2 is unmatched but not flagged
        assert tab["S2"]["match_type"] == "unmatched" and tab["S2"]["flags"] == []
        assert out["unmatched_layer2_samples"] == ["M2"]
        assert s["n_missing_metadata_layer2"] == 1 and s["n_missing_metadata"] == 0

    def test_single_layer_reports_metadata_coverage(self):
        X = _table(5, "S", seed=13)
        meta = _meta([("P0", "t0"), ("P0", "t1"), ("P1", "t0"), ("P1", "t1"), ("P0", "t0")],
                     [f"S{i}" for i in range(5)])
        out = run_sample_linkage(X, None, meta, subject_column="subject", time_column="timepoint")
        s = out["statistics"]
        assert s["n_samples_layer2"] == 0 and s["n_paired"] == 0 and s["pairing_method"] == "none"
        assert s["n_in_metadata"] == 5 and s["n_subjects"] == 2 and s["n_timepoints"] == 2
        assert s["n_duplicate_subject_time"] == 2 and s["n_duplicate_subject_time_keys"] == 1
        cov = out["metadata_coverage"]
        dups = {r["sample"] for r in cov if r["duplicate_subject_time"]}
        assert dups == {"S0", "S4"}
        fig = out["plots"]["subject_time_heatmap"]
        assert len(fig["data"]) == 1
        assert any("metabolome" in t for t in out["report_text"])

    def test_output_contract(self):
        X = _table(6, "S", seed=14)
        Y = _table(6, "M", seed=15)
        meta = _meta([("P0", "t0")] * 12, [f"S{i}" for i in range(6)] + [f"M{i}" for i in range(6)])
        out = run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint",
                                 site_column="site")               # site column absent -> reported, no crash
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "report_table",
                    "n_significant", "plot_data"):
            assert key in out
        assert out["method"] == "sample_linkage" and out["module"] == "sample_linkage"
        assert out["provenance"]["fidelity"] == "in the style of"
        assert "Muller" in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert len(out["significant_features"]) <= 10
        assert isinstance(out["n_significant"], int)
        assert out["plot_data"]["data"]
        assert out["report_table"]["title"] and out["report_table"]["rows"]
        json.dumps(out, default=str)                              # JSON-safe result

    def test_empty_table_raises(self):
        with pytest.raises(ValueError):
            run_sample_linkage(pd.DataFrame(), _table(3, "M"))

    def test_inputs_not_mutated(self):
        X = _table(5, "S", seed=16)
        Y = _table(5, "M", seed=17)
        meta = _meta([("P0", "t0")] * 10, [f"S{i}" for i in range(5)] + [f"M{i}" for i in range(5)])
        X0, Y0, M0 = deepcopy(X), deepcopy(Y), deepcopy(meta)
        run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint")
        assert_frame_equal(X, X0)
        assert_frame_equal(Y, Y0)
        assert_frame_equal(meta, M0)


class TestRobustness:
    """LLM-agent abuse cases: string parameters, swapped tables, duplicate IDs."""

    def test_duplicate_sample_ids_dropped_and_disclosed(self):
        X = _table(4, "S", seed=30)
        X = pd.concat([X, X[["S2"]].rename(columns={"S2": "S3"})], axis=1)  # 5 cols, 4 unique IDs
        Y = _table(4, "S", seed=31)
        out = run_sample_linkage(X, Y)
        s = out["statistics"]
        assert s["n_samples_layer1"] == 4 and s["n_duplicate_ids_layer1"] == 1
        assert any("duplicate" in t for t in out["report_text"])

    def test_swapped_table_raises_clear_error(self):
        X = _table(5, "S", seed=32)                           # features x samples
        meta = _meta([("P0", "t0")] * 10, [f"S{i}" for i in range(10)])
        with pytest.raises(ValueError, match="transposed"):
            run_sample_linkage(X.T, _table(5, "S", seed=33), meta)

    def test_link_by_accepts_comma_string(self):
        X = _table(6, "S", seed=3)
        Y = _table(6, "M", seed=4)
        rows = [("P0", "t0"), ("P1", "t1"), ("P2", "t0"), ("P3", "t1"), ("P4", "t0"), ("P5", "t1")]
        meta = _meta(rows * 2, [f"S{i}" for i in range(6)] + [f"M{i}" for i in range(6)])
        out = run_sample_linkage(X, Y, meta, link_by="subject,timepoint")
        s = out["statistics"]
        assert s["n_by_design"] == 6 and s["pairing_method"] == "design_key:subject+timepoint"
        assert s["n_ambiguous"] == 0

    def test_int_and_str_sample_ids_match(self):
        X = _table(8, "S", seed=34)
        Y = _table(8, "S", seed=35)
        Y.columns = [101 + i for i in range(8)]               # int sample IDs in layer 2
        rows = [("P0", "t0"), ("P1", "t0"), ("P2", "t0"), ("P3", "t0"),
                ("P4", "t0"), ("P5", "t0"), ("P6", "t0"), ("P7", "t0")]
        meta = _meta(rows * 2, [str(101 + i) for i in range(8)] + [f"S{i}" for i in range(8)])
        out = run_sample_linkage(X, Y, meta, subject_column="subject", time_column="timepoint")
        s = out["statistics"]
        assert s["n_by_design"] == 8                          # 101 vs "101" pair through the metadata

    def test_no_misattributed_protocol_step(self):
        X = _table(3, "S", seed=7)
        Y = _table(3, "M", seed=8)
        meta = _meta([("P0", "t0"), ("P1", "t0"), ("P2", "t0"),
                      ("P0", "t1"), ("P1", "t0"), ("P2", "t0")],
                     [f"S{i}" for i in range(3)] + [f"M{i}" for i in range(3)])
        out = run_sample_linkage(X, Y, meta, link_by=["subject"])  # reaches the mismatch wording
        assert out["statistics"]["n_timepoint_mismatch"] == 1
        joined = " ".join(out["report_text"]) + " " + out["provenance"]["reference"] \
            + " " + out["provenance"]["note"]
        # the eight-step protocol is the platform's own order (it follows a reading
        # guide to the review); the review itself must not be credited with protocol steps
        assert not re.search(r"(?i)per Muller", joined)
        assert not re.search(r"(?i)Muller[^;]*protocol step", joined)
        assert "Muller" in out["provenance"]["reference"]      # still cited for the question
