"""Paper2Agent regression: raw LLM plans from four landmark multi-omics
papers must keep executing on a Huang-style dataset.

Fixtures under fixtures/paper_plans/ are the LLM-produced plans of
/agent/plan-from-paper for:

- huang2021_mbio.json        Huang et al. 2021 mBio (the sample-data paper)
- lloydprice2019_ibd.json    Lloyd-Price et al. 2019 Nature (IBDMDB)
- zhou2019_prediabetes.json  Zhou et al. 2019 Nature (prediabetes)
- shibl2025_oral_obesity.json  Shibl et al. 2025 bioRxiv (oral microbiome-
                             metabolome obesity study)

Their parameters deliberately speak each paper's vocabulary (``distance``,
``reference``, ``timepoint``, ``diagnosis``, ``insulin_resistance``,
``obesity``), so any regression in the executor's parameter normalization
layer (alias mapping, column snapping, reference-level defaulting,
data-layer routing, session-table orientation) fails here.

LLM calls are not made; the plans are replayed verbatim. Execution is real.
"""
import asyncio
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.agent.executor import WorkflowExecutor
from app.agent.planner import ExecutionPlan, PlanStep

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "paper_plans"


def _load_plan(name: str) -> ExecutionPlan:
    data = json.loads((FIXTURE_DIR / f"{name}.json").read_text())
    steps = [
        PlanStep(
            id=s["id"],
            module=s["module"],
            params=s.get("params") or {},
            depends_on=s.get("depends_on") or [],
            description=s.get("description") or "",
        )
        for s in data["steps"]
    ]
    return ExecutionPlan(query=data["paper"], steps=steps, estimated_time="")


@pytest.fixture
def huang_like_data():
    """Synthetic data with the Huang 2021 metadata column names, so the paper
    plans' columns (timepoint/bleeding/subject/diagnosis) have snapping
    targets: Timepoint(DAY0/DAY14), Bleeding, Host_ID, Group(High/Low_bleeder).
    """
    rng = np.random.default_rng(42)
    samples = [f"S{i}" for i in range(24)]
    microbiome_df = pd.DataFrame(
        rng.poisson(10, (40, 24)).astype(float),
        index=[f"g__Genus{i}" for i in range(40)],
        columns=samples,
    )
    metabolome_df = pd.DataFrame(
        rng.lognormal(5, 1, (50, 24)),
        index=[f"Met{i}" for i in range(50)],
        columns=samples,
    )
    metadata_df = pd.DataFrame(
        {
            "Timepoint": ["DAY0"] * 12 + ["DAY14"] * 12,
            "Bleeding": ["High", "Low"] * 12,
            "Host_ID": [f"H{i % 12}" for i in range(24)],
            "Group": ["High_bleeder"] * 12 + ["Low_bleeder"] * 12,
        },
        index=samples,
    )
    return microbiome_df, metabolome_df, metadata_df


async def _run(plan_name, data, tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)
    mb, met, md = data
    executor = WorkflowExecutor(session_id="paper2agent-regression")
    executor.set_session_data(mb, met, md)

    by_step = {}   # step_id -> last event dict
    finals = []
    async for ev in executor.execute(_load_plan(plan_name)):
        d = ev.to_dict()
        if ev.step_id:
            by_step[ev.step_id] = d
        if ev.event_type == "complete":
            finals.append(d)
    return executor, by_step, finals


def _corrections(by_step, step_id):
    return (by_step.get(step_id, {}).get("payload") or {}).get("param_corrections") or []


def _correction_kinds(by_step, step_id):
    return {(c["parameter"], c["kind"], c["to"]) for c in _corrections(by_step, step_id)}


class TestHuang2021Plan:
    """The sample-data paper: the 11-step plan runs, with one honest refusal.

    Step 10 is the paper's PICRUSt2 prediction.  The platform's KO reference
    is a toy table (a dozen gut genera with hand-written copy numbers); the
    step used to "complete" on it and the report showed toy KOs as the
    paper's functional profile.  It is now refused in one sentence unless the
    plan says demo_mode (see TestFunctionalPredictionGuard), and the report
    still compiles the other ten steps.
    """

    @pytest.mark.asyncio
    async def test_full_plan_completes_except_the_toy_reference_step(self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, finals = await _run("huang2021_mbio", huang_like_data, tmp_path, monkeypatch)
        assert finals, "workflow must reach the complete event"
        final = finals[0]["payload"]
        errors = {sid: d["payload"].get("error") for sid, d in by_step.items()
                  if d["event_type"] == "step_error"}
        assert set(errors) == {"step10_functional_prediction"}, errors
        assert "hand-written table" in errors["step10_functional_prediction"]
        assert final["completed"] == 10 and final["failed"] == 1
        assert isinstance(executor.get_result("step11_report"), dict)

    @pytest.mark.asyncio
    async def test_parameter_normalization_is_applied(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("huang2021_mbio", huang_like_data, tmp_path, monkeypatch)

        # distance="bray" -> distance_metric="braycurtis"
        pcoa = _correction_kinds(by_step, "step2_microbiome_pcoa")
        assert ("distance_metric", "alias", "bray") in pcoa
        assert ("distance_metric", "metric_spelling", "braycurtis") in pcoa

        # permanova formula degrades to its first term, stratify -> Host_ID
        permanova = _correction_kinds(by_step, "step4_permanova")
        assert ("subject_column", "synonym", "Host_ID") in permanova
        assert any(k == "formula_first_term" for _, k, _ in permanova)

        # marker reference="Day0" snaps to the real level "DAY0"
        marker = _correction_kinds(by_step, "step6_microbiome_marker")
        assert ("reference_group", "level_normalized", "DAY0") in marker

    @pytest.mark.asyncio
    async def test_permanova_produces_real_statistics(self, huang_like_data, tmp_path, monkeypatch):
        executor, _, _ = await _run("huang2021_mbio", huang_like_data, tmp_path, monkeypatch)
        result = executor.get_result("step4_permanova")
        # Regression guard: error dicts must not count as success (was the
        # silent-empty-result bug).
        assert isinstance(result, dict) and "error" not in result
        assert result.get("pseudo_f") is not None and result.get("pvalue") is not None

    @pytest.mark.asyncio
    async def test_html_report_request_degrades_to_real_pdf(self, huang_like_data, tmp_path, monkeypatch):
        executor, _, _ = await _run("huang2021_mbio", huang_like_data, tmp_path, monkeypatch)
        report = executor.get_result("step11_report")
        assert report["status"] == "generated"
        assert report["requested_format"] == "html" and report["format"] == "pdf"
        path = Path(report["report_path"])
        assert path.exists() and path.read_bytes().startswith(b"%PDF")


class TestLloydPrice2019Plan:
    """IBDMDB: exercises diagnosis->Group snapping and metabolome-layer routing."""

    @pytest.mark.asyncio
    async def test_no_abort_and_report_generated(self, huang_like_data, tmp_path, monkeypatch):
        executor, _, finals = await _run("lloydprice2019_ibd", huang_like_data, tmp_path, monkeypatch)
        assert finals, "a failing optional step must not abort the workflow"
        report = executor.get_result("step19_report")
        assert isinstance(report, dict) and report.get("status") == "generated"

    @pytest.mark.asyncio
    async def test_diagnosis_snaps_to_group_not_timepoint(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("lloydprice2019_ibd", huang_like_data, tmp_path, monkeypatch)
        pcoa = _correction_kinds(by_step, "step5_pcoa")
        # Synonym priority: the disease-status column wins over Timepoint.
        assert ("group_column", "column_synonym", "Group") in pcoa

    @pytest.mark.asyncio
    async def test_metabolome_permanova_uses_metabolome_table(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("lloydprice2019_ibd", huang_like_data, tmp_path, monkeypatch)
        corr = _correction_kinds(by_step, "step10_permanova_mbx")
        assert ("df", "data_layer", "metabolome") in corr

    @pytest.mark.asyncio
    async def test_maaslin_fixed_effects_list_snapping(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("lloydprice2019_ibd", huang_like_data, tmp_path, monkeypatch)
        corr = _correction_kinds(by_step, "step11_maaslin")
        assert ("fixed_effects", "column_snap", "Group") in corr

    @pytest.mark.asyncio
    async def test_marker_reference_defaults_to_baseline_level(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("lloydprice2019_ibd", huang_like_data, tmp_path, monkeypatch)
        corr = _correction_kinds(by_step, "step12_mbx_marker")
        assert ("reference_group", "default_reference", "High_bleeder") in corr

    @pytest.mark.asyncio
    async def test_pathway_kegg_receives_a_dataframe(self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, _ = await _run("lloydprice2019_ibd", huang_like_data, tmp_path, monkeypatch)
        # Registry wiring regression: input_requirements 'features' meant no df
        # was ever passed and the step died with a missing-argument error.
        # Since 2026-12-19 the module also refuses a taxon table honestly --
        # it used to run a demo pathway map on it with invented KO assignments.
        # The refusal text is the proof that the dataframe did arrive.
        ev = by_step["step15_kegg"]
        assert ev["event_type"] == "step_error"
        err = str(ev["payload"].get("error"))
        assert "KO-indexed functional table" in err
        assert "missing required positional argument" not in err


class TestZhou2019Plan:
    """Prediabetes: phenotype columns absent from the data must fail honestly."""

    @pytest.mark.asyncio
    async def test_missing_phenotype_column_fails_honestly(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, finals = await _run("zhou2019_prediabetes", huang_like_data, tmp_path, monkeypatch)
        # insulin_resistance is not in the metadata: error, not silent success.
        marker = by_step["step8_mb_marker"]
        assert marker["event_type"] == "step_error"
        assert "insulin_resistance" in str(marker["payload"].get("error"))
        # ...but the workflow must not abort: the report step still runs.
        assert finals

    @pytest.mark.asyncio
    async def test_cross_omics_step_unaffected_by_grouping_failures(self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, _ = await _run("zhou2019_prediabetes", huang_like_data, tmp_path, monkeypatch)
        assert by_step["step10_cross_corr"]["event_type"] == "step_complete"
        result = executor.get_result("step10_cross_corr")
        assert result.get("n_pairs_tested") or result.get("statistics") or isinstance(result, dict)

    @pytest.mark.asyncio
    async def test_icc_stability_runs_on_session_orientation(self, huang_like_data, tmp_path, monkeypatch):
        """Session tables are features x samples; run_icc_stability expects
        samples x features. Regression guard for the wrapper transpose:
        without it df.index holds taxa and intersects sample IDs to empty
        ("No matching samples between data and metadata")."""
        executor, by_step, _ = await _run("zhou2019_prediabetes", huang_like_data, tmp_path, monkeypatch)
        assert by_step["step12_icc_stability"]["event_type"] == "step_complete"
        result = executor.get_result("step12_icc_stability")
        assert isinstance(result, dict) and "icc_values" in result

    @pytest.mark.asyncio
    async def test_missing_group_column_error_names_available_columns(self, huang_like_data, tmp_path, monkeypatch):
        """A missing metadata column must produce a readable error naming the
        column and listing what is available, not a bare KeyError string. The
        executor now refuses the step in the preview's own sentence before the
        module runs (the run applies the rule the interface has shown)."""
        _, by_step, _ = await _run("zhou2019_prediabetes", huang_like_data, tmp_path, monkeypatch)
        err = str(by_step["step8_mb_marker"]["payload"].get("error"))
        assert "insulin_resistance" in err
        assert err.startswith("metadata column 'insulin_resistance' not found")
        assert "Group" in err  # available columns are listed


class TestShibl2025Plan:
    """Oral microbiome-metabolome obesity study (bioRxiv 2025): a 17-step
    plan whose grouping column ("obesity") and batch column have no
    counterpart in Huang-like metadata - those steps must fail honestly,
    the rest must run, and the cascade must skip dependents only."""

    @pytest.mark.asyncio
    async def test_no_abort_full_accounting(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, finals = await _run("shibl2025_oral_obesity", huang_like_data, tmp_path, monkeypatch)
        assert finals, "honest step failures must not abort the workflow"
        final = finals[0]["payload"]
        assert final["total_steps"] == 17
        assert final["completed"] + final["failed"] + final["skipped"] == 17

    @pytest.mark.asyncio
    async def test_missing_batch_column_fails_with_clear_message(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("shibl2025_oral_obesity", huang_like_data, tmp_path, monkeypatch)
        step = by_step["step11_batch_correction"]
        assert step["event_type"] == "step_error"
        err = str(step["payload"].get("error"))
        assert "batch_column" in err and "no batch column" in err
        # The ComBat cascade: normalization/pca/procrustes depend on it.
        for sid in ("step12_normalization_tss", "step13_normalization_log",
                    "step14_metabolome_pca", "step15_procrustes"):
            assert by_step[sid]["event_type"] == "step_skipped", sid

    @pytest.mark.asyncio
    async def test_unmatchable_group_column_fails_honestly(self, huang_like_data, tmp_path, monkeypatch):
        _, by_step, _ = await _run("shibl2025_oral_obesity", huang_like_data, tmp_path, monkeypatch)
        # "obesity" has no counterpart in Huang-like metadata; grouped
        # supervised modules must error, not silently run ungrouped.
        assert by_step["step4_random_forest"]["event_type"] == "step_error"
        assert by_step["step9_permanova"]["event_type"] == "step_error"

    @pytest.mark.asyncio
    async def test_report_still_generated(self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, _ = await _run("shibl2025_oral_obesity", huang_like_data, tmp_path, monkeypatch)
        assert by_step["step17_report"]["event_type"] == "step_complete"
        report = executor.get_result("step17_report")
        assert isinstance(report, dict) and report.get("status") == "generated"


class TestZhang2026Plan:
    """Zhang et al. 2026 Microbiome: the closed-loop check for the round-2
    P0 module and the round-5 gbdt_interaction module. Before
    bidirectional_mediation existed, this paper's "Bi-directional mediation
    analysis" section could only land in unmatched_analyses; the fixture
    plan must now EXECUTE it for real. Round 5 adds the same closed loop for
    "GBDT with interaction factors".

    Data design (paper-native): 60 subjects x (gut + oral) = 120 microbiome
    samples; metabolome/metadata rows are duplicated per subject so every
    step's index stays aligned. Two plantings:
    - g__Genus0 -> Met0 -> phenotype chain (mediation triplet, both sites);
    - gut g__Genus1 x oral g__Genus1 strongly correlated, NO main effect on
      Met_int -- only their product drives it (interaction ground truth).

    The whole 8-step plan runs ONCE per class (class-scoped fixture): the
    GBDT-heavy steps take minutes and four tests must not quadruple them.
    """

    @staticmethod
    def _make_data(seed=42):
        rng = np.random.default_rng(seed)
        n = 60
        subjects = [f"H{i}" for i in range(n)]
        samples = [f"{h}_{site}" for h in subjects for site in ("gut", "oral")]
        site_of = np.array(["gut", "oral"] * n)
        gut_rows = site_of == "gut"
        expand = lambda v: np.repeat(v, 2)  # subject value -> its gut+oral rows

        # mediation chain (subject level)
        g0 = 20 + rng.normal(0, 3, n)
        met0 = 20 + 1.5 * g0 + rng.normal(0, 2, n)
        phenotype = 1.2 * met0 + rng.normal(0, 2, n)
        # interaction planting (subject level, gut/oral partners)
        g1 = np.clip(20 + rng.normal(0, 8, n), 1, None)
        o1 = np.clip(20 + 0.85 * (g1 - 20) + rng.normal(0, 1.2, n), 1, None)
        _z = lambda v: (v - v.mean()) / v.std()
        # +40 offset keeps the metabolome non-negative (data_validator
        # rejects negatives); a constant shift cannot change R2/correlations.
        met_int = 40.0 + 4.0 * _z(g1) * _z(o1) + rng.normal(0, 0.8, n)

        microbiome = rng.poisson(10, (40, 2 * n)).astype(float)
        microbiome[0] = expand(g0 + rng.normal(0, 0.5, n))
        microbiome[1][gut_rows] = g1
        microbiome[1][~gut_rows] = o1
        microbiome_df = pd.DataFrame(
            microbiome, index=[f"g__Genus{i}" for i in range(40)], columns=samples)

        mets = rng.lognormal(5, 1, (50, 2 * n))
        metabolome_df = pd.DataFrame(
            mets, index=[f"Met{i}" for i in range(50)], columns=samples)
        metabolome_df.loc["Met0"] = expand(met0)
        # Met_int first so default n_targets windows cover it
        metabolome_df.loc["Met_int"] = expand(met_int)
        metabolome_df = metabolome_df.loc[["Met_int"] + list(metabolome_df.index[:-1])]

        metadata_df = pd.DataFrame(
            {
                "Site": site_of,
                "Host_ID": np.repeat(subjects, 2),
                "Timepoint": np.repeat(np.array(["DAY0", "DAY14"] * (n // 2)), 2),
                "Bleeding": ["High", "Low"] * n,
                "Group": np.repeat(["High_bleeder"] * (n // 2)
                                   + ["Low_bleeder"] * (n // 2), 2),
                "phenotype": expand(phenotype),
            },
            index=samples,
        )
        return microbiome_df, metabolome_df, metadata_df

    @pytest.fixture(scope="class")
    def zhang_run(self, tmp_path_factory):
        from app.config import settings

        mb, met, md = self._make_data()
        executor = WorkflowExecutor(session_id="paper2agent-regression")
        executor.set_session_data(mb, met, md)
        by_step, finals = {}, []
        old_upload = settings.UPLOAD_DIR
        settings.UPLOAD_DIR = tmp_path_factory.mktemp("zhang-uploads")
        try:
            async def _drive():
                async for ev in executor.execute(_load_plan("zhang2026_multisite")):
                    d = ev.to_dict()
                    if ev.step_id:
                        by_step[ev.step_id] = d
                    if ev.event_type == "complete":
                        finals.append(d)
            asyncio.run(_drive())
        finally:
            settings.UPLOAD_DIR = old_upload
        return executor, by_step, finals

    def test_mediation_step_completes_with_real_statistics(self, zhang_run):
        executor, by_step, _ = zhang_run
        assert by_step["step6_mediation"]["event_type"] == "step_complete"
        result = executor.get_result("step6_mediation")
        assert isinstance(result, dict) and "error" not in result
        stats = result["statistics"]
        assert stats["n_triplets_tested"] >= 1
        # The cross-sectional non-causal boundary must ship with the output.
        assert "not evidence of causal" in stats["interpretation"]
        # The planted chain must be recovered as a significant forward path.
        sig = result["significant_table"]
        fwd = sig[sig["direction"] == "forward"]
        planted = fwd[(fwd["exposure"] == "g__Genus0")
                      & (fwd["mediator"] == "Met0")]
        assert not planted.empty, "planted Group->genus->metabolite chain not recovered"

    def test_gbdt_and_correlation_steps_complete(self, zhang_run):
        _, by_step, _ = zhang_run
        assert by_step["step4_gbdt"]["event_type"] == "step_complete"
        assert by_step["step5_cross_correlation"]["event_type"] == "step_complete"

    def test_interaction_step_recovers_planted_pair(self, zhang_run):
        """Round-5 closed loop: Zhang's 'GBDT with interaction factors'
        section used to be unmatched; step4b must now run it for real, on the
        paper-native gut x oral layout, and attribute the planted product
        signal to the interaction group with the planted pair on top."""
        executor, by_step, _ = zhang_run
        assert by_step["step4b_interaction"]["event_type"] == "step_complete"
        result = executor.get_result("step4b_interaction")
        assert isinstance(result, dict) and "error" not in result
        assert result["layer_a_name"] == "gut"
        assert result["layer_b_name"] == "oral"
        by = {r["target"]: r for r in result["results"]}
        assert "Met_int" in by, "planted interaction target not modelled"
        r = by["Met_int"]
        assert r["mean_r2"] > 0.15
        assert (r["t_pvalue"] or 1.0) < 0.05
        share = r["group_share"]
        assert share["interaction"] > 0.5, share
        assert share["interaction"] > share["a_only"]
        assert share["interaction"] > share["b_only"]
        assert r["top_interactions"][0]["pair"] == "g__Genus1 x g__Genus1", \
            r["top_interactions"][:3]

    def test_full_plan_accounting_and_report(self, zhang_run):
        executor, _, finals = zhang_run
        assert finals, "workflow must reach the complete event"
        final = finals[0]["payload"]
        assert final["total_steps"] == 9
        assert final["failed"] == 0
        report = executor.get_result("step7_report")
        assert isinstance(report, dict) and report.get("status") == "generated"


class TestDependencySkipping:
    """A step whose dependency failed is skipped; the report step never is."""

    @pytest.mark.asyncio
    async def test_dependent_step_is_skipped_and_report_still_runs(self, huang_like_data, tmp_path, monkeypatch):
        from app.config import settings

        monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)
        mb, met, md = huang_like_data
        plan = ExecutionPlan(
            query="skip semantics",
            steps=[
                PlanStep(id="a_marker", module="microbiome_marker",
                         params={"group_column": "nonexistent_column"}),
                PlanStep(id="b_after_failure", module="microbiome_pcoa",
                         depends_on=["a_marker"]),
                PlanStep(id="c_report", module="report_generator",
                         params={"format": "pdf"}, depends_on=["a_marker"]),
            ],
        )
        executor = WorkflowExecutor(session_id="paper2agent-skip-test")
        executor.set_session_data(mb, met, md)
        events = [ev.to_dict() async for ev in executor.execute(plan)]
        by_step = {e["step_id"]: e for e in events if e.get("step_id")}

        assert by_step["a_marker"]["event_type"] == "step_error"
        skipped = by_step["b_after_failure"]
        assert skipped["event_type"] == "step_skipped"
        assert "a_marker" in skipped["payload"]["reason"]
        # report_generator depends on the failed step but must still RUN (it
        # summarizes whatever completed; with zero completed analyses it may
        # honestly fail with "no completed analysis steps", which is fine -
        # what it must never be is skipped).
        assert by_step["c_report"]["event_type"] in ("step_complete", "step_error")
        final = [e for e in events if e["event_type"] == "complete"][0]
        assert final["payload"]["skipped"] == 1
