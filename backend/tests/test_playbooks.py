"""Playbook regression: curated study-type plan templates must keep
instantiating and executing on real session-shaped data.

Two layers are pinned:

1. Instantiation — placeholders resolve through the same column-snapping
   contract as paper2agent (user mapping wins, synonym snapping second,
   honest error when a required role is unresolvable; reference levels
   default to the first sorted level of the resolved group column).
2. Execution — instantiated plans are replayed through the real
   WorkflowExecutor against Huang-style synthetic data; executor changes
   that break a playbook fail here, same contract as the paper fixtures.

No LLM calls are made anywhere in this file.
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.agent.executor import WorkflowExecutor
from app.agent.planner import ExecutionPlan, PlanStep
from app.agent.playbooks import (
    PlaybookError,
    declared_roles,
    get_playbook,
    instantiate_playbook,
    list_playbooks,
    validate_playbook,
)


@pytest.fixture
def huang_like_metadata():
    """Huang-style metadata: Timepoint(DAY0/DAY14), Bleeding, Host_ID, Group."""
    samples = [f"S{i}" for i in range(24)]
    return pd.DataFrame(
        {
            "Timepoint": ["DAY0"] * 12 + ["DAY14"] * 12,
            "Bleeding": ["High", "Low"] * 12,
            "Host_ID": [f"H{i % 12}" for i in range(24)],
            "Group": ["High_bleeder"] * 12 + ["Low_bleeder"] * 12,
        },
        index=samples,
    )


@pytest.fixture
def huang_like_data(huang_like_metadata):
    rng = np.random.default_rng(42)
    samples = list(huang_like_metadata.index)
    microbiome_df = pd.DataFrame(
        rng.poisson(10, (40, len(samples))).astype(float),
        index=[f"g__Genus{i}" for i in range(40)],
        columns=samples,
    )
    metabolome_df = pd.DataFrame(
        rng.lognormal(5, 1, (50, len(samples))),
        index=[f"Met{i}" for i in range(50)],
        columns=samples,
    )
    return microbiome_df, metabolome_df, huang_like_metadata


def _to_execution_plan(plan_dict) -> ExecutionPlan:
    return ExecutionPlan(
        query=plan_dict["query"],
        steps=[PlanStep(id=s["id"], module=s["module"], params=s.get("params") or {},
                        depends_on=s.get("depends_on") or [],
                        description=s.get("description") or "")
               for s in plan_dict["steps"]],
        estimated_time="",
    )


async def _execute(plan_dict, data, tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "UPLOAD_DIR", tmp_path)
    mb, met, md = data
    executor = WorkflowExecutor(session_id="playbook-regression")
    executor.set_session_data(mb, met, md)
    by_step, finals = {}, []
    async for ev in executor.execute(_to_execution_plan(plan_dict)):
        d = ev.to_dict()
        if ev.step_id:
            by_step[ev.step_id] = d
        if ev.event_type == "complete":
            finals.append(d)
    return executor, by_step, finals


class TestPlaybookLibrary:
    def test_playbooks_discovered(self):
        ids = [p["id"] for p in list_playbooks()]
        assert "longitudinal_multiomics" in ids
        assert "case_control_16s" in ids

    def test_all_playbooks_schema_valid(self):
        # get_playbook raises on unknown ids; _load_all validates every file
        # at import: modules registered, unique ids, deps resolvable.
        for p in list_playbooks():
            pb = get_playbook(p["id"])
            assert pb["steps"], p["id"]
            assert declared_roles(pb), f"{p['id']} declares no placeholders"
            for s in pb["steps"]:
                assert s["module"] and s["id"]

    def test_declared_roles_covered_by_column_docs(self):
        # Every placeholder used by steps must be documented in
        # required_columns or optional_columns, or the confirm screen cannot
        # explain what the user must supply.
        for p in list_playbooks():
            pb = get_playbook(p["id"])
            documented = set(pb.get("required_columns") or {}) | set(
                pb.get("optional_columns") or {})
            undocumented = set(declared_roles(pb)) - documented
            assert not undocumented, f"{p['id']}: undocumented roles {undocumented}"


class TestLongitudinalInstantiation:
    def test_roles_snap_to_huang_columns(self, huang_like_metadata):
        result = instantiate_playbook("longitudinal_multiomics", huang_like_metadata)
        roles = result["resolved_roles"]
        assert roles["time_column"] == "Timepoint"
        assert roles["subject_column"] == "Host_ID"
        # reference level defaults to the baseline level of the time column
        assert roles["reference_level"] == "DAY0"

    def test_placeholders_substituted_everywhere(self, huang_like_metadata):
        result = instantiate_playbook("longitudinal_multiomics", huang_like_metadata)
        for step in result["plan"]["steps"]:
            for v in step["params"].values():
                values = v if isinstance(v, list) else [v]
                for x in values:
                    assert not (isinstance(x, str) and x.startswith("{")), (
                        f"unresolved placeholder in {step['id']}: {x}")

    def test_user_mapping_wins(self, huang_like_metadata):
        result = instantiate_playbook(
            "longitudinal_multiomics", huang_like_metadata,
            column_mapping={"time_column": "Bleeding"})
        assert result["resolved_roles"]["time_column"] == "Bleeding"
        assert result["resolved_roles"]["reference_level"] == "High"

    def test_bad_user_mapping_is_honest_error(self, huang_like_metadata):
        with pytest.raises(PlaybookError, match="不在元数据列中"):
            instantiate_playbook(
                "longitudinal_multiomics", huang_like_metadata,
                column_mapping={"time_column": "Nonexistent"})

    def test_missing_subject_column_is_honest_error(self):
        md = pd.DataFrame({"Timepoint": ["T0", "T1"]}, index=["S1", "S2"])
        with pytest.raises(PlaybookError, match="subject_column"):
            instantiate_playbook("longitudinal_multiomics", md)


class TestCaseControlInstantiation:
    def test_group_snaps_and_reference_defaults(self, huang_like_metadata):
        result = instantiate_playbook("case_control_16s", huang_like_metadata)
        roles = result["resolved_roles"]
        assert roles["group_column"] == "Group"
        assert roles["reference_group"] == "High_bleeder"

    def test_missing_group_column_is_honest_error(self):
        md = pd.DataFrame({"Age": [50, 60]}, index=["S1", "S2"])
        with pytest.raises(PlaybookError, match="group_column"):
            instantiate_playbook("case_control_16s", md)


class TestPairedInterventionInstantiation:
    def test_comparison_group_defaults_to_last_level(self, huang_like_metadata):
        # Paired designs need [reference, comparison]: reference defaults to the
        # first sorted level (baseline), comparison to the last (post-intervention).
        result = instantiate_playbook(
            "paired_intervention_16s", huang_like_metadata,
            column_mapping={"group_column": "Timepoint", "subject_column": "Host_ID"})
        roles = result["resolved_roles"]
        assert roles["reference_group"] == "DAY0"
        assert roles["comparison_group"] == "DAY14"
        paired = next(s for s in result["plan"]["steps"]
                      if s["module"] == "paired_differential_test")
        assert paired["params"]["groups"] == ["DAY0", "DAY14"]

    def test_comparison_group_user_mapping_wins(self, huang_like_metadata):
        result = instantiate_playbook(
            "paired_intervention_16s", huang_like_metadata,
            column_mapping={"group_column": "Timepoint", "subject_column": "Host_ID",
                            "reference_group": "DAY0", "comparison_group": "DAY14"})
        paired = next(s for s in result["plan"]["steps"]
                      if s["module"] == "paired_differential_test")
        assert paired["params"]["groups"] == ["DAY0", "DAY14"]

    def test_comparison_group_rejects_unknown_level(self, huang_like_metadata):
        with pytest.raises(PlaybookError, match="不是 .* 的水平"):
            instantiate_playbook(
                "paired_intervention_16s", huang_like_metadata,
                column_mapping={"group_column": "Timepoint", "subject_column": "Host_ID",
                                "comparison_group": "WEEK99"})


class TestPlaybookExecution:
    @pytest.mark.asyncio
    async def test_longitudinal_plan_executes_end_to_end(
            self, huang_like_data, tmp_path, monkeypatch):
        result = instantiate_playbook("longitudinal_multiomics", huang_like_data[2])
        executor, by_step, finals = await _execute(
            result["plan"], huang_like_data, tmp_path, monkeypatch)
        assert finals, "no completion event"
        payload = finals[-1]["payload"]
        assert payload["failed"] == 0, (
            f"failed steps: {[s for s, d in by_step.items() if d.get('event_type') == 'step_error']}")
        assert "step13_report" in executor.completed_steps

    @pytest.mark.asyncio
    async def test_case_control_plan_executes_end_to_end(
            self, huang_like_data, tmp_path, monkeypatch):
        result = instantiate_playbook("case_control_16s", huang_like_data[2])
        executor, by_step, finals = await _execute(
            result["plan"], huang_like_data, tmp_path, monkeypatch)
        assert finals, "no completion event"
        payload = finals[-1]["payload"]
        assert payload["failed"] == 0
        assert "step13_report" in executor.completed_steps

    @pytest.mark.asyncio
    async def test_marker_uses_snapped_group_and_reference(
            self, huang_like_data, tmp_path, monkeypatch):
        """The marker step must run with Group/High_bleeder, proving the
        placeholder substitution reaches module kwargs (not just the plan)."""
        result = instantiate_playbook("case_control_16s", huang_like_data[2])
        marker = next(s for s in result["plan"]["steps"] if s["id"] == "step7_marker")
        assert marker["params"]["group_column"] == "Group"
        assert marker["params"]["reference_group"] == "High_bleeder"
        executor, by_step, finals = await _execute(
            result["plan"], huang_like_data, tmp_path, monkeypatch)
        assert "step7_marker" in executor.completed_steps


# ─────────────────────────────────────────────────────────────────────────────
# Multi-omics eight-step protocol playbooks
#
# The four protocol playbooks add two conveniences over the older playbooks:
# list roles (``covariate_columns`` auto-detected from the metadata,
# ``link_by`` the subject [+ timepoint] [+ site] design key) and conditional
# steps (``requires_roles``). Both must be visible in ``corrections`` and
# never change the analysis the older playbooks produce.
# ─────────────────────────────────────────────────────────────────────────────

PROTOCOL_PLAYBOOKS = (
    "multiomics_protocol_core",
    "multiomics_protocol_prediction",
    "multiomics_protocol_subtyping",
    "multiomics_protocol_knowledge",
)


@pytest.fixture
def hmp2_like_metadata():
    """HMP2-style metadata: one row per assayed sample, layers IDled apart.

    12 subjects x 2 weeks; microbiome and metabolome IDs differ, so the
    layers can only be paired through the design key (subject, week, site).
    """
    rows = []
    for i in range(24):
        subject, week = f"H{i // 2}", ["0", "6"][i % 2]
        rows.append({"sample": f"MB_{i}", "subject": subject, "week": week,
                     "site": "stool", "diagnosis": "CD" if (i // 2) < 6 else "UC",
                     "Age": 20 + (i // 2), "Sex": "F" if (i // 2) % 2 else "M",
                     "BMI": 20.0 + 0.5 * (i // 2), "date": f"2024-01-{i + 1:02d}",
                     "Antibiotic use": "no", "Run": f"r{i // 8}",
                     "Patient_ID": f"P{i // 2}"})
        rows.append({"sample": f"MT_{i}", "subject": subject, "week": week,
                     "site": "stool", "diagnosis": "CD" if (i // 2) < 6 else "UC",
                     "Age": 20 + (i // 2), "Sex": "F" if (i // 2) % 2 else "M",
                     "BMI": 20.0 + 0.5 * (i // 2), "date": f"2024-01-{i + 1:02d}",
                     "Antibiotic use": "no", "Run": f"r{i // 8}",
                     "Patient_ID": f"P{i // 2}"})
    md = pd.DataFrame(rows).set_index("sample")
    return md


@pytest.fixture
def hmp2_like_data(hmp2_like_metadata):
    """Noisy two-layer data under HMP2-style sample IDs."""
    rng = np.random.default_rng(7)
    mb_samples = [f"MB_{i}" for i in range(24)]
    mt_samples = [f"MT_{i}" for i in range(24)]
    microbiome_df = pd.DataFrame(
        rng.poisson(10, (40, 24)).astype(float),
        index=[f"g__Genus{i}" for i in range(40)], columns=mb_samples)
    metabolome_df = pd.DataFrame(
        rng.lognormal(5, 1, (50, 24)),
        index=[f"Met{i}" for i in range(50)], columns=mt_samples)
    return microbiome_df, metabolome_df, hmp2_like_metadata


@pytest.fixture
def hmp2_like_single_visit(hmp2_like_data):
    """The same design-key pairing with one sample per subject: 24 subjects
    (no repeated measures), so the cross-sectional steps keep every sample."""
    mb, met, md = hmp2_like_data
    md = md.copy()
    md["subject"] = [f"H{int(s.split('_')[1])}" for s in md.index]
    md["Patient_ID"] = md["subject"]
    return mb, met, md


class TestProtocolPlaybookInstantiation:
    def test_protocol_playbooks_are_discovered_with_their_protocol(self):
        cards = {p["id"]: p for p in list_playbooks()}
        for pid in PROTOCOL_PLAYBOOKS:
            assert cards[pid]["protocol"] == "multiomics_muller2026"
            assert cards[pid]["protocol_steps"]
            assert cards[pid]["required_data"] == ["microbiome", "metabolome", "metadata"]

    def test_covariates_are_detected_and_the_design_columns_are_not(self, hmp2_like_metadata):
        result = instantiate_playbook("multiomics_protocol_core", hmp2_like_metadata)
        roles = result["resolved_roles"]
        # "Antibiotic use" is constant in this session: nothing to adjust for
        assert roles["covariate_columns"] == ["Age", "Sex", "BMI", "Run"]
        for never in ("subject", "week", "site", "date", "Patient_ID", "diagnosis",
                      "Antibiotic use"):
            assert never not in roles["covariate_columns"], never
        kinds = {(c["role"], c["to"], c["kind"]) for c in result["corrections"]}
        assert ("covariate_columns", "Age, Sex, BMI, Run", "covariate_auto") in kinds
        assert ("covariate_columns", "Antibiotic use",
                "covariate_skipped (constant in this session)") in kinds

    def test_the_weight_of_a_sample_is_not_a_body_measurement(self, hmp2_like_metadata):
        md = hmp2_like_metadata.copy()
        md["Plaque_weight"] = np.linspace(1.0, 5.0, len(md))
        md["Weight_kg"] = 60.0 + (md["Age"] - 20)
        result = instantiate_playbook("multiomics_protocol_core", md)
        roles = result["resolved_roles"]
        assert "Weight_kg" in roles["covariate_columns"]
        assert "Plaque_weight" not in roles["covariate_columns"]
        skipped = [c for c in result["corrections"] if c["role"] == "covariate_columns"
                   and c["to"] == "Plaque_weight"]
        assert skipped and "body measurement" in skipped[0]["kind"]

    def test_design_key_pairs_layers_whose_ids_differ(self, hmp2_like_metadata):
        result = instantiate_playbook("multiomics_protocol_core", hmp2_like_metadata)
        roles = result["resolved_roles"]
        assert roles["link_by"] == ["subject", "week", "site"]
        note = next(c for c in result["corrections"] if c["role"] == "link_by")
        assert note["kind"] == "design_key"
        steps = {s["id"]: s for s in result["plan"]["steps"]}
        # every integration step receives the same key
        assert steps["step2_linkage"]["params"]["link_by"] == ["subject", "week", "site"]
        assert steps["step12_mantel"]["params"]["link_by"] == ["subject", "week", "site"]
        assert steps["step18_mmvec"]["params"]["link_by"] == ["subject", "week", "site"]
        assert steps["step19_wgcna"]["params"]["link_by"] == ["subject", "week", "site"]
        assert steps["step14_partial_mantel"]["params"]["covariates"] == ["Age", "Sex", "BMI", "Run"]

    def test_exact_id_data_get_no_design_key(self, huang_like_metadata):
        # Huang-style metadata repeats subjects (DAY0 / DAY14) but the layers
        # share their sample IDs, and the timepoint tells the visits apart
        result = instantiate_playbook("multiomics_protocol_core", huang_like_metadata)
        roles = result["resolved_roles"]
        assert roles["link_by"] == ["Host_ID", "Timepoint"]
        assert "covariate_columns" not in roles          # nothing to adjust for
        partial = next(s for s in result["plan"]["steps"] if s["module"] == "partial_mantel")
        assert "covariates" not in partial["params"]

    def test_an_ambiguous_design_key_is_reported_at_run_time(self):
        """12 subjects x 2 visits and no timepoint column: the key [Subject]
        cannot tell the visits apart. The metadata alone cannot reveal that
        (the second layer's rows look the same), so instantiation passes the
        key on and the alignment refuses to pair arbitrarily."""
        from app.services.multiomics_common import align_layers

        md = pd.DataFrame({"Subject": [f"H{i // 2}" for i in range(24)]},
                          index=[f"S{i}" for i in range(24)])
        result = instantiate_playbook("multiomics_protocol_core", md)
        assert result["resolved_roles"]["link_by"] == ["Subject"]
        mb = pd.DataFrame(np.ones((5, 24)), index=[f"g{i}" for i in range(5)], columns=md.index)
        met = pd.DataFrame(np.ones((5, 24)), index=[f"m{i}" for i in range(5)], columns=md.index)
        with pytest.raises(ValueError, match="share their key with another sample"):
            align_layers(mb, met, md, link_by=["Subject"])

    def test_steps_needing_a_group_are_left_out_without_one(self):
        md = pd.DataFrame({"Age": [20 + i % 12 for i in range(24)],
                           "Batch": ["b1"] * 12 + ["b2"] * 12},
                          index=[f"S{i}" for i in range(24)])
        result = instantiate_playbook("multiomics_protocol_core", md)
        skipped = {s["step"] for s in result["skipped_steps"]}
        assert {"step4_mb_alpha", "step7_permanova_mb", "step8_permanova_met",
                "step9_layer_assoc", "step10_mb_marker", "step11_met_marker"} <= skipped
        assert all(s["missing_roles"] == ["group_column"] for s in result["skipped_steps"])
        kept = [s["id"] for s in result["plan"]["steps"]]
        assert not (set(kept) & skipped)
        # no dangling dependency, the report still summarises what ran
        for step in result["plan"]["steps"]:
            assert set(step["depends_on"]) <= set(kept), step["id"]
        report = next(s for s in result["plan"]["steps"] if s["module"] == "report_generator")
        assert "step12_mantel" in report["depends_on"]
        assert result["resolved_roles"]["covariate_columns"] == ["Age", "Batch"]
        assert any("left out because the session has no matching column" in n
                   for n in result["plan"]["notes"])

    def test_prediction_playbook_requires_a_group(self):
        md = pd.DataFrame({"Age": [30] * 24}, index=[f"S{i}" for i in range(24)])
        with pytest.raises(PlaybookError, match="group_column"):
            instantiate_playbook("multiomics_protocol_prediction", md)

    def test_user_mapping_wins_for_list_roles(self, hmp2_like_metadata):
        result = instantiate_playbook(
            "multiomics_protocol_core", hmp2_like_metadata,
            column_mapping={"covariate_columns": "Age,Sex", "link_by": "subject,week"})
        roles = result["resolved_roles"]
        assert roles["covariate_columns"] == ["Age", "Sex"]
        assert roles["link_by"] == ["subject", "week"]

    @pytest.mark.parametrize("mapping", [
        {"covariate_columns": "Age,Nope"}, {"link_by": "not_a_column"}])
    def test_a_bad_list_mapping_is_an_honest_error(self, hmp2_like_metadata, mapping):
        with pytest.raises(PlaybookError, match="不在元数据列中"):
            instantiate_playbook("multiomics_protocol_core", hmp2_like_metadata,
                                 column_mapping=mapping)

    def test_a_mostly_missing_covariate_is_left_out_and_disclosed(self):
        md = pd.DataFrame({"Group": ["A", "B"] * 12, "Age": [40.0] * 24},
                          index=[f"S{i}" for i in range(24)])
        md.loc[md.index[:8], "Age"] = float("nan")
        result = instantiate_playbook("multiomics_protocol_core", md)
        assert "covariate_columns" not in result["resolved_roles"]
        note = next(c for c in result["corrections"] if c["role"] == "covariate_columns")
        assert note["kind"].startswith("covariate_skipped") and "missing" in note["kind"]

    def test_an_id_in_disguise_is_not_a_covariate(self):
        md = pd.DataFrame({"Group": ["A", "B"] * 12,
                           "Antibiotic_code": [f"ab{i:03d}" for i in range(24)]},
                          index=[f"S{i}" for i in range(24)])
        result = instantiate_playbook("multiomics_protocol_core", md)
        assert "covariate_columns" not in result["resolved_roles"]

    def test_no_placeholder_survives_instantiation(self, hmp2_like_metadata):
        for pid in PROTOCOL_PLAYBOOKS:
            result = instantiate_playbook(pid, hmp2_like_metadata)
            for step in result["plan"]["steps"]:
                values = [v for v in step["params"].values()]
                for v in values:
                    for x in (v if isinstance(v, list) else [v]):
                        assert not (isinstance(x, str) and x.startswith("{")), (pid, step["id"], x)

    def test_a_condition_on_an_undocumented_role_is_rejected(self):
        pb = get_playbook("multiomics_protocol_core")
        broken = json.loads(json.dumps(pb))
        broken["steps"][1]["requires_roles"] = ["not_documented"]
        with pytest.raises(PlaybookError, match="undocumented role"):
            validate_playbook(broken)

    def test_older_playbooks_are_untouched_by_list_roles(self, huang_like_metadata):
        result = instantiate_playbook("longitudinal_multiomics", huang_like_metadata)
        assert not [c for c in result["corrections"] if c["kind"] in ("covariate_auto", "design_key")]
        assert result["skipped_steps"] == []
        assert all(isinstance(v, str) for v in result["resolved_roles"].values())


class TestProtocolPlaybookExecution:
    async def _run(self, playbook_id, data, tmp_path, monkeypatch, column_mapping=None):
        result = instantiate_playbook(playbook_id, data[2], column_mapping=column_mapping)
        executor, by_step, finals = await _execute(
            result["plan"], data, tmp_path, monkeypatch)
        return executor, by_step, finals

    @pytest.mark.asyncio
    async def test_core_plan_executes_end_to_end(
            self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, finals = await self._run(
            "multiomics_protocol_core", huang_like_data, tmp_path, monkeypatch)
        assert finals, "no completion event"
        assert finals[-1]["payload"]["failed"] == 0, [
            (s, d.get("payload")) for s, d in by_step.items() if d.get("event_type") == "step_error"]
        assert "step21_report" in executor.completed_steps
        assert "step18_mmvec" in executor.completed_steps
        assert "step16_adjusted_association" in executor.completed_steps

    @pytest.mark.asyncio
    async def test_core_plan_without_a_group_still_runs_the_association_steps(
            self, huang_like_data, tmp_path, monkeypatch):
        mb, met, md = huang_like_data
        executor, by_step, finals = await self._run(
            "multiomics_protocol_core", (mb, met, md[["Timepoint", "Host_ID"]]),
            tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0
        assert "step12_mantel" in executor.completed_steps
        assert "step10_mb_marker" not in executor.completed_steps

    @pytest.mark.asyncio
    async def test_design_key_pairing_reaches_the_id_only_modules(
            self, hmp2_like_single_visit, tmp_path, monkeypatch):
        """The layers share no sample ID; Mantel, Procrustes and
        cross-correlation pair them through the design key and say so."""
        executor, by_step, finals = await self._run(
            "multiomics_protocol_core", hmp2_like_single_visit, tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0, [
            (s, str(d.get("payload"))[:200]) for s, d in by_step.items()
            if d.get("event_type") == "step_error"]
        mantel = executor.state["step12_mantel"]
        assert mantel["pairing"]["link_by"] == ["subject", "week", "site"]
        assert mantel["pairing"]["n_by_design"] == 24
        assert executor.state["step13_procrustes"]["pairing"]["n_by_design"] == 24
        assert executor.state["step20_crosscorr"]["pairing"]["n_by_design"] == 24
        assert "step21_report" in executor.completed_steps
        # one sample per subject: nothing was merged and nothing needed a notice
        assert "subject_collapse" not in mantel and "repeated_measures" not in mantel
        assert executor.state["step7_permanova_mb"]["subject_column"] == "subject"

    @pytest.mark.asyncio
    async def test_repeated_subjects_merge_the_cross_sectional_steps(
            self, hmp2_like_data, tmp_path, monkeypatch):
        """12 subjects x 2 weeks: Mantel, Procrustes and cross-correlation would
        count 24 paired samples from 12 subjects; they run on one row per subject
        and say so, while the PERMANOVAs keep every sample and permute by subject."""
        executor, by_step, finals = await self._run(
            "multiomics_protocol_core", hmp2_like_data, tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0, [
            (s, str(d.get("payload"))[:300]) for s, d in by_step.items()
            if d.get("event_type") == "step_error"]
        mantel = executor.state["step12_mantel"]
        assert mantel["subject_collapse"]["n_samples"] == 24
        assert mantel["subject_collapse"]["n_subjects"] == 12
        assert "week" in mantel["subject_collapse"]["dropped_metadata_columns"]
        assert not mantel.get("pairing")                  # the layers share the subject index now
        assert any("one row per subject" in w for w in mantel["warnings"])
        for sid in ("step13_procrustes", "step14_partial_mantel", "step15_mofa",
                    "step16_adjusted_association", "step18_mmvec", "step20_crosscorr"):
            assert executor.state[sid]["subject_collapse"]["n_subjects"] == 12, sid
        # steps that treat samples as independent and were left alone say so
        for sid in ("step10_mb_marker", "step11_met_marker"):
            assert executor.state[sid]["repeated_measures"]["collapsed"] is False, sid
            assert any("not independent" in w for w in executor.state[sid]["warnings"]), sid
        # the design-aware steps keep every sample
        for sid in ("step7_permanova_mb", "step8_permanova_met", "step9_layer_assoc"):
            assert "subject_collapse" not in executor.state[sid] and \
                "repeated_measures" not in executor.state[sid], sid
        assert executor.state["step7_permanova_mb"]["subject_column"] == "subject"
        assert executor.state["step7_permanova_mb"]["permutation_scheme"] == "between_subject"

    def test_permanova_subject_column_is_only_passed_when_a_subject_exists(self, hmp2_like_metadata):
        no_subject = hmp2_like_metadata.drop(columns=["subject", "Patient_ID"])
        plan = instantiate_playbook("multiomics_protocol_core", no_subject)["plan"]
        assert all("subject_column" not in s["params"] for s in plan["steps"])
        blob = json.dumps(plan, ensure_ascii=False)
        assert "{subject_column}" not in blob

    def test_the_subject_column_reaches_the_cross_sectional_steps(self, hmp2_like_metadata):
        params = {s["id"]: s["params"] for s in
                  instantiate_playbook("multiomics_protocol_core", hmp2_like_metadata)["plan"]["steps"]}
        for sid in ("step12_mantel", "step13_procrustes", "step17_halla", "step18_mmvec",
                    "step19_wgcna", "step20_crosscorr", "step10_mb_marker"):
            assert params[sid]["subject_column"] == "subject", sid

    @pytest.mark.asyncio
    async def test_adjusted_association_receives_the_detected_covariates(
            self, hmp2_like_single_visit, tmp_path, monkeypatch):
        executor, by_step, finals = await self._run(
            "multiomics_protocol_core", hmp2_like_single_visit, tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0
        adjusted = executor.state["step16_adjusted_association"]
        # covariate_columns resolved the same way for every association step
        assert adjusted["parameters"]["covariates"] == ["Age", "Sex", "BMI", "Run"]
        assert adjusted["alignment"]["link_by"] == ["subject", "week", "site"]
        assert executor.state["step14_partial_mantel"]["parameters"]["covariates"] == [
            "Age", "Sex", "BMI", "Run"]

    @pytest.mark.asyncio
    async def test_prediction_playbook_executes_end_to_end(
            self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, finals = await self._run(
            "multiomics_protocol_prediction", huang_like_data, tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0, [
            (s, str(d.get("payload"))[:200]) for s, d in by_step.items()
            if d.get("event_type") == "step_error"]
        assert {"step2_layer_assoc", "step3_integration", "step4_diablo", "step5_mofa",
                "step6_report"} <= executor.completed_steps

    @pytest.mark.asyncio
    async def test_subtyping_playbook_executes_end_to_end(
            self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, finals = await self._run(
            "multiomics_protocol_subtyping", huang_like_data, tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0
        assert {"step2_snf", "step3_icluster", "step4_validation_plan",
                "step5_report"} <= executor.completed_steps

    @pytest.mark.asyncio
    async def test_knowledge_playbook_executes_end_to_end(
            self, huang_like_data, tmp_path, monkeypatch):
        executor, by_step, finals = await self._run(
            "multiomics_protocol_knowledge", huang_like_data, tmp_path, monkeypatch)
        assert finals[-1]["payload"]["failed"] == 0, [
            (s, str(d.get("payload"))[:200]) for s, d in by_step.items()
            if d.get("event_type") == "step_error"]
        assert {"step2_met_marker", "step3_class_enrichment", "step4_wgcna", "step5_mmvec",
                "step6_metabolic_contribution", "step7_validation_plan",
                "step8_report"} <= executor.completed_steps
