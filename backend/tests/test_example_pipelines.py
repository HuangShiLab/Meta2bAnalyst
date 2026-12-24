"""The upload page's two function-table example pipelines (2026-12-22).

"Use example data" on the Upload page stages 2bRAD-M (species + metadata + KO
table) or HUMAnN3 (pathway abundance + metadata); the function table goes up
with file type ``function``.  On that path, on the repository's own example
files:

* a table whose header starts with ``#NAME`` lost its header row: the first
  species became the column names and a sample's values the feature labels
  (the 2bRAD-M species table, 100 x 30, arrived as 83 unnamed features x 29
  samples on every analysis page);
* the KO table was invisible to the agent and to the KEGG pathway page, which
  kept answering "needs a KO-indexed table" on the one example that has one;
* the HUMAnN3 session held nothing the pages accept as a feature table: 404
  on every analysis page, every agent module refused;
* the upload preview of a ``#SampleID`` metadata file dropped the header and
  the first sample (260 x 19 for the 261-sample Huang metadata).
"""
import asyncio
import os
from pathlib import Path

import pandas as pd
import pytest

import app.agent.executor as executor_module
from app.agent.executor import WorkflowExecutor, _layer_name
from app.agent.planner import ExecutionPlan, PlanStep
from app.api.routes.analysis import get_dataframe
from app.api.routes.agent import _load_session_data
from app.services.data_parser import DataParser, parse_data_file

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _upload(client, session_id, name, file_type, content=None):
    content = (EXAMPLES / name).read_bytes() if content is None else content
    up = client.post(f"/api/v1/sessions/{session_id}/upload", data={"file_type": file_type},
                     files={"file": (name, content, "application/octet-stream")})
    assert up.status_code in (200, 201, 202), (name, up.status_code, up.text[:300])
    return up.json()


def _session(client, files):
    """files: [(name or None, file_type, content or None)] on a new session."""
    sid = client.post("/api/v1/sessions", json={"name": "example pipeline"}).json()["id"]
    return sid, [_upload(client, sid, name or "table.txt", file_type, content) for name, file_type, content in files]


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


# ──────────────────────────────────────────────────────────────────────────────
# parser: a header line that starts with '#'
# ──────────────────────────────────────────────────────────────────────────────

class TestHashHeaderTables:
    def test_the_2brad_species_table_keeps_its_species_and_all_samples(self):
        df, fmt = parse_data_file(EXAMPLES / "2brad_m_species.csv", file_type="microbiome")
        assert fmt == "csv" and df.shape == (100, 30)
        assert list(df.index[:2]) == ["s__Escherichia_coli", "s__Bacteroides_fragilis"]
        assert list(df.columns[:2]) == ["S01", "S02"] and df.index.name is None

    def test_the_ko_table_keeps_its_kos(self):
        df, _ = parse_data_file(EXAMPLES / "2brad_m_function.csv", file_type="function")
        assert df.shape == (50, 30) and df.index[0] == "K00001"

    def test_the_chunked_path_keeps_the_header_too(self, monkeypatch):
        monkeypatch.setattr(os.path, "getsize", lambda _: 100 * 1024 * 1024)
        df = DataParser().parse_csv_tsv_chunked(str(EXAMPLES / "2brad_m_species.csv"), sep=",", chunksize=40)
        assert df.shape == (100, 30) and df.index[0] == "s__Escherichia_coli"
        assert list(df.columns[:2]) == ["S01", "S02"]

    def test_a_qiime_hash_header_is_kept(self, tmp_path):
        path = _write(tmp_path, "otu.tsv", "#OTU ID\ttaxonomy\tS1\tS2\nASV1\td__Bacteria\t5\t6\nASV2\td__Bacteria\t7\t8\n")
        df = DataParser().parse_csv_tsv(str(path), sep="\t")
        assert list(df.columns) == ["S1", "S2"] and list(df.index) == ["ASV1", "ASV2"]

    def test_a_comment_line_above_a_normal_header_is_still_skipped(self, tmp_path):
        path = _write(tmp_path, "table.tsv", "# made by pipeline X\nfeature\tS1\tS2\ng1\t5\t6\ng2\t7\t8\n")
        df = DataParser().parse_csv_tsv(str(path), sep="\t")
        assert list(df.columns) == ["S1", "S2"] and list(df.index) == ["g1", "g2"]

    def test_metadata_preview_keeps_a_hash_sample_id_header(self, tmp_path):
        path = _write(tmp_path, "meta.tsv", "#SampleID\tGroup\tAge\nS1\tA\t30\nS2\tB\t40\n")
        df, _ = parse_data_file(path, file_type="metadata")
        assert df.shape == (2, 2) and list(df.columns) == ["Group", "Age"]
        assert list(df.index) == ["S1", "S2"]


# ──────────────────────────────────────────────────────────────────────────────
# 2bRAD-M: species + metadata + KO table
# ──────────────────────────────────────────────────────────────────────────────

class Test2bradPipeline:
    @pytest.fixture
    def session(self, client):
        return _session(client, [("2brad_m_species.csv", "microbiome", None),
                                 ("metadata_gut.csv", "metadata", None),
                                 ("2brad_m_function.csv", "function", None)])[0]

    def test_the_pages_see_the_species_table_intact(self, session, db_session):
        df = get_dataframe(session, db_session)
        assert df.shape == (100, 30) and df.index[0] == "s__Escherichia_coli"

    def test_the_agent_gets_both_layers(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        assert mb.shape == (100, 30) and mb.index[0] == "s__Escherichia_coli"
        assert met.shape == (50, 30) and met.index[0] == "K00001"
        assert meta.shape == (30, 4)
        assert _layer_name(met, "metabolome") == "functional (KO)"

    def test_pathway_route_reads_the_ko_table_and_builds_the_foreground(self, session, client, monkeypatch):
        seen = {}

        def fake_run(df, diff_result_data=None, parameters=None, **kw):
            seen["index"] = [str(i) for i in df.index[:3]]
            seen["foreground"] = [r["feature"] for r in diff_result_data["significant_features"]]
            seen["contrast"] = (diff_result_data["group1"], diff_result_data["group2"])
            return {"pathways": [], "engine": "test"}

        monkeypatch.setattr("app.api.routes.analysis.run_pathway_analysis", fake_run)
        resp = client.post(f"/api/v1/sessions/{session}/analyze/pathway", json={"group_column": "group"})
        assert resp.status_code in (200, 201), resp.text
        assert seen["index"] == ["K00001", "K00002", "K00003"]
        assert seen["contrast"] == ("Control", "Treatment")
        assert seen["foreground"] and all(k.startswith("K") for k in seen["foreground"]), seen["foreground"]

    def test_pathway_route_refuses_a_grouping_variable_that_is_not_there(self, session, client, monkeypatch):
        def never(*a, **k):  # noqa: ANN001,ANN002
            raise AssertionError("the service must not run")

        monkeypatch.setattr("app.api.routes.analysis.run_pathway_analysis", never)
        resp = client.post(f"/api/v1/sessions/{session}/analyze/pathway", json={"group_column": "Visit"})
        assert resp.status_code == 400, resp.text
        assert "group column 'Visit' not found in metadata" in resp.json()["detail"]
        assert "group" in resp.json()["detail"]


    def test_pathway_kegg_takes_the_ko_layer_of_the_session(self, session, db_session, monkeypatch):
        seen = {}

        def fake(module):
            def run(df, metadata_df=None, **kw):
                seen["index"] = [str(i) for i in df.index[:3]]
                return {"pathways": []}
            return run

        monkeypatch.setattr("app.agent.executor._get_module_function", fake)
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        plan = ExecutionPlan(query="kegg", steps=[PlanStep(id="s1", module="pathway_kegg", params={}, depends_on=[])])
        asyncio.run(_collect(executor, plan))
        assert seen["index"] == ["K00001", "K00002", "K00003"]


    def test_pathway_kegg_names_the_step_that_ran_on_the_taxon_table(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        # no grouping variable on the KEGG step, so no foreground can be built
        plan = ExecutionPlan(query="kegg", steps=[
            PlanStep(id="s_marker", module="microbiome_marker", params={"group_column": "group"}, depends_on=[]),
            PlanStep(id="s_kegg", module="pathway_kegg", params={}, depends_on=["s_marker"]),
        ])
        error = _error(asyncio.run(_collect(executor, plan)), "s_kegg")
        assert "tested the taxon table" in error and "s_marker" in error, error

    @pytest.mark.parametrize("marker_module, marker_params", [
        ("metabolome_marker", {"group_column": "group"}),   # the KO table: flags nothing at its thresholds
        ("microbiome_marker", {"group_column": "group"}),   # the taxon table
    ])
    def test_pathway_kegg_builds_the_foreground_from_the_grouping_variable(self, session, db_session, monkeypatch,
                                                                          marker_module, marker_params):
        seen = {}

        def fake(df, parameters=None, upstream_results=None, **kw):
            seen["upstream"] = [(u.get("step_id"), [r.get("feature") for r in u.get("significant_features", [])][:4])
                                for u in (upstream_results or [])]
            return {"pathways": []}

        monkeypatch.setattr("app.services.functional_analysis.run_pathway_analysis", fake)
        # the executor builds its module functions once per process and the
        # pathway_kegg wrapper closes over the service it imported then: make
        # it rebuild with the patched service
        monkeypatch.setattr(executor_module, "_MODULE_FUNCTIONS", {})
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        plan = ExecutionPlan(query="kegg", steps=[
            PlanStep(id="s_marker", module=marker_module, params=dict(marker_params), depends_on=[]),
            PlanStep(id="s_kegg", module="pathway_kegg", params={"group_column": "group"}, depends_on=["s_marker"]),
        ])
        events = asyncio.run(_collect(executor, plan))
        assert not _error(events, "s_marker"), _error(events, "s_marker")
        assert not _error(events, "s_kegg"), _error(events, "s_kegg")
        # the built-in Wilcoxon foreground is the only one carrying features, and they are KOs
        with_features = [u for u in seen["upstream"] if u[1]]
        assert len(with_features) == 1 and "built in" in with_features[0][0], seen
        assert all(f.startswith("K") for f in with_features[0][1]), seen

    def test_spatial_gradient_without_a_site_column_says_so(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        plan = ExecutionPlan(query="gradient", steps=[PlanStep(id="s1", module="spatial_gradient", params={}, depends_on=[])])
        error = _error(asyncio.run(_collect(executor, plan)), "s1")
        assert "no site_column was given (pass it as 'site_column')" in error and "Metadata columns: " in error, error


# ──────────────────────────────────────────────────────────────────────────────
# HUMAnN3: pathway abundance + metadata, nothing else
# ──────────────────────────────────────────────────────────────────────────────

class TestHumann3Pipeline:
    @pytest.fixture
    def session(self, client):
        return _session(client, [("humann3_pathabundance.tsv", "function", None),
                                 ("humann3_metadata.tsv", "metadata", None)])[0]

    def test_the_pages_get_the_pathway_table_as_the_feature_table(self, session, db_session):
        df = get_dataframe(session, db_session)
        assert df.shape == (15, 20) and "GLYCOLYSIS" in list(df.index)

    def test_the_agent_names_the_layer_for_what_it_is(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        assert mb is None and met.shape == (15, 20) and meta.shape == (20, 4)
        assert _layer_name(met, "metabolome") == "functional (pathway)"

    def test_omics_qc_does_not_call_the_pathways_a_metabolome(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        plan = ExecutionPlan(query="qc", steps=[PlanStep(
            id="s1", module="omics_qc", params={"batch_column": "Plaque"}, depends_on=[])])
        asyncio.run(_collect(executor, plan))
        result = executor.state["s1"]
        assert not result.get("error"), result.get("error")
        assert {r["layer"] for r in result["qc_table"]} == {"functional (pathway)"}
        prose = " ".join(t for t in result["report_text"] if "Engine:" not in t)
        assert "functional (pathway) sample(s)" in prose and "metabolome" not in prose

    def test_kegg_tells_a_pathway_table_apart_from_a_ko_table(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        plan = ExecutionPlan(query="kegg", steps=[PlanStep(id="s1", module="pathway_kegg", params={}, depends_on=[])])
        error = _error(asyncio.run(_collect(executor, plan)), "s1")
        assert "rows are pathway ids" in error and "humann_regroup_table" in error, error

    def test_a_refusal_names_the_table_for_what_it_is(self, session, db_session):
        mb, met, meta = _load_session_data(session, db_session)
        executor = WorkflowExecutor(session_id=session)
        executor.set_session_data(mb, met, meta)
        plan = ExecutionPlan(query="alpha", steps=[PlanStep(
            id="s1", module="microbiome_alpha", params={"group_column": "Bleeding"}, depends_on=[])])
        error = _error(asyncio.run(_collect(executor, plan)), "s1")
        assert "needs a microbiome table; this session has only a functional (pathway) table" in error, error


async def _collect(executor, plan):
    return [ev async for ev in executor.execute(plan)]


def _error(events, step_id):
    return str(next(((ev.payload or {}).get("error", "") for ev in events
                     if ev.step_id == step_id and ev.event_type == "step_error"), ""))
