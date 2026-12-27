"""Fixes from the second pass over the sample data (2026-12-21): results that
looked fine and were not.

Found by driving the analysis pages the way the interface does, on the demo
datasets, and by the 80-module matrix:

* "UniFrac" and "Aitchison" distances offered by the Microbiome page were
  Bray-Curtis numbers under the requested name (the engine fell back to
  Bray-Curtis for any metric it did not know);
* the agent's ``unifrac`` module ran on a tree simulated from taxon names
  while the HTTP endpoint refused the same thing;
* the differential worker ran the Python stand-in for LEfSe / MaAsLin3
  silently while the route demanded an opt-in;
* the multi-site page's hard-coded reference sites (Oral/Gut/...) made the
  marker module report "0 significant" for a reference that matches nothing;
* ComBat-seq truncated a relative-abundance table to integers (all zero) and
  the Python stand-in then crashed;
* four merged metabolome tables kept duplicated feature ids, which crashed
  the mediation and cross-site network modules;
* "Subject column 'None' not found in metadata." for plans that omit the
  parameter.
"""
import asyncio
import io
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from scipy.spatial.distance import pdist

from app.agent.executor import WorkflowExecutor, _cap_wide_tables, _feature_cap_note
from app.agent.planner import ExecutionPlan, PlanStep
from app.services.analysis_engine import AnalysisEngine
from app.services.batch_correction import _python_combat_fallback, run_batch_correction
from app.services.cross_site_omics import cross_site_correlation_network
from app.services.dysbiosis_index import run_dysbiosis_index
from app.services.dmi import run_dmi
from app.services.mediation_analysis import run_bidirectional_mediation
from app.services.opls_da import run_opls_da
from app.services.paired_differential_test import run_paired_differential_test
from app.services.power_analysis import run_power_analysis
from app.services.multisite_analysis import (
    _require_sites, _sample_distances, run_multisite_markers, run_multisite_permanova,
    run_multisite_temporal,
)


def _table(n_feat=12, n_samp=16, seed=0, scale="counts"):
    rng = np.random.default_rng(seed)
    X = rng.poisson(30, (n_feat, n_samp)).astype(float)
    if scale == "relative":
        X = X / X.sum(axis=0, keepdims=True)
    return pd.DataFrame(X, index=[f"g{i}" for i in range(n_feat)],
                        columns=[f"S{i}" for i in range(n_samp)])


def _meta(n_samp=16, seed=0):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({
        "batch": ["b0"] * (n_samp // 2) + ["b1"] * (n_samp - n_samp // 2),
        "group": ["A", "B"] * (n_samp // 2),
        "subject": [f"p{i % (n_samp // 2)}" for i in range(n_samp)],
    }, index=[f"S{i}" for i in range(n_samp)])


def _result(module, tables, params=None):
    executor = WorkflowExecutor(session_id="fixes")
    executor.set_session_data(*tables)
    plan = ExecutionPlan(query="fixes", steps=[
        PlanStep(id="s1", module=module, params=dict(params or {}), depends_on=[])])

    async def _collect():
        return [ev async for ev in executor.execute(plan)]

    events = asyncio.run(_collect())
    return [(ev.event_type, str((ev.payload or {}).get("error", ""))) for ev in events
            if ev.step_id == "s1" and ev.event_type != "step_start"]


# ──────────────────────────────────────────────────────────────────────────────
# distance metrics
# ──────────────────────────────────────────────────────────────────────────────

class TestDistanceMetrics:
    @pytest.mark.parametrize("metric", ["unifrac", "UniFrac", "weighted_unifrac",
                                        "unweighted_unifrac", "weighted unifrac"])
    def test_tree_distances_are_refused_not_replaced_by_bray_curtis(self, metric):
        with pytest.raises(ValueError, match="phylogenetic tree"):
            AnalysisEngine().beta_diversity(_table(), metric)

    def test_an_unknown_metric_is_refused(self):
        with pytest.raises(ValueError, match="unknown distance metric 'cosine'"):
            AnalysisEngine().beta_diversity(_table(), "cosine")

    def test_aitchison_is_euclidean_on_clr_coordinates(self):
        X = _table(seed=1) + 1.0                       # strictly positive
        engine = AnalysisEngine()
        P = (X / X.sum(axis=0)).T                      # samples x features
        clr = np.log(P.values) - np.log(P.values).mean(axis=1, keepdims=True)
        expected = pdist(clr, metric="euclidean")
        got = engine.beta_diversity(X, "aitchison").to_numpy()
        np.testing.assert_allclose(got[np.triu_indices(16, 1)], expected)

    def test_aitchison_survives_zeros_and_an_empty_sample(self):
        X = _table(seed=2)
        X.iloc[0, 0] = 0
        X.iloc[:, 3] = 0                               # a sample with no signal
        out = AnalysisEngine().beta_diversity(X, "aitchison")
        assert out.shape == (16, 16)
        assert np.isfinite(out.to_numpy()).all()
        assert not np.allclose(out.to_numpy(), AnalysisEngine().beta_diversity(X, "braycurtis").to_numpy())

    def test_aitchison_is_refused_on_negative_values(self):
        X = _table(seed=5)
        X.iloc[0, 0] = -3.0
        with pytest.raises(ValueError, match="non-negative"):
            AnalysisEngine().beta_diversity(X, "aitchison")

    def test_spelled_out_names_still_work(self):
        assert AnalysisEngine().beta_diversity(_table(), "Bray-Curtis").shape == (16, 16)
        assert AnalysisEngine().beta_diversity(_table(), "bray_curtis").shape == (16, 16)


class TestDistanceMetricsOverHTTP:
    def test_pcoa_with_unifrac_is_a_400_with_the_reason(self, client, uploaded_session):
        resp = client.post(f"/api/v1/sessions/{uploaded_session}/analyze/pcoa",
                           json={"parameters": {"metric": "unifrac"}, "group_column": "Treatment"})
        assert resp.status_code == 400, resp.text
        assert "phylogenetic tree" in resp.json()["detail"]

    def test_pcoa_with_aitchison_computes_aitchison(self, client, uploaded_session):
        resp = client.post(f"/api/v1/sessions/{uploaded_session}/analyze/pcoa",
                           json={"parameters": {"metric": "aitchison"}, "group_column": "Treatment"})
        assert resp.status_code == 201, resp.text
        assert resp.json()["result_data"]["metric"] == "aitchison"

    def test_permanova_with_unifrac_is_a_400(self, client, uploaded_session):
        resp = client.post(f"/api/v1/sessions/{uploaded_session}/analyze/permanova",
                           json={"parameters": {"metric": "weighted_unifrac", "n_permutations": 99},
                                 "group_column": "Treatment"})
        assert resp.status_code == 400, resp.text


# ──────────────────────────────────────────────────────────────────────────────
# the agent's unifrac module
# ──────────────────────────────────────────────────────────────────────────────

class TestUnifracModule:
    def test_refused_unless_demo_mode(self):
        events = _result("unifrac", (_table(), None, _meta()))
        assert [k for k, _ in events] == ["step_error"], events
        assert "not available as a phylogenetic distance" in events[0][1]
        assert "braycurtis" in events[0][1]

    def test_demo_mode_runs_and_still_discloses_the_simulated_tree(self):
        executor = WorkflowExecutor(session_id="demo-unifrac")
        executor.set_session_data(_table(), None, _meta())
        plan = ExecutionPlan(query="demo", steps=[PlanStep(
            id="s1", module="unifrac", params={"demo_mode": True, "n_permutations": 19}, depends_on=[])])
        asyncio.run(_collect(executor, plan))
        result = executor.state["s1"]
        assert not result.get("error"), result.get("error")
        assert "simulated" in result["tree_provenance"].lower()


async def _collect(executor, plan):
    return [ev async for ev in executor.execute(plan)]


# ──────────────────────────────────────────────────────────────────────────────
# LEfSe / MaAsLin3: opt-in everywhere
# ──────────────────────────────────────────────────────────────────────────────

class TestApproximationOptIn:
    def test_the_worker_refuses_lefse_without_opt_in(self):
        from app.tasks.analysis_tasks import _refuse_unacknowledged_approximation as guard
        with pytest.raises(ValueError, match="LEfSe itself is not implemented"):
            guard("lefse", None)
        guard("lefse", {"allow_approximation": True})          # opted in: runs
        guard("wilcoxon", None)                                 # not an approximation

    def test_the_worker_refuses_maaslin3_without_opt_in(self):
        from app.tasks.analysis_tasks import _refuse_unacknowledged_approximation as guard
        from app.services.r_analysis import rpackage_available
        if rpackage_available("maaslin3"):
            pytest.skip("the real R package is installed here")
        with pytest.raises(ValueError, match="requires the R package 'maaslin3'"):
            guard("MaAsLin3", {})
        guard("maaslin3", {"allow_approximation": True})

    def test_the_lefse_refusal_does_not_send_anyone_to_install_a_package(self):
        from app.services.r_analysis import ApproximationRefused, engine_for
        with pytest.raises(ApproximationRefused) as e:
            engine_for("lefse", False)
        message = str(e.value)
        assert "Install" not in message and "'None'" not in message
        assert "allow_approximation" in message

    def test_differential_route_refuses_lefse(self, client, uploaded_session):
        resp = client.post(f"/api/v1/sessions/{uploaded_session}/analyze/differential",
                           json={"group_column": "Treatment",
                                 "parameters": {"test_method": "lefse", "lda_threshold": 2.0}})
        assert resp.status_code == 400, resp.text
        assert "allow_approximation" in resp.json()["detail"]

    @pytest.mark.parametrize("method", ["kruskal", "ANOVA", "no_such_method", "welch"])
    def test_differential_route_refuses_a_test_it_does_not_have(self, client, uploaded_session, method):
        """The engine's last branch ran Mann-Whitney for any name it did not
        know and returned the result labelled with that name."""
        resp = client.post(f"/api/v1/sessions/{uploaded_session}/analyze/differential",
                           json={"group_column": "Treatment", "parameters": {"test_method": method}})
        assert resp.status_code == 400, resp.text
        detail = resp.json()["detail"]
        assert method in detail
        assert "wilcoxon" in detail and "comparisons" in detail

    @pytest.mark.parametrize("method", ["Wilcoxon", "WILCOXON", " mannwhitney ", "T-test"])
    def test_differential_route_reads_known_test_names_in_any_case(self, client, uploaded_session, method):
        resp = client.post(f"/api/v1/sessions/{uploaded_session}/analyze/differential",
                           json={"group_column": "Treatment", "parameters": {"test_method": method}})
        assert resp.status_code == 201, resp.text
        assert resp.json()["result_data"]["group2"]

    def test_differential_engine_refuses_an_unknown_test_itself(self):
        """Callers that bypass the route (the worker, the generic analysis
        runner) get the same refusal from the engine."""
        from app.services.analysis_engine import run_differential_analysis

        rng = np.random.default_rng(0)
        samples = [f"S{i}" for i in range(12)]
        table = pd.DataFrame(rng.poisson(50, (8, 12)), index=[f"f{i}" for i in range(8)], columns=samples)
        meta = pd.DataFrame({"group": ["a"] * 6 + ["b"] * 6}, index=samples)

        refused = run_differential_analysis(table, meta, {"group_column": "group", "test_method": "kruskal"})
        assert "kruskal" in refused["error"]
        assert "Mann-Whitney" in refused["error"]

        for name in ("Wilcoxon", "MANNWHITNEY", "t-test", "TTest"):
            ok = run_differential_analysis(table, meta, {"group_column": "group", "test_method": name})
            assert "error" not in ok, (name, ok)
            assert len(ok["all_features"]) == 8

    def test_generic_analysis_endpoint_names_the_job_types_it_queues(self, client, uploaded_session):
        """`analysis_type` is informational on /analyze/* but is the job type
        here: a missing or unknown one crashed on a NOT NULL constraint (500)."""
        url = f"/api/v1/sessions/{uploaded_session}/analysis"

        missing = client.post(url, json={"group_column": "Treatment"})
        assert missing.status_code == 422, missing.text

        unknown = client.post(url, json={"analysis_type": "no_such_job", "group_column": "Treatment"})
        assert unknown.status_code == 422, unknown.text
        assert "alpha" in unknown.json()["detail"]

        ok = client.post(url, json={"analysis_type": "alpha", "group_column": "Treatment"})
        assert ok.status_code == 201, ok.text
        assert ok.json()["job_type"] == "alpha"

    def test_lefse_route_refuses_without_and_labels_with_opt_in(self, client, uploaded_session):
        url = f"/api/v1/sessions/{uploaded_session}/analyze/lefse"
        refused = client.post(url, json={"group_column": "Treatment",
                                         "parameters": {"lda_threshold": 2.0}})
        assert refused.status_code == 400, refused.text
        accepted = client.post(url, json={"group_column": "Treatment",
                                          "parameters": {"lda_threshold": 2.0,
                                                         "allow_approximation": True}})
        assert accepted.status_code == 201, accepted.text
        data = accepted.json()["result_data"]
        assert data["is_approximation"] is True
        assert data["engine"].startswith("python")


# ──────────────────────────────────────────────────────────────────────────────
# multi-site services
# ──────────────────────────────────────────────────────────────────────────────

def _two_site(n_per=12, seed=3):
    """samples x features table and metadata for two unpaired sites."""
    rng = np.random.default_rng(seed)
    samples = [f"{s}_{i}" for s in ("Oral", "Gut") for i in range(n_per)]
    X = rng.poisson(40, (2 * n_per, 10)).astype(float)
    df = pd.DataFrame(X, index=samples, columns=[f"f{i}" for i in range(10)])
    meta = pd.DataFrame({"site": ["Oral"] * n_per + ["Gut"] * n_per,
                         "subject": samples}, index=samples)
    return df, meta


class TestMultisiteValidation:
    def test_a_single_site_column_is_refused(self):
        df, meta = _two_site()
        meta["site"] = "Oral"
        with pytest.raises(ValueError, match="does not separate sites"):
            _require_sites(meta, "site")
        with pytest.raises(ValueError, match="does not separate sites"):
            run_multisite_permanova(df, meta, site_column="site")
        assert run_multisite_permanova(*_two_site(), site_column="site")["statistics"]["site"]["n_groups"] == 2

    def test_an_unknown_reference_site_is_refused_not_zero_markers(self):
        df, meta = _two_site()
        with pytest.raises(ValueError, match="reference_site 'Skin' is not a site"):
            run_multisite_markers(df, meta, site_column="site", reference_site="Skin")
        out = run_multisite_markers(df, meta, site_column="site", reference_site="Oral")
        assert out["reference_site"] == "Oral" and "Gut" in out["site_results"]

    def test_temporal_needs_timepoints_and_repeated_subjects(self):
        df, meta = _two_site()
        meta["time"] = "T1"
        with pytest.raises(ValueError, match="single timepoint"):
            run_multisite_temporal(df, meta, time_column="time", subject_column="subject")
        meta["time"] = ["T1"] * 12 + ["T2"] * 12            # each "subject" at one time
        with pytest.raises(ValueError, match="no longitudinal structure"):
            run_multisite_temporal(df, meta, time_column="time", subject_column="subject")
        meta["subject"] = [f"p{i % 6}" for i in range(24)]   # 6 subjects x 2 timepoints x 2 sites
        out = run_multisite_temporal(df, meta, time_column="time", subject_column="subject")
        assert out["n_timepoints"] == 2 and out["n_samples"] == 24
        # the PERMANOVA by time used to vanish into an unimported name and a silent except
        assert set(out["permanova_time"]) == {"F", "p"}

    def test_aitchison_distance_is_available(self):
        df, _ = _two_site()
        from scipy.spatial.distance import squareform
        a = squareform(_sample_distances(df, "aitchison"))
        assert a.shape == (24, 24) and np.isfinite(a).all()
        assert not np.allclose(a, squareform(_sample_distances(df, "braycurtis")))


# ──────────────────────────────────────────────────────────────────────────────
# batch correction on relative abundances
# ──────────────────────────────────────────────────────────────────────────────

class TestBatchCorrection:
    def test_combat_seq_is_refused_on_relative_abundances(self):
        with pytest.raises(ValueError, match="relative abundances") as e:
            run_batch_correction(_table(scale="relative"), _meta(), "batch", method="combat_seq")
        assert "method='combat'" in str(e.value)

    def test_combat_seq_still_runs_on_counts(self):
        out = run_batch_correction(_table(), _meta(), "batch", method="combat_seq")
        assert out["corrected_matrix"].shape == (12, 16)
        assert "combat_seq" in out["combat_params"]["engine"].lower()

    def test_the_python_stand_in_no_longer_crashes(self):
        out = _python_combat_fallback(_table(), _meta(), "batch")
        assert out.shape == (12, 16) and np.isfinite(out.to_numpy()).all()


# ──────────────────────────────────────────────────────────────────────────────
# duplicated feature names
# ──────────────────────────────────────────────────────────────────────────────

class TestDuplicatedFeatureNames:
    def test_merged_metabolome_tables_get_unique_names(self):
        from app.api.routes.analysis import merge_metabolome_tables
        a = pd.DataFrame([[1, 2], [3, 4]], index=["544", "900"], columns=["s1", "s2"])
        b = pd.DataFrame([[10, 20], [30, 40]], index=["544", "700"], columns=["s1", "s2"])
        merged = merge_metabolome_tables([("pos.csv", a), ("neg.csv", b)])
        assert merged.index.tolist() == ["544 [pos]", "900", "544 [neg]", "700"]
        alone = merge_metabolome_tables([("pos.csv", a)])
        assert alone.index.tolist() == ["544", "900"]

    def test_mediation_and_cross_site_network_refuse_duplicates_in_words(self):
        micro = _table(n_feat=6, n_samp=16)
        dup_met = _table(n_feat=5, n_samp=16, seed=9)
        dup_met.index = ["m0", "m1", "m1", "m2", "m3"]
        meta = _meta()
        meta["y"] = np.arange(16, dtype=float)
        with pytest.raises(ValueError, match="unique feature names.*metabolome table has 1 duplicated"):
            run_bidirectional_mediation(micro, dup_met, meta, outcome_column="y")
        sites = {"site": micro.T}
        with pytest.raises(ValueError, match="unique feature names"):
            cross_site_correlation_network(sites, dup_met.T)


# ──────────────────────────────────────────────────────────────────────────────
# messages that name the parameter and the available columns
# ──────────────────────────────────────────────────────────────────────────────

class TestMetaboliteClassEnrichment:
    def test_the_screened_metabolites_reach_the_enrichment(self):
        # the wrapper read a "group_results" key that marker discovery never
        # writes (it writes "comparisons"), so the module always answered
        # "no significant features" -- on the metabolome demo, where the same
        # test finds 28
        rng = np.random.default_rng(7)
        meta = _meta(n_samp=20)
        amino_acids = ("Alanine", "Glycine", "Leucine", "Valine", "Serine", "Arginine", "Asparagine",
                       "Aspartate", "Cysteine", "Glutamine", "Glutamate", "Histidine", "Isoleucine",
                       "Lysine", "Methionine", "Phenylalanine", "Proline", "Threonine", "Tryptophan",
                       "Tyrosine")
        names = [f"{a}_pos" for a in amino_acids] + [f"X{i}_neg" for i in range(25)]
        X = np.column_stack([rng.lognormal(3, 0.3, 45) for _ in range(20)])
        X[:5, (meta["group"] == "B").to_numpy()] *= 4.0
        metabolome = pd.DataFrame(X, index=names, columns=meta.index)
        executor = WorkflowExecutor(session_id="enrich")
        executor.set_session_data(None, metabolome, meta)
        plan = ExecutionPlan(query="enrich", steps=[PlanStep(
            id="s1", module="metabolite_class_enrichment",
            params={"group_column": "group", "reference_group": "A"}, depends_on=[])])
        events = asyncio.run(_collect(executor, plan))
        assert [ev.event_type for ev in events if ev.step_id == "s1" and ev.event_type != "step_start"] == ["step_complete"], \
            [(ev.event_type, (ev.payload or {}).get("error")) for ev in events if ev.step_id == "s1"]
        result = executor.state["s1"]
        assert result.get("status") != "no_significant_features", result
        amino = next(r for r in result["enrichment_table"] if r["class"] == "Amino acids")
        assert amino["significant_in_class"] == 5


class TestStrainAnalyzerMessage:
    def test_a_taxon_table_is_told_what_to_upload(self):
        events = _result("strain_analyzer", (_table(), None, _meta()))
        assert [k for k, _ in events] == ["step_error"], events
        assert "Strain2bScan strain table" in events[0][1] and "file type 'strain'" in events[0][1]


class TestColumnMessages:
    def test_dmi_without_a_subject_column(self):
        with pytest.raises(ValueError) as e:
            run_dmi(_table().T, _meta(), subject_column=None)
        message = str(e.value)
        assert "dmi needs a metadata column" in message and "no subject_column" in message
        assert "Metadata columns: batch, group, subject" in message

    def test_strain_routes_accept_group_column_and_say_what_is_missing(self):
        from app.api.routes.strain import _group_column
        meta = _meta()
        assert _group_column(SimpleNamespace(parameters={"group_column": "group"}), meta, "x") == "group"
        assert _group_column(SimpleNamespace(parameters={"group_var": "group"}), meta, "x") == "group"
        with pytest.raises(HTTPException) as e:
            _group_column(SimpleNamespace(parameters={"group_column": "Group"}), meta, "Strain test")
        assert e.value.status_code == 400
        assert "Strain test needs the metadata column" in e.value.detail
        assert "Available columns: batch, group, subject" in e.value.detail


# ──────────────────────────────────────────────────────────────────────────────
# a failed queued job must say why
# ──────────────────────────────────────────────────────────────────────────────

class TestFailedJobMessage:
    def test_the_workers_reason_reaches_the_status_endpoint(self, client, uploaded_session, db_session, monkeypatch):
        from app.api.routes import analysis as routes
        from app.models import AnalysisJob

        job = AnalysisJob(session_id=uploaded_session, job_type="differential", status="pending",
                          parameters={"celery_task_id": "abc"})
        db_session.add(job)
        db_session.commit()
        job_id = job.id

        monkeypatch.setattr(routes, "_get_celery_task_status",
                            lambda task_id: {"status": "failed", "error": "unknown distance metric 'unifrac'"})
        resp = client.get(f"/api/v1/sessions/{uploaded_session}/jobs/{job_id}/status")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "failed"
        assert resp.json()["message"] == "unknown distance metric 'unifrac'"


# ──────────────────────────────────────────────────────────────────────────────
# fixtures
# ──────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def uploaded_session(client, mock_session_id, sample_feature_table, sample_metadata):
    for ftype, frame, name in (("feature_table", sample_feature_table, "features.tsv"),
                               ("metadata", sample_metadata, "metadata.tsv")):
        buf = io.BytesIO()
        frame.to_csv(buf, sep="\t", index=True)
        buf.seek(0)
        up = client.post(f"/api/v1/sessions/{mock_session_id}/upload",
                         data={"file_type": ftype},
                         files={"file": (name, buf, "text/tab-separated-values")})
        assert up.status_code in (200, 201, 202), up.text
    return mock_session_id


# ──────────────────────────────────────────────────────────────────────────────
# wide tables: six modules whose running time outgrows the feature count
# ──────────────────────────────────────────────────────────────────────────────

def _wide(n_feat=420, n_samp=40, seed=5):
    rng = np.random.default_rng(seed)
    X = rng.poisson(30, (n_feat, n_samp)).astype(float)
    X[:50] = 0                    # never seen
    X[50:100] = 0
    X[50:100, :1] = 1000          # one sample only, the largest variance of all
    table = pd.DataFrame(X, index=[f"f{i}" for i in range(n_feat)],
                         columns=[f"S{i}" for i in range(n_samp)])
    return table, pd.DataFrame({"group": ["A", "B"] * (n_samp // 2)}, index=table.columns)


VARIANCE_RULE = "highest variance among features present in at least 5% of samples"


class TestWideTables:
    def test_the_cap_keeps_varied_common_features_and_records_what_it_did(self):
        table, _ = _wide()
        kwargs = {"df": table}
        records = _cap_wide_tables("songbird", kwargs)
        assert records == [{"table": "microbiome", "kept": 300, "of": 420, "rule": VARIANCE_RULE}]
        reduced = kwargs["df"]
        assert len(reduced) == 300
        assert all(int(i[1:]) >= 100 for i in reduced.index)   # neither absent nor rare
        assert list(reduced.index) == sorted(reduced.index, key=lambda i: int(i[1:]))

    def test_rare_features_do_not_fill_the_cap(self):
        table, _ = _wide()
        table.iloc[:150] = 0                    # only 270 features are ever seen
        kwargs = {"df": table}
        records = _cap_wide_tables("songbird", kwargs)
        assert records[0]["kept"] == 270
        assert all(int(i[1:]) >= 150 for i in kwargs["df"].index)

    def test_a_table_of_common_features_is_ranked_by_variance_alone(self):
        table, _ = _wide(n_feat=320)
        table.iloc[:100] = 30.0                  # everything is seen in every sample
        records = _cap_wide_tables("songbird", {"df": table})
        assert records == [{"table": "microbiome", "kept": 300, "of": 320, "rule": "highest variance"}]

    def test_both_layers_and_a_table_under_the_cap(self):
        mb, _ = _wide(n_feat=200)
        met, _ = _wide(n_feat=700, seed=9)
        kwargs = {"df": mb, "df2": met}
        records = _cap_wide_tables("sparse_cca", kwargs)
        assert [(r["table"], r["kept"], r["of"]) for r in records] == [("metabolome", 300, 700)]
        assert kwargs["df"] is mb

    def test_an_all_pairs_module_runs_a_small_pair_of_tables_whole(self):
        mb, _ = _wide(n_feat=45)
        met, _ = _wide(n_feat=1125, seed=9)      # the multi-omics demo: 50,625 pairs
        kwargs = {"df": mb, "df2": met}
        assert _cap_wide_tables("sparse_cca", kwargs) == []
        assert kwargs["df"] is mb and kwargs["df2"] is met

    def test_a_large_pair_is_reduced_to_the_budget(self):
        mb, _ = _wide(n_feat=5186, n_samp=30)
        met, _ = _wide(n_feat=4628, n_samp=30, seed=9)
        kwargs = {"df": mb, "df2": met}
        records = _cap_wide_tables("cross_site_network", kwargs)
        assert [(r["kept"], r["of"]) for r in records] == [(244, 5186), (244, 4628)]
        assert kwargs["df"].shape[0] * kwargs["df2"].shape[0] <= 60_000

    def test_the_smaller_table_is_kept_whole_when_that_suffices(self):
        mb, _ = _wide(n_feat=45)
        met, _ = _wide(n_feat=5000, seed=9)
        kwargs = {"df": mb, "df2": met}
        records = _cap_wide_tables("cross_omics_gbdt", kwargs)
        assert [(r["table"], r["kept"], r["of"]) for r in records] == [("metabolome", 300, 5000)]
        assert kwargs["df"] is mb

    def test_max_features_is_honoured_and_not_passed_to_the_module(self):
        table, _ = _wide()
        kwargs = {"df": table, "max_features": 25, "group_column": "group"}
        records = _cap_wide_tables("spiec_easi", kwargs)
        assert records[0]["kept"] == 25 and "max_features" not in kwargs
        assert _cap_wide_tables("alpha_diversity", {"df": table, "max_features": 5}) == []

    def test_a_module_outside_the_list_sees_the_whole_table(self):
        table, _ = _wide()
        kwargs = {"df": table}
        assert _cap_wide_tables("network_sparcc", kwargs) == []
        assert kwargs["df"] is table

    def test_the_result_says_what_was_left_out(self):
        note = _feature_cap_note([{"table": "microbiome", "kept": 60, "of": 5186, "rule": "highest variance"}],
                                 "spiec_easi")
        assert "spiec_easi ran on the 60 of 5186 microbiome features" in note
        assert "params.max_features" in note

    def test_the_module_sees_the_reduced_table_and_the_result_carries_the_record(self, monkeypatch):
        seen = {}

        def fake(module):
            def run(df, metadata_df, **kw):
                seen["shape"] = df.shape
                return {"rankings": None}
            return run

        monkeypatch.setattr("app.agent.executor._get_module_function", fake)
        mb, meta = _wide()
        executor = WorkflowExecutor(session_id="wide")
        executor.set_session_data(mb, None, meta)
        plan = ExecutionPlan(query="wide", steps=[PlanStep(
            id="s1", module="songbird", params={"group_column": "group", "max_features": 120}, depends_on=[])])
        asyncio.run(_collect(executor, plan))
        result = executor.state["s1"]
        assert not result.get("error"), result.get("error")
        assert seen["shape"] == (120, 40)
        assert result["feature_selection"][0]["kept"] == 120
        assert any("songbird ran on the 120 of 420" in w for w in result["warnings"])

    def test_songbird_finishes_on_a_wide_table(self):
        mb, meta = _wide()
        executor = WorkflowExecutor(session_id="wide-songbird")
        executor.set_session_data(mb, None, meta)
        plan = ExecutionPlan(query="wide", steps=[PlanStep(
            id="s1", module="songbird", params={"group_column": "group"}, depends_on=[])])
        asyncio.run(_collect(executor, plan))
        result = executor.state["s1"]
        assert not result.get("error"), result.get("error")
        assert result["feature_selection"] == [
            {"table": "microbiome", "kept": 300, "of": 420, "rule": VARIANCE_RULE}]


# ──────────────────────────────────────────────────────────────────────────────
# a named case / reference pair on a column with more than two levels
# ──────────────────────────────────────────────────────────────────────────────

def _three_levels(n_per=12, seed=7):
    rng = np.random.default_rng(seed)
    samples = [f"S{i}" for i in range(3 * n_per)]
    X = rng.normal(100, 10, (20, 3 * n_per))
    X[:4, 2 * n_per:] += 40            # the "severe" samples stand out, both ways
    X[4:8, 2 * n_per:] -= 25
    table = pd.DataFrame(X, index=[f"m{i}" for i in range(20)], columns=samples)
    meta = pd.DataFrame(
        {"grade": ["mild"] * n_per + ["moderate"] * n_per + ["severe"] * n_per}, index=samples)
    return table, meta


class TestNamedPairOnAMultiLevelColumn:
    def test_dysbiosis_index_compares_the_two_named_grades(self):
        table, meta = _three_levels()
        out = run_dysbiosis_index(table, meta, "grade", case_group="severe", reference_group="mild")
        assert len(out["index_table"]) == 24
        assert set(out["index_table"]["grade"]) == {"mild", "severe"}
        assert out["statistics"]["case_group"] == "severe"

    def test_dysbiosis_index_still_asks_for_a_pair_when_none_is_named(self):
        table, meta = _three_levels()
        with pytest.raises(ValueError, match="pass case_group and reference_group"):
            run_dysbiosis_index(table, meta, "grade")

    def test_opls_da_compares_the_two_named_grades(self):
        table, meta = _three_levels()
        out = run_opls_da(table.T, meta, "grade", case_group="severe", reference_group="mild",
                          cv_folds=3, n_permutations=5)
        stats = out["statistics"]
        assert (stats["case_group"], stats["reference_group"]) == ("severe", "mild")
        assert stats["n_case"] == stats["n_reference"] == 12

    def test_power_analysis_takes_the_pilot_effect_from_the_two_named_grades(self):
        table, meta = _three_levels()
        pilot = table.T.copy()
        pilot["grade"] = meta["grade"]
        out = run_power_analysis(pilot_df=pilot, pilot_target_column="m0", pilot_group_column="grade",
                                 pilot_groups=["severe", "mild"])
        # severe differs from mild by 4 pooled SD; mild vs the middle grade would give ~0
        assert out["statistics"]["effect_size_cohens_d"] > 2

    def test_paired_test_without_a_subject_column_says_so(self):
        table, meta = _three_levels()
        meta["visit"] = ["v0", "v1"] * 18
        with pytest.raises(ValueError, match=r"no subject_column was given \(pass it as 'subject_column'\)\. "
                                             r"Metadata columns: grade, visit"):
            run_paired_differential_test(table.T, meta, "visit", subject_column=None)


class TestCausalEffectOutcome:
    def test_a_categorical_outcome_is_named_not_counted_as_missing(self):
        from app.services.causal_effect import run_causal_effect
        rng = np.random.default_rng(0)
        meta = pd.DataFrame({"Plaque": ["High", "Low"] * 15, "Bleeding": ["Yes", "No"] * 15,
                             "Age": rng.normal(50, 10, 30)}, index=[f"S{i}" for i in range(30)])
        with pytest.raises(ValueError, match=r"outcome_column 'Bleeding' is not numeric .*numeric metadata columns: Age\)"):
            run_causal_effect(meta, treatment_column="Plaque", outcome_column="Bleeding")

    def test_power_analysis_says_the_pilot_target_is_not_numeric(self):
        rng = np.random.default_rng(0)
        meta = pd.DataFrame({"Plaque": ["High", "Low"] * 15, "Bleeding": ["Yes", "No"] * 15,
                             "Age": rng.normal(50, 10, 30)}, index=[f"S{i}" for i in range(30)])
        with pytest.raises(ValueError, match=r"pilot target column 'Bleeding' is not numeric \(values such as Yes, No\).*"
                                             r"numeric metadata columns: Age\)"):
            run_power_analysis(pilot_df=meta, pilot_target_column="Bleeding", pilot_group_column="Plaque")
