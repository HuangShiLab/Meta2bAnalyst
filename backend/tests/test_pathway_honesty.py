"""pathway_kegg must be honest: real KO -> pathway map, KO-indexed features, a real foreground set.

Before 2026-12-19 the module ran the demo map unconditionally and assigned KOs
to features by a hash of the feature name -- in the agent path too.
"""
import json

import numpy as np
import pandas as pd
import pytest

import app.services.functional_analysis as fa
from app.services.functional_analysis import is_ko_feature, run_pathway_analysis

RNG = np.random.default_rng(3)


@pytest.fixture
def kegg(monkeypatch, tmp_path):
    """A small, deterministic KO -> pathway map standing in for the KEGG REST API."""
    pathway_a = [f"K{10000 + i:05d}" for i in range(20)]
    pathway_b = [f"K{20000 + i:05d}" for i in range(20)]
    other = [f"K{30000 + i:05d}" for i in range(160)]
    path_map = {"map00010": {"name": "Pathway A", "ko_list": pathway_a},
                "map00020": {"name": "Pathway B", "ko_list": pathway_b},
                "map99999": {"name": "Other", "ko_list": other}}
    calls = {"n": 0}

    def fake(force_refresh=False):
        calls["n"] += 1
        return {"_meta": {"source": "fixture", "fetched_at": 0.0}, **path_map}

    monkeypatch.setattr(fa, "kegg_link_ko_pathway", fake)
    monkeypatch.setattr(fa, "_KEGG_CACHE_DIR", tmp_path / "kegg")
    monkeypatch.setattr(fa, "_KEGG_CACHE_FILE", tmp_path / "kegg" / "ko_pathway_map.json")
    monkeypatch.setattr(fa, "_KEGG_LINK_CACHE", None)
    return {"map": path_map, "A": pathway_a, "B": pathway_b, "other": other, "calls": calls}


def _ko_table(kos, n=24):
    return pd.DataFrame(RNG.gamma(2, 1, (len(kos), n)), index=kos, columns=[f"S{i}" for i in range(n)])


def _taxon_table(n=12, m=24):
    return pd.DataFrame(RNG.gamma(2, 1, (n, m)), index=[f"g__Genus{i}" for i in range(n)],
                        columns=[f"S{i}" for i in range(m)])


class TestKoTyping:
    def test_is_ko_feature(self):
        assert is_ko_feature("K00001") == "K00001"
        assert is_ko_feature("ko:K00001") == "K00001"
        assert is_ko_feature("K00001|g__Bacteroides") == "K00001"
        assert is_ko_feature("g__Bacteroides") is None
        assert is_ko_feature("K1234") is None           # four digits only
        assert is_ko_feature("K000011") is None          # six digits


class TestHonestRefusals:
    def test_taxon_table_is_refused_with_an_explanation(self, kegg):
        with pytest.raises(ValueError, match="KO-indexed functional table"):
            run_pathway_analysis(_taxon_table(), parameters={"significant_features": ["g__Genus0"]})

    def test_no_foreground_is_refused(self, kegg):
        with pytest.raises(ValueError, match="no foreground set"):
            run_pathway_analysis(_ko_table(kegg["A"] + kegg["other"]))

    def test_metacyc_is_refused(self, kegg):
        with pytest.raises(ValueError, match="not implemented"):
            run_pathway_analysis(_ko_table(kegg["A"]), parameters={"pathway_db": "MetaCyc"})

    def test_unreachable_kegg_without_cache_is_an_error(self, kegg, monkeypatch):
        monkeypatch.setattr(fa, "kegg_link_ko_pathway", lambda force_refresh=False: (_ for _ in ()).throw(RuntimeError("KEGG REST request failed")))
        with pytest.raises(RuntimeError, match="KEGG REST request failed"):
            run_pathway_analysis(_ko_table(kegg["A"]), parameters={"significant_features": kegg["A"][:3]})


class TestRealEnrichment:
    def test_planted_enrichment_is_found_with_the_real_map(self, kegg):
        table = _ko_table(kegg["A"] + kegg["B"] + kegg["other"])
        foreground = kegg["A"][:12] + kegg["B"][:1] + kegg["other"][:5]       # pathway A depleted of the rest
        out = run_pathway_analysis(table, parameters={"significant_features": foreground})
        assert out["is_demo"] is False and out["engine"].startswith("KEGG REST")
        assert out["provenance"]["fidelity"] == "published database"
        assert out["foreground_source"] == "significant_features parameter"
        assert out["n_pathways_tested"] == 3
        top = out["enrichment_results"][0]
        assert top["pathway_name"] == "Pathway A" and top["padj"] < 0.05
        assert top["count"] == 12 and top["background_count"] == 20
        assert out["significant_pathways"][0]["pathway_name"] == "Pathway A"
        assert out["plot_data"]["bar_plot"]["data"] and out["plots"]["dot_plot"]["data"]
        assert any("exchangeable" in t for t in out["report_text"])
        json.dumps(out, default=str)

    def test_foreground_from_an_upstream_differential_step(self, kegg):
        table = _ko_table(kegg["A"] + kegg["other"])
        upstream = [{"step_id": "s1", "test_method": "microbiome_pcoa", "plot_data": {}},
                    {"step_id": "s2", "test_method": "aldex2",
                     "significant_features": [{"feature": k, "padj": 0.001} for k in kegg["A"][:14]]}]
        out = run_pathway_analysis(table, parameters={}, upstream_results=upstream)
        assert "upstream step s2 (aldex2)" in out["foreground_source"]
        assert out["n_significant_features"] == 14 and out["enrichment_results"][0]["pathway_name"] == "Pathway A"

    def test_suffixed_humann_style_ids(self, kegg):
        table = _ko_table([f"{k}|g__Bug" for k in kegg["A"]] + kegg["other"])
        out = run_pathway_analysis(table, parameters={"significant_features": [f"{k}|g__Bug" for k in kegg["A"][:15]]})
        assert out["n_ko_features"] == len(kegg["A"]) + len(kegg["other"])
        assert out["enrichment_results"][0]["pathway_name"] == "Pathway A"

    def test_nothing_planted_gives_no_significant_pathway(self, kegg):
        table = _ko_table(kegg["A"] + kegg["B"] + kegg["other"])
        fg = list(RNG.choice(kegg["A"] + kegg["B"] + kegg["other"], size=20, replace=False))
        out = run_pathway_analysis(table, parameters={"significant_features": fg})
        assert out["n_pathways_significant"] == 0


class TestDemoMode:
    def test_demo_is_flagged_and_deterministic(self):
        table = _taxon_table()
        a = run_pathway_analysis(table, parameters={"demo_mode": True})
        b = run_pathway_analysis(table, parameters={"demo_mode": True})
        assert a["is_demo"] is True and a["engine"] == "unvalidated::pathway_kegg_demo"
        assert "DEMO ONLY" in a["provenance"]["note"] and a["report_text"][0].startswith("DEMO")
        assert [r["pathway_id"] for r in a["enrichment_results"]] == [r["pathway_id"] for r in b["enrichment_results"]]


class TestKeggCache:
    def test_disk_cache_is_used_when_kegg_is_unreachable(self, monkeypatch, tmp_path):
        cache = tmp_path / "ko_pathway_map.json"
        good = {"map00010": {"name": "Pathway A", "ko_list": ["K10000", "K10001"]},
                "_meta": {"source": "KEGG REST API", "fetched_at": 1.0}}
        cache.write_text(json.dumps(good))
        monkeypatch.setattr(fa, "_KEGG_CACHE_DIR", tmp_path)
        monkeypatch.setattr(fa, "_KEGG_CACHE_FILE", cache)
        monkeypatch.setattr(fa, "_KEGG_LINK_CACHE", None)

        def boom(url):
            raise RuntimeError(f"KEGG REST request failed ({url})")

        monkeypatch.setattr(fa, "_kegg_get", boom)
        got = fa.kegg_link_ko_pathway()
        assert got["map00010"]["name"] == "Pathway A" and got["_meta"]["stale_cache"] is True

    def test_fresh_fetch_parses_links_and_writes_the_cache(self, monkeypatch, tmp_path):
        monkeypatch.setattr(fa, "_KEGG_CACHE_DIR", tmp_path)
        monkeypatch.setattr(fa, "_KEGG_CACHE_FILE", tmp_path / "ko_pathway_map.json")
        monkeypatch.setattr(fa, "_KEGG_LINK_CACHE", None)
        links = "".join(f"ko:K{10000 + 10 * i + j:05d}\tpath:ko{10 + i:05d}\n" for i in range(60) for j in range(10))
        names = "".join(f"ko{10 + i:05d}\tPathway {i}\n" for i in range(60))
        monkeypatch.setattr(fa, "_kegg_get", lambda url: links if "link" in url else names)
        got = fa.kegg_link_ko_pathway()
        assert len([k for k in got if k != "_meta"]) == 60 and got["ko00010"]["ko_list"] == [f"K{10000 + j:05d}" for j in range(10)]
        assert got["ko00010"]["name"] == "Pathway 0"
        assert (tmp_path / "ko_pathway_map.json").exists()


class TestAgentPath:
    @pytest.mark.asyncio
    async def test_foreground_comes_from_the_differential_step_of_the_plan(self, kegg):
        """Executor wiring: a KO table + a differential step -> real enrichment,
        with the foreground taken from that step (nothing is invented)."""
        from app.agent.executor import WorkflowExecutor
        from app.agent.planner import ExecutionPlan, PlanStep

        n = 40
        group = np.array(["case"] * 20 + ["control"] * 20)
        a_part = RNG.normal(5.0, 0.5, (10, n)) + 6.0 * (group == "case")       # 10 pathway-A KOs elevated in case
        rest = np.vstack([RNG.normal(5.0, 0.5, (10, n)), RNG.normal(5.0, 0.5, (len(kegg["other"]), n))])
        values = np.vstack([a_part, rest])
        mb = pd.DataFrame(values, index=kegg["A"] + kegg["other"], columns=[f"S{i}" for i in range(n)])
        md = pd.DataFrame({"Group": group}, index=mb.columns)
        plan = ExecutionPlan(query="ko table: differential KOs then KEGG pathway", estimated_time="", steps=[
            PlanStep(id="s1", module="microbiome_marker", params={"group_column": "Group"}, depends_on=[]),
            PlanStep(id="s2", module="pathway_kegg", params={}, depends_on=["s1"]),
        ])
        ex = WorkflowExecutor(session_id="pathway-agent-path")
        ex.set_session_data(mb, None, md)
        events = {}
        async for ev in ex.execute(plan):
            if ev.step_id:
                events[ev.step_id] = ev.to_dict()
        assert events["s1"]["event_type"] == "step_complete", events["s1"]["payload"]
        assert events["s2"]["event_type"] == "step_complete", events["s2"]["payload"]
        out = ex.get_result("s2")
        assert out["engine"].startswith("KEGG REST") and out["is_demo"] is False
        assert "upstream step s1 (microbiome_marker)" in out["foreground_source"]
        assert out["enrichment_results"][0]["pathway_name"] == "Pathway A"
        assert out["enrichment_results"][0]["padj"] < 0.05

    @pytest.mark.asyncio
    async def test_taxon_table_fails_honestly_in_the_agent_path(self):
        from app.agent.executor import WorkflowExecutor
        from app.agent.planner import ExecutionPlan, PlanStep

        mb = _taxon_table()
        md = pd.DataFrame({"Group": ["a", "b"] * 12}, index=mb.columns)
        plan = ExecutionPlan(query="genera: pathway", estimated_time="", steps=[
            PlanStep(id="s1", module="pathway_kegg", params={}, depends_on=[]),
        ])
        ex = WorkflowExecutor(session_id="pathway-agent-refusal")
        ex.set_session_data(mb, None, md)
        events = {}
        async for ev in ex.execute(plan):
            if ev.step_id:
                events[ev.step_id] = ev.to_dict()
        assert events["s1"]["event_type"] == "step_error"
        assert "KO-indexed functional table" in str(events["s1"]["payload"].get("error"))
