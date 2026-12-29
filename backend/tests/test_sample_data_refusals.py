"""A module asked for on a session that lacks the table it needs is refused
in one sentence -- on the sample-data matrix (2026-12) metabolome_pca, diablo,
mmvec, mofa, o2pls, rda, sparse_cca and opls_da died on the microbiome-only
demo with "'NoneType' object has no attribute ...", and the KEGG pathway
endpoint on the same demo answered 500 instead of its own explanation.
"""
import asyncio
import io
import re

import numpy as np
import pandas as pd
import pytest

from app.agent.executor import WorkflowExecutor
from app.agent.planner import ExecutionPlan, PlanStep

TWO_LAYER_MODULES = [
    "metabolome_pca", "metabolome_alpha", "opls_da", "metabolome_marker",
    "diablo", "spls", "mmvec", "mofa", "o2pls", "rda", "sparse_cca", "rgcca",
    "mefisto", "snf", "icluster", "melonnpan", "mimenet", "halla",
    "adjusted_association", "procrustes", "mantel_test", "cross_correlation",
    "layer_association", "integration_strategy", "partial_mantel",
    "knowledge_linked_association", "cross_omics_gbdt", "cross_site_permanova",
    "cross_site_network", "gbdt_interaction", "bidirectional_mediation",
]
MICROBIOME_MODULES = [
    "microbiome_pcoa", "microbiome_alpha", "microbiome_nmds", "network_sparcc",
    "unifrac", "enterotype", "functional_prediction", "strain_analyzer",
    "source_tracking",
]


def _tables(with_microbiome=True, with_metabolome=True):
    rng = np.random.default_rng(0)
    samples = [f"S{i}" for i in range(20)]
    mb = pd.DataFrame(rng.poisson(20, (25, 20)).astype(float),
                      index=[f"g__Genus{i}" for i in range(25)], columns=samples)
    met = pd.DataFrame(rng.lognormal(5, 0.5, (30, 20)),
                       index=[f"Met{i}" for i in range(30)], columns=samples)
    md = pd.DataFrame({"Group": ["A"] * 10 + ["B"] * 10,
                       "Host_ID": [f"H{i % 10}" for i in range(20)],
                       "Timepoint": ["T1"] * 10 + ["T2"] * 10}, index=samples)
    return (mb if with_microbiome else None, met if with_metabolome else None, md)


def _run(module, tables, params=None):
    executor = WorkflowExecutor(session_id="refusal-test")
    executor.set_session_data(*tables)
    plan = ExecutionPlan(query="refusal", steps=[
        PlanStep(id="s1", module=module, params=dict(params or {}), depends_on=[])])
    out = []

    async def _collect():
        return [ev async for ev in executor.execute(plan)]

    for ev in asyncio.run(_collect()):
        if ev.step_id == "s1" and ev.event_type != "step_start":
            out.append((ev.event_type, str((ev.payload or {}).get("error", ""))))
    return out


_RAW = re.compile(r"NoneType|has no attribute|positional argument|KeyError|TypeError|"
                  r"AttributeError|Traceback|unexpected keyword", re.I)


def _assert_refused_in_words(events, *about):
    assert len(events) == 1, events
    kind, message = events[0]
    assert kind == "step_error", events
    assert message and not _RAW.search(message), message
    assert any(a.lower() in message.lower() for a in about), message


@pytest.mark.parametrize("module", TWO_LAYER_MODULES)
def test_two_layer_module_on_a_microbiome_only_session(module):
    _assert_refused_in_words(_run(module, _tables(with_metabolome=False)),
                             "metabolome", "both omics layers", "second omics")


@pytest.mark.parametrize("module", MICROBIOME_MODULES)
def test_microbiome_module_on_a_metabolome_only_session(module):
    _assert_refused_in_words(_run(module, _tables(with_microbiome=False)),
                             "microbiome")


def test_a_metabolome_layer_named_explicitly_is_refused_when_absent():
    # permanova with data_type="metabolome" used to re-run on the microbiome
    _assert_refused_in_words(
        _run("permanova", _tables(with_metabolome=False), {"data_type": "metabolome"}),
        "metabolome")


def test_a_module_on_a_session_without_any_feature_table():
    _assert_refused_in_words(_run("microbiome_pcoa", (None, None, _tables()[2])),
                             "no feature table", "microbiome")


class TestNoFalseRefusals:
    def test_two_layer_modules_still_run_on_a_two_layer_session(self):
        for module, params in (("mantel_test", {"permutations": 9}),
                               ("sparse_cca", {"n_components": 1}),
                               ("metabolome_pca", {})):
            events = _run(module, _tables(), params)
            assert [k for k, _ in events] == ["step_complete"], (module, events)

    def test_single_layer_modules_run_on_their_layer(self):
        assert [k for k, _ in _run("microbiome_pcoa", _tables(with_metabolome=False))] == ["step_complete"]
        assert [k for k, _ in _run("metabolome_pca", _tables(with_microbiome=False))] == ["step_complete"]

    def test_a_data_module_runs_on_whichever_layer_the_session_has(self):
        # no data_type given: the only table is used, as before -- a co-expression
        # network or a stratified PERMANOVA on the metabolome is a real analysis
        for module in ("permanova", "wgcna", "permanova_strata"):
            events = _run(module, _tables(with_microbiome=False),
                         {"group_column": "Group", "permutations": 9})
            assert [k for k, _ in events] == ["step_complete"], (module, events)

    def test_pathway_module_on_a_metabolome_table_keeps_its_own_verdict(self):
        # the module reads whichever layer is present and says the table is
        # not KO-indexed -- more precise than "needs a microbiome table"
        _assert_refused_in_words(_run("pathway_kegg", _tables(with_microbiome=False)),
                                 "KO-indexed functional table")

    def test_metadata_only_and_summary_modules_are_not_touched(self):
        events = _run("power_analysis", (None, None, _tables()[2]), {"effect_size": 0.5})
        assert [k for k, _ in events] == ["step_complete"], events


@pytest.fixture
def session_with_genus_table(client, mock_session_id, sample_feature_table, sample_metadata):
    """A session whose feature table is taxa (the sample data's shape)."""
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


class TestPathwayEndpoint:
    def test_genus_table_is_refused_with_the_explanation_not_a_500(self, client, session_with_genus_table):
        resp = client.post(f"/api/v1/sessions/{session_with_genus_table}/analyze/pathway", json={})
        assert resp.status_code == 400, resp.text
        detail = resp.json()["detail"]
        assert "KO-indexed functional table" in detail
        assert "HUMAnN3" in detail

    def test_unreachable_kegg_is_refused_with_the_explanation_not_a_500(self, client, mock_session_id, monkeypatch):
        """A session that holds a KO table and a server that cannot reach KEGG: the service's RuntimeError
        (the map is needed and cannot be fetched) escaped the route as an unhandled exception, a 500 whose
        text the page never shows. The endpoint check of the sample data recorded the call as 'ok' for it
        (status -1, a detail of 306 characters): an announced failure is a 400 with that sentence."""
        import app.services.functional_analysis as fa

        def unreachable(force_refresh=False):
            raise RuntimeError("KEGG REST request failed (https://rest.kegg.jp/link/pathway/ko): "
                               "<urlopen error [Errno -3] Temporary failure in name resolution>")

        monkeypatch.setattr(fa, "kegg_link_ko_pathway", unreachable)
        ko = pd.DataFrame(np.full((30, 10), 5.0), index=[f"K{i:05d}" for i in range(30)],
                          columns=[f"Sample_{i:02d}" for i in range(1, 11)])
        buf = io.BytesIO()
        ko.to_csv(buf, sep="\t", index=True)
        buf.seek(0)
        up = client.post(f"/api/v1/sessions/{mock_session_id}/upload", data={"file_type": "function"},
                         files={"file": ("kos.tsv", buf, "text/tab-separated-values")})
        assert up.status_code in (200, 201, 202), up.text
        resp = client.post(f"/api/v1/sessions/{mock_session_id}/analyze/pathway",
                           json={"significant_features": ["K00001", "K00002", "K00003"]})
        assert resp.status_code == 400, resp.text
        detail = resp.json()["detail"]
        assert detail.startswith("KEGG REST request failed"), detail
        assert "KEGG map" in detail or "rest.kegg.jp" in detail


class TestToyReferenceAndSourceDesignation:
    """Two modules that "completed" on the sample data with a result that
    meant nothing: the PICRUSt2-style prediction on a hand-written toy KO
    reference (3 of 45 genera matched on the Huang demo), and source tracking
    that silently took the first sample as the sink and every other sample as
    its own source (one sink, 260 single-sample "sources", all proportions 0).
    """

    def test_functional_prediction_is_refused_unless_demo_mode(self):
        events = _run("functional_prediction", _tables(with_metabolome=False))
        _assert_refused_in_words(events, "hand-written table", "not the PICRUSt2 reference")
        demo = _run("functional_prediction", _tables(with_metabolome=False), {"demo_mode": True})
        assert [k for k, _ in demo] == ["step_complete"], demo

    def test_demo_mode_result_is_labelled(self):
        from app.agent.executor import WorkflowExecutor
        executor = WorkflowExecutor(session_id="demo")
        executor.set_session_data(*_tables(with_metabolome=False))
        plan = ExecutionPlan(query="demo", steps=[PlanStep(
            id="s1", module="functional_prediction", params={"demo_mode": True}, depends_on=[])])
        asyncio.run(_collect(executor, plan))
        result = executor.state["s1"]
        assert result["provenance"]["unvalidated"] is True
        assert result["provenance"]["engine"].startswith("MOCK")
        assert any("not PICRUSt2" in w for w in result["warnings"])

    def test_source_tracking_without_a_designation_is_refused(self):
        _assert_refused_in_words(_run("source_tracking", _tables(with_metabolome=False)),
                                 "sources and which are sinks", "source")

    def test_source_tracking_runs_on_a_source_sink_column(self):
        mb, _, md = _tables(with_metabolome=False)
        md["source_type"] = ["sink"] * 5 + ["source"] * 15
        events = _run("source_tracking", (mb, None, md))
        assert [k for k, _ in events] == ["step_complete"], events

    def test_source_tracking_runs_on_explicit_lists(self):
        mb, _, md = _tables(with_metabolome=False)
        events = _run("source_tracking", (mb, None, md),
                      {"sink_samples": ["S0", "S1"], "source_samples": ["S2", "S3", "S4"]})
        assert [k for k, _ in events] == ["step_complete"], events

    def test_source_tracking_endpoint_reports_the_refusal_as_400(self, client, session_with_genus_table):
        resp = client.post(f"/api/v1/sessions/{session_with_genus_table}/analyze/source-tracking",
                           json={"source_column": "sample"})
        assert resp.status_code == 400, resp.text
        assert "which samples are sources and which are sinks" in resp.json()["detail"]


async def _collect(executor, plan):
    return [ev async for ev in executor.execute(plan)]
