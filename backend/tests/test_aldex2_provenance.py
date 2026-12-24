"""The ALDEx2 analysis says what it is: the in-house ALDEx2-style CLR test.

The analysis-page route resolved its provenance through ``engine_for('aldex2')``,
which looks for the R package and -- on an image that holds it -- stamped
``engine: R::ALDEx2``, ``is_approximation: False`` on a result that Python
computed. Nothing in the repository calls ``ALDEx2::aldex`` from that route; the
README went further and described "Dirichlet-sampling differential testing (R)".

The same module added ALDEx2's pseudocount (0.5) to relative-abundance tables:
every feature of a sample then sits near 0.5, and the CLR differences between
groups shrink to a few thousandths, so "0 significant features" came out
however small the p-values were.

And it silently swapped the test. The route ignored ``comparisons``; a column
with three levels (IR / IS / Unknown) went to Kruskal-Wallis while the page
offered "Welch t-test"; the sign of an effect followed the metadata row order;
and every non-significant feature with a positive effect was labelled "up".
"""
import io

import numpy as np
import pandas as pd
import pytest

from app.services.aldex2 import ENGINE, _pseudocount_for, run_aldex2


def _proportions(n_per_group=12, n_features=15, seed=0):
    """Samples x features of relative abundance; g01 is 60-fold higher in group b."""
    rng = np.random.default_rng(seed)
    values = rng.random((2 * n_per_group, n_features)) ** 3
    values[0, 0] = 0.0
    values[:, 1] *= np.repeat([1.0, 60.0], n_per_group)
    values = values / values.sum(axis=1, keepdims=True)
    frame = pd.DataFrame(values, index=[f"S{i:02d}" for i in range(values.shape[0])],
                         columns=[f"g{j:02d}" for j in range(n_features)])
    meta = pd.DataFrame({"grp": ["a"] * n_per_group + ["b"] * n_per_group}, index=frame.index)
    return frame, meta


def _row(result, feature):
    return result["results_table"].set_index("feature").loc[feature]


class TestProvenance:
    def test_the_result_names_the_in_house_test(self):
        result = run_aldex2(*_proportions(), group_column="grp")
        for block in (result, result["statistics"]):
            assert block["engine"] == ENGINE == "python::aldex2-style"
            assert block["is_approximation"] is True
            assert "Monte-Carlo Dirichlet" in block["approximation_note"]
            assert "ALDEx2 output" in block["reporting_guidance"]
        assert "R::ALDEx2" not in str(result)

    def test_the_endpoint_no_longer_claims_the_r_package(self, client):
        frame, meta = _proportions()
        sid = client.post("/api/v1/sessions", json={"name": "aldex2 provenance"}).json()["id"]
        for name, ftype, content in (("table.tsv", "microbiome", frame.to_csv(sep="\t")),
                                     ("metadata.tsv", "metadata", meta.to_csv(sep="\t"))):
            resp = client.post(f"/api/v1/sessions/{sid}/upload", data={"file_type": ftype},
                               files={"file": (name, io.BytesIO(content.encode()), "application/octet-stream")})
            assert resp.status_code in (200, 201, 202), resp.text[:300]
        resp = client.post(f"/api/v1/sessions/{sid}/analyze/aldex2",
                           json={"group_column": "grp", "test_method": "welch"})
        assert resp.status_code == 200, resp.text[:300]
        result = resp.json()["result_data"]
        assert result["statistics"]["engine"] == "python::aldex2-style"
        assert result["is_approximation"] is True and "R::ALDEx2" not in str(result)


class TestPseudocount:
    def test_counts_keep_aldex2s_own_pseudocount(self):
        assert _pseudocount_for(np.array([[0, 3, 5], [7, 0, 2]]), None) == 0.5

    def test_proportions_get_half_their_smallest_nonzero_value(self):
        values = np.array([[0.0, 0.25, 0.75], [0.5, 0.5, 0.0]])
        assert _pseudocount_for(values, None) == pytest.approx(0.125)

    def test_an_explicit_value_is_used_as_given(self):
        assert _pseudocount_for(np.array([[0.1, 0.9]]), 0.5) == 0.5

    def test_the_value_used_is_reported(self):
        frame, meta = _proportions()
        result = run_aldex2(frame, meta, group_column="grp")
        assert result["statistics"]["pseudocount"] == pytest.approx(frame.values[frame.values > 0].min() / 2)

    def test_proportions_are_no_longer_swamped(self):
        frame, meta = _proportions()
        auto = _row(run_aldex2(frame, meta, group_column="grp"), "g01")
        swamped = _row(run_aldex2(frame, meta, group_column="grp", pseudocount=0.5), "g01")
        assert abs(auto["effect"]) > abs(swamped["effect"]) * 3
        assert abs(auto["effect"]) > 1.0  # a 60-fold difference is visible on the log-ratio scale


def _three_levels():
    """The proportions table with a third group: 24 a, 6 c, 30 b (g01 is 60-fold higher in b)."""
    frame, meta = _proportions(n_per_group=30)
    meta.loc[meta.index[:6], "grp"] = "c"
    return frame, meta


class TestContrast:
    """Three levels in the column: the test named is the test run, between the
    two groups named. The route used to drop `comparisons` and run
    Kruskal-Wallis across all three groups while the page said "Welch t-test"."""

    def test_a_named_pair_gets_the_test_asked_for(self):
        result = run_aldex2(*_three_levels(), group_column="grp", comparisons=["a", "b"])
        stats_ = result["statistics"]
        assert stats_["test_method"] == "welch" and stats_["test_note"] is None
        assert (stats_["reference_group"], stats_["test_group"]) == ("a", "b")
        assert stats_["n_per_group"] == {"b": 30, "a": 24}  # group c is not in the test
        assert "b vs a" in result["plot_data"]["layout"]["title"]  # test group first
        assert _row(result, "g01")["effect"] > 1.0  # 60-fold higher in b, the test group

    def test_the_order_of_the_pair_fixes_the_direction(self):
        frame, meta = _three_levels()
        forward = _row(run_aldex2(frame, meta, group_column="grp", comparisons=["a", "b"]), "g01")["effect"]
        backward = _row(run_aldex2(frame, meta, group_column="grp", comparisons=["b", "a"]), "g01")["effect"]
        assert forward > 1.0 and backward < -1.0

    def test_mann_whitney_is_reached_on_three_levels_too(self):
        result = run_aldex2(*_three_levels(), group_column="grp", test_method="mannwhitney", comparisons=["a", "b"])
        assert result["statistics"]["test_method"] == "mannwhitney"

    def test_a_label_that_is_not_a_level_refuses(self):
        with pytest.raises(ValueError, match="Group 'zzz' is not present"):
            run_aldex2(*_three_levels(), group_column="grp", comparisons=["a", "zzz"])

    def test_one_label_refuses_and_says_what_is_missing(self):
        with pytest.raises(ValueError, match="Only one group \\('a'\\) was selected"):
            run_aldex2(*_three_levels(), group_column="grp", comparisons=["a"])
        with pytest.raises(ValueError, match="Only one group"):
            run_aldex2(*_three_levels(), group_column="grp", comparisons="a")  # a bare string

    def test_without_a_pair_three_groups_get_kruskal_wallis_and_say_so(self):
        stats_ = run_aldex2(*_three_levels(), group_column="grp")["statistics"]
        assert stats_["test_method"] == "kruskal"
        assert stats_["reference_group"] is None and stats_["test_group"] is None
        note = stats_["test_note"]
        assert "'grp' holds 3 groups (a, b, c)" in note and "Kruskal-Wallis" in note
        assert 'comparisons = ["a", "b"]' in note

    def test_kruskal_wallis_asked_for_needs_no_note(self):
        stats_ = run_aldex2(*_three_levels(), group_column="grp", test_method="kruskal")["statistics"]
        assert stats_["test_method"] == "kruskal" and stats_["test_note"] is None

    def test_the_effect_sign_does_not_depend_on_the_row_order(self):
        frame, meta = _proportions()
        forward = _row(run_aldex2(frame, meta, group_column="grp"), "g01")["effect"]
        flipped = _row(run_aldex2(frame, meta.iloc[::-1], group_column="grp"), "g01")["effect"]
        assert forward == pytest.approx(flipped)
        stats_ = run_aldex2(frame, meta, group_column="grp")["statistics"]
        assert (stats_["reference_group"], stats_["test_group"]) == ("a", "b") and forward > 0

    def test_only_significant_features_are_labelled_up(self):
        result = run_aldex2(*_three_levels(), group_column="grp", comparisons=["a", "b"])
        spec = result["plot_spec"]["volcano"]
        for label, significant in zip(spec["group_labels"], spec["significant"]):
            assert (label == "ns") != significant
        assert spec["group_labels"][1] == "up_b"  # g01: significant, higher in b

    def test_the_endpoint_passes_the_pair_through(self, client):
        frame, meta = _three_levels()
        sid = client.post("/api/v1/sessions", json={"name": "aldex2 contrast"}).json()["id"]
        for name, ftype, content in (("table.tsv", "microbiome", frame.to_csv(sep="\t")),
                                     ("metadata.tsv", "metadata", meta.to_csv(sep="\t"))):
            resp = client.post(f"/api/v1/sessions/{sid}/upload", data={"file_type": ftype},
                               files={"file": (name, io.BytesIO(content.encode()), "application/octet-stream")})
            assert resp.status_code in (200, 201, 202), resp.text[:300]
        path = f"/api/v1/sessions/{sid}/analyze/aldex2"
        body = {"group_column": "grp", "test_method": "welch"}
        stats_ = client.post(path, json=body).json()["result_data"]["statistics"]
        assert stats_["test_method"] == "kruskal" and "holds 3 groups" in stats_["test_note"]
        stats_ = client.post(path, json={**body, "comparisons": ["a", "b"]}).json()["result_data"]["statistics"]
        assert stats_["test_method"] == "welch" and stats_["test_note"] is None
        assert (stats_["reference_group"], stats_["test_group"]) == ("a", "b")

    def test_the_agent_module_takes_either_spelling(self):
        from app.agent.executor import _get_module_function

        frame, meta = _three_levels()
        table = frame.T  # the executor hands modules features x samples
        run = _get_module_function("aldex2")
        by_list = run(table, meta, group_column="grp", comparisons=["a", "b"])
        by_names = run(table, meta, group_column="grp", reference_group="a", case_group="b")
        for result in (by_list, by_names):
            assert result["statistics"]["test_method"] == "welch"
            assert (result["statistics"]["reference_group"], result["statistics"]["test_group"]) == ("a", "b")
