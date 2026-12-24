"""Two-layer modules and services on a session whose microbiome table merges body sites.

A multi-site session keeps one microbiome table (sample IDs ``S1_gut`` /
``S1_nasal``) beside a metabolome that names the visits (``S1``). The Agent
reads a session's newest microbiome table, so every sample-level two-layer
module met two tables with no shared sample ID and reported "Only 0 samples
are shared between the two omics tables. Check that sample IDs match across
both files" / "Need >=3 common samples, got 0" -- true, and no help to someone
who uploaded the multi-site layout the Multi-site page asks for.
"""
import numpy as np
import pandas as pd
import pytest

from app.agent.executor import _pair_layers, _refuse_merged_site_table
from app.services.cross_omics import run_cross_omics_analysis, run_mantel, run_procrustes
from app.services.multiomics_common import merged_site_hint, shared_samples_error


def _merged_tables(n_visits=8, n_micro=6, n_meta=5, suffixes=("_gut", "_nasal")):
    rng = np.random.default_rng(0)
    visits = [f"S{i:02d}" for i in range(1, n_visits + 1)]
    microbiome = pd.DataFrame(rng.random((n_micro, n_visits * len(suffixes))),
                              index=[f"g{i}" for i in range(n_micro)],
                              columns=[v + s for v in visits for s in suffixes])
    metabolome = pd.DataFrame(rng.random((n_meta, n_visits)), index=[f"m{i}" for i in range(n_meta)],
                              columns=visits)
    metadata = pd.DataFrame({"Site": [s[1:] for v in visits for s in suffixes],
                             "Host_ID": [f"P{i % 3}" for _ in suffixes for i in range(n_visits)]},
                            index=microbiome.columns)
    return microbiome, metabolome, metadata


class TestHint:
    def test_a_merged_site_table_is_recognised(self):
        microbiome, metabolome, _ = _merged_tables()
        hint = merged_site_hint(microbiome, metabolome)
        assert hint and "merges several body sites" in hint
        assert "_gut, _nasal" in hint and "S01_gut is visit S01" in hint
        assert "cross_site_permanova" in hint and "gbdt_interaction" in hint

    def test_tables_that_simply_do_not_match_get_no_hint(self):
        microbiome, metabolome, _ = _merged_tables()
        other = metabolome.set_axis([f"P{i}" for i in range(metabolome.shape[1])], axis=1)
        assert merged_site_hint(microbiome, other) is None
        assert merged_site_hint(None, metabolome) is None

    def test_fewer_than_three_matches_get_no_hint(self):
        microbiome, metabolome, _ = _merged_tables()
        two_visits = metabolome[["S01", "S02"]]
        assert merged_site_hint(microbiome, two_visits) is None

    def test_the_error_names_both_tables(self):
        microbiome, metabolome, _ = _merged_tables()
        text = shared_samples_error(microbiome, metabolome, 0)
        assert text.startswith("Need >= 3 samples shared by both tables, got 0. The first table has 16 samples "
                               "(e.g. S01_gut, S01_nasal, S02_gut) and the second has 8 (e.g. S01, S02, S03)")
        assert text.endswith("tables are paired by sample ID. " + merged_site_hint(microbiome, metabolome))

    def test_without_the_layout_only_the_counts_are_reported(self):
        a = pd.DataFrame(np.eye(4), columns=list("abcd"))
        b = pd.DataFrame(np.eye(3), columns=list("xyz"))
        text = shared_samples_error(a, b, 1, minimum=5)
        assert text == ("Need >= 5 samples shared by both tables, got 1. The first table has 4 samples "
                        "(e.g. a, b, c) and the second has 3 (e.g. x, y, z); the tables are paired by sample ID.")


class TestServices:
    def test_mantel_says_what_the_tables_hold(self):
        microbiome, metabolome, _ = _merged_tables()
        error = run_mantel(microbiome, metabolome)["error"]
        assert "Need >= 3 samples shared by both tables, got 0" in error
        assert "merges several body sites" in error and "one body site per session" in error

    def test_procrustes_and_the_page_endpoint_use_the_same_message(self):
        microbiome, metabolome, metadata = _merged_tables()
        assert "merges several body sites" in run_procrustes(microbiome, metabolome)["error"]
        for analysis_type in ("procrustes", "mantel", "correlation"):
            result = run_cross_omics_analysis(microbiome, metabolome, metadata,
                                              parameters={"analysis_type": analysis_type})
            assert "error" in result and "merges several body sites" in result["error"], analysis_type

    def test_tables_that_share_samples_still_run(self):
        microbiome, metabolome, _ = _merged_tables(n_visits=12)
        gut = microbiome[[c for c in microbiome.columns if c.endswith("_gut")]].set_axis(metabolome.columns, axis=1)
        assert "error" not in run_mantel(gut, metabolome, n_permutations=9)


class TestAgentWrappers:
    def test_sample_level_modules_are_refused_before_the_service_runs(self):
        microbiome, metabolome, metadata = _merged_tables()
        with pytest.raises(ValueError, match=r"The two layers share no sample ID\. .*merges several body sites"):
            _pair_layers(microbiome, metabolome, metadata, {})
        with pytest.raises(ValueError, match="cross_site_permanova"):
            _refuse_merged_site_table(microbiome, metabolome)

    def test_the_refusal_does_not_trigger_a_parameter_repair(self):
        # the executor repairs "not found"-style failures by dropping parameters; this one is a layout
        from app.agent.executor import WorkflowExecutor
        microbiome, metabolome, _ = _merged_tables()
        with pytest.raises(ValueError) as excinfo:
            _refuse_merged_site_table(microbiome, metabolome)
        message = str(excinfo.value).lower()
        assert not any(marker in message for marker in WorkflowExecutor._REPAIRABLE_MARKERS), message

    def test_mediation_is_refused_the_same_way(self):
        from app.agent.executor import _run_bidirectional_mediation
        microbiome, metabolome, metadata = _merged_tables()
        with pytest.raises(ValueError, match="The two layers share no sample ID"):
            _run_bidirectional_mediation(microbiome, metabolome, metadata, outcome_column="y")

    def test_mediation_still_reaches_its_service_on_a_paired_session(self):
        from app.agent.executor import _run_bidirectional_mediation
        microbiome, metabolome, metadata = _merged_tables()
        gut = microbiome[[c for c in microbiome.columns if c.endswith("_gut")]].set_axis(metabolome.columns, axis=1)
        meta = pd.DataFrame({"Site": "gut", "y": np.arange(metabolome.shape[1], dtype=float)}, index=metabolome.columns)
        # the eight paired samples reach the service, which states its own need
        with pytest.raises(ValueError, match=r"needs >=10 samples shared by both layers and metadata; got 8"):
            _run_bidirectional_mediation(gut, metabolome, meta, outcome_column="y", n_bootstrap=9)

    def test_shared_samples_pass_through(self):
        microbiome, metabolome, metadata = _merged_tables()
        gut = microbiome[[c for c in microbiome.columns if c.endswith("_gut")]].set_axis(metabolome.columns, axis=1)
        df, df2, meta, pairing = _pair_layers(gut, metabolome, metadata, {})
        assert pairing is None and df is gut and df2 is metabolome

    def test_a_design_key_pairing_is_never_second_guessed(self):
        # the caller named the key: the alignment reports what became of it, not the ID hint
        microbiome, metabolome, metadata = _merged_tables()
        n_visits = metabolome.shape[1]
        metadata = pd.concat([metadata, pd.DataFrame({"Site": "plasma", "Host_ID": [f"P{i % 3}" for i in range(n_visits)]},
                                                     index=metabolome.columns)])
        with pytest.raises(ValueError) as excinfo:
            _pair_layers(microbiome, metabolome, metadata, {"link_by": ["Host_ID", "Site"]})
        assert "design key" in str(excinfo.value)
        assert "merges several body sites" not in str(excinfo.value)


def _two_group_table(n=16, seed=1, signal=True):
    """Samples x nothing: features x samples; f0 higher and f1 lower in 'case' when there is a signal."""
    rng = np.random.default_rng(seed)
    groups = ["case"] * (n // 2) + ["ref"] * (n // 2)
    values = rng.random((6, n)) + 0.1
    case = np.array([g == "case" for g in groups])
    if signal:
        values[0] += np.where(case, 5.0, 0.0)
        values[1] += np.where(case, 0.0, 5.0)
    table = pd.DataFrame(values, index=[f"f{i}" for i in range(6)],
                         columns=[f"S{i:02d}" for i in range(n)])
    return table, pd.DataFrame({"grp": groups}, index=table.columns)


class TestOneMergedTable:
    """Single-table modules on a table that merges body sites: the layout is
    named wherever the answer depends on it."""

    def test_the_layout_is_read_from_the_sample_ids(self):
        from app.services.multiomics_common import merged_table_note, site_suffixes

        microbiome, _, _ = _merged_tables()
        assert site_suffixes(microbiome.columns) == ["_gut", "_nasal"]
        assert "merges body sites" in merged_table_note(microbiome)
        # ordinary IDs with one underscored part are not a site layout
        assert site_suffixes([f"Sample_{i}" for i in range(20)]) == []
        assert site_suffixes([]) == [] and merged_table_note(None) is None
        # two visits at two sites are too few to tell
        assert site_suffixes(["S1_gut", "S1_nasal", "S2_gut", "S2_nasal"]) == []

    def test_the_shared_alignment_names_the_layout(self):
        from app.services.multiomics_common import align_layers

        microbiome, metabolome, _ = _merged_tables()
        with pytest.raises(ValueError, match=r"only 0 sample\(s\) shared .*The first table merges several body sites"):
            align_layers(microbiome, metabolome)
        other = metabolome.set_axis([f"P{i}" for i in range(metabolome.shape[1])], axis=1)
        with pytest.raises(ValueError, match=r"only 0 sample\(s\) shared .*pair them with link_by"):
            align_layers(microbiome, other)

    def test_the_services_that_align_layers_say_it_too(self):
        from app.services.halla import run_halla
        from app.services.diablo import run_diablo
        from app.services.melonnpan import run_melonnpan
        from app.services.layer_association import run_layer_association

        microbiome, metabolome, metadata = _merged_tables(n_visits=12)
        for run in (lambda: run_halla(microbiome, metabolome, metadata),
                    lambda: run_diablo(microbiome, metabolome, metadata, group_column="Host_ID"),
                    lambda: run_melonnpan(microbiome, metabolome, metadata),
                    lambda: run_layer_association(microbiome, metabolome, metadata, group_column="Host_ID")):
            with pytest.raises(ValueError, match="merges several body sites"):
                run()

    def test_mefisto_says_why_nothing_is_shared(self):
        from app.services.mefisto import _mefisto_python_fallback

        microbiome, metabolome, metadata = _merged_tables()
        meta = pd.concat([metadata, pd.DataFrame({"Site": "plasma"}, index=metabolome.columns)])
        blocks = {"microbiome": microbiome.T, "metabolome": metabolome.T}
        with pytest.raises(ValueError, match=r"no sample is shared by every omics block -- The first table merges several body sites"):
            _mefisto_python_fallback(blocks, meta, time_column="t", subject_column="Host_ID")
        other = metabolome.set_axis([f"P{i}" for i in range(metabolome.shape[1])], axis=1)
        with pytest.raises(ValueError, match="pair them with link_by"):
            _mefisto_python_fallback({"microbiome": microbiome.T, "metabolome": other.T}, meta,
                                     time_column="t", subject_column="Host_ID")

    def test_an_empty_screen_on_a_merged_table_names_the_dilution(self):
        from app.services.dysbiosis_index import run_dysbiosis_index

        table, meta = _two_group_table(seed=3, signal=False)
        merged = pd.concat([table.add_suffix("_gut"), table.add_suffix("_nasal")], axis=1)
        merged_meta = pd.concat([meta.set_axis([f"{i}_gut" for i in meta.index]),
                                 meta.set_axis([f"{i}_nasal" for i in meta.index])])
        with pytest.raises(ValueError, match=r"screen found increased=\d+, depleted=\d+ features.*This table merges body sites.*_gut, _nasal"):
            run_dysbiosis_index(merged, merged_meta, group_column="grp")
        with pytest.raises(ValueError) as excinfo:
            run_dysbiosis_index(table, meta, group_column="grp")
        assert "merges body sites" not in str(excinfo.value)

    def test_a_screen_that_passes_on_a_merged_table_carries_a_warning(self):
        from app.services.dysbiosis_index import run_dysbiosis_index

        table, meta = _two_group_table()
        merged = pd.concat([table.add_suffix("_gut"), table.add_suffix("_nasal")], axis=1)
        merged_meta = pd.concat([meta.set_axis([f"{i}_gut" for i in meta.index]),
                                 meta.set_axis([f"{i}_nasal" for i in meta.index])])
        statistics = run_dysbiosis_index(merged, merged_meta, group_column="grp")["statistics"]
        assert statistics["n_increased"] >= 1 and statistics["n_depleted"] >= 1
        assert "merges body sites" in statistics["warning"]
        assert "warning" not in run_dysbiosis_index(table, meta, group_column="grp")["statistics"]

    def test_a_missing_group_label_is_left_out_not_made_a_group(self):
        from app.services.dysbiosis_index import run_dysbiosis_index

        table, meta = _two_group_table()
        meta.loc["S00", "grp"] = np.nan
        statistics = run_dysbiosis_index(table, meta, group_column="grp")["statistics"]
        assert statistics["n_without_group_label"] == 1
        assert statistics["n_case"] + statistics["n_reference"] == 15
        assert "n_without_group_label" not in run_dysbiosis_index(table, meta.dropna(), group_column="grp")["statistics"]


def _refusal_text(call):
    """What a service said when it could not run: the exception, or its 'error' entry."""
    try:
        out = call()
    except ValueError as e:
        return str(e)
    return str(out.get("error", "")) if isinstance(out, dict) else ""


class TestEveryTwoLayerModuleNamesTheLayout:
    def test_rgcca_says_what_the_blocks_hold(self):
        from app.services.rgcca import run_rgcca

        microbiome, metabolome, _ = _merged_tables(n_visits=12)
        text = _refusal_text(lambda: run_rgcca(blocks={"microbiome": microbiome.T, "metabolome": metabolome.T}))
        assert "rgcca: no sample is shared by every block -- The first table merges several body sites" in text
        other = metabolome.set_axis([f"P{i}" for i in range(metabolome.shape[1])], axis=1)
        text = _refusal_text(lambda: run_rgcca(blocks={"microbiome": microbiome.T, "metabolome": other.T}))
        assert "pair them with link_by" in text and "merges several body sites" not in text

    def test_the_paired_test_explains_its_replicates(self):
        from app.services.paired_differential_test import run_paired_differential_test

        microbiome, _, metadata = _merged_tables(n_visits=12)
        text = _refusal_text(lambda: run_paired_differential_test(
            microbiome, metadata, group_column="Site", subject_column="Host_ID"))
        assert "more than one sample at the same level" in text
        assert "This table merges body sites" in text and "_gut, _nasal" in text
