"""Protocol + method selector regression.

The eight-step multi-omics protocol (``app/agent/protocols/``) is a
literature-grounded analysis order with a platform mapping. Three things are
pinned here:

1. **Provenance.** The eight steps, the four research questions, the
   quick-reference table and the five pitfalls are quoted from the Chinese
   reading guide to Muller, Bamberger & Borenstein (Nat. Microbiol. 2026).
   The review itself has no numbered protocol, so nothing in the protocol may
   attribute one to it, and the table rows must stay verbatim.
2. **Registry parity.** Every module a protocol row points at is registered
   and the fidelity shown is the module's own declaration; every planner
   alternative for a not-provided method is a registered module with a
   ready-made query the rule engine really answers.
3. **Planner behaviour.** Asking for the protocol plans it and a method named
   alongside is added, not substituted; naming a method the platform does not
   run is refused with what it would need; a method-choice question gets the
   selector's rows in the plan notes. Ordinary words (mint tea, jive, palm)
   are never mistaken for the tools.

No LLM calls are made anywhere in this file.
"""
import asyncio
import copy
import json
import re

import pandas as pd
import pytest

from app.agent.module_registry import MODULE_REGISTRY
from app.agent.planner import (
    ANALYSIS_TEMPLATES,
    UNAVAILABLE_METHODS,
    _ALTERNATIVE_QUERIES,
    _named_unavailable_methods,
    AnalysisPlanner,
)
from app.agent.protocols import (
    DEFAULT_PROTOCOL,
    FIDELITY_LABELS_ZH,
    ProtocolError,
    get_protocol,
    list_protocols,
    protocol_notes_for_plan,
    select_methods,
    validate_protocol,
)

# ── the reading guide, verbatim ────────────────────────────────────────────

GUIDE_TABLE = [
    ("两组学整体相关吗？", ["Mantel", "Procrustes"], "整体一致性与显著性"),
    ("哪些菌与哪些代谢物相关？", ["Spearman", "HAllA", "WGCNA"], "候选关联与网络模块"),
    ("多组学共享什么变化？", ["sPLS", "CCA", "MOFA+"], "共同变化因素"),
    ("能用菌群预测代谢物吗？", ["MelonnPan", "mmvec", "MiMeNet"], "预测代谢物水平"),
    ("哪类数据最能区分疾病？", ["PERMANOVA", "单组学预测模型"], "数据层贡献与对照"),
    ("合并数据能提高疾病预测吗？", ["早期/晚期整合", "DIABLO"], "多组学模型与标志物"),
    ("患者能分成不同亚型吗？", ["SNF", "iCluster", "MOGONET"], "样本亚群"),
    ("微生物可能生产哪种代谢物？", ["MIMOSA", "AMON", "Anansi"], "有代谢知识支持的候选联系"),
    ("DNA与RNA反映的活性有什么差别？", ["MIntO", "匹配基因目录分析"], "校正后的微生物表达变化"),
    ("有多年或多时间点数据怎么办？", ["timeOmics", "MEFISTO"], "时间动态与共同变化模式"),
]

GUIDE_STEP_GOALS = [
    "每一层数据是否来自同一个人、同一时间点、相同或明确对应的样本类型？不同时间或不同组织的数据需要单独标注。",
    "微生物数据检查测序深度、宿主污染、低丰度特征；代谢组检查缺失值、仪器漂移、批次差异；宿主表达检查组织类型和测序批次。",
    "分别展示菌群组成、代谢物变化、宿主相关变化及其与疾病的关系。这一步能判断哪一层最有信息量。",
    "先用 Mantel、Procrustes 或 MOFA+ 等方法判断不同数据层是否存在共同变化。",
    "用合适的回归和关联方法筛选候选关系，控制年龄、性别、药物、饮食、研究批次等因素，并做多重检验校正。",
    "预测疾病可比较单组学与整合模型；寻找亚群可考虑 SNF 或 iCluster。必须保留独立测试或稳定性验证。",
    "把候选菌的基因、代谢反应与实测代谢物连接起来，使用 MIMOSA、Anansi、通路数据库等提高解释深度。",
    "重点候选可通过分离培养、代谢物定量、菌株接种、基因功能实验或动物模型验证。",
]

GUIDE_PITFALLS = [
    "丰度是相对值",
    "数据维度远多于样本数",
    "多组学批次不一定相同",
    "药物、饮食和疾病严重程度可能同时影响多层数据",
    "统计中介分析仍需因果假设",
]

GUIDE_CAVEAT = ("上述工具的适用条件还取决于样本量、缺失值、数据分布、计算资源和研究设计。"
                 "表格是一个选型起点，不能替代实际的软件文档与方法验证。")

#: methods the review / its guide name that the platform documents as not
#: provided. NEMO is absent on purpose: the review's text never mentions it.
NOT_PROVIDED = {
    "MOGONET", "MintTea", "Cooperative learning", "JIVE", "CIA", "MIMOSA2 (full)", "AMON",
    "Anansi database", "MMETHANE", "MIntO", "Metaproteogenomics",
    "iCluster+ / iClusterBayes", "Spectrum / I-SVVS / MANAclust / SNMF / NMFGOT",
    "timeOmics", "PALM",
}


def _rule_plan(query, metadata=None, available_data=None, files=None):
    """Rule-based plan with no LLM, for a session holding both omics layers."""
    context = {
        "session_files": files or ["microbiome.csv", "metabolome.csv", "metadata.csv"],
        "metadata": metadata if metadata is not None else pd.DataFrame(
            {"Group": ["A", "B"] * 12}, index=[f"S{i}" for i in range(24)]),
    }
    if available_data is not None:
        context["available_data"] = available_data
    return asyncio.run(AnalysisPlanner(use_llm=False).plan(query, context=context))


def _modules(plan):
    return [s.module for s in plan.steps]


class TestProtocolFile:
    def test_default_protocol_loads_with_the_eight_steps(self):
        proto = get_protocol()
        assert proto["id"] == DEFAULT_PROTOCOL
        assert [s["n"] for s in proto["steps"]] == list(range(1, 9))
        assert len(proto["pitfalls"]) == 5
        assert len(proto["method_table"]["rows"]) == 10
        assert len(proto["questions"]) == 4

    def test_step_goals_are_the_guide_verbatim(self):
        proto = get_protocol()
        assert [s["goal_zh"] for s in proto["steps"]] == GUIDE_STEP_GOALS
        assert [p["zh"] for p in proto["pitfalls"]] == GUIDE_PITFALLS
        assert proto["method_table"]["note_zh"] == GUIDE_CAVEAT

    def test_quick_reference_table_is_the_guide_verbatim(self):
        rows = get_protocol()["method_table"]["rows"]
        got = [(r["question_zh"], r["methods"], r["output_zh"]) for r in rows]
        assert got == GUIDE_TABLE

    def test_the_eight_steps_are_attributed_to_the_reading_guide(self):
        proto = get_protocol()
        blob = json.dumps(proto, ensure_ascii=False)
        assert "practical protocol" not in blob
        assert proto["source"]["paper"]["doi"] == "10.1038/s41564-026-02328-0"
        assert "mp.weixin.qq.com" in proto["source"]["guide"]["url"]
        assert "正文没有编号" in proto["source"]["guide"]["note_zh"]

    def test_not_provided_list_matches_the_source(self):
        proto = get_protocol()
        assert {e["method"] for e in proto["unavailable"]} == NOT_PROVIDED
        assert "NEMO" not in json.dumps(proto, ensure_ascii=False)
        # the host-layer clause of step 2 is kept verbatim and scoped
        step2 = proto["steps"][1]
        assert "宿主表达检查组织类型和测序批次" in step2["goal_zh"]
        assert "平台之外" in step2["scope_zh"]

    def test_not_provided_methods_carry_verified_references(self):
        # every DOI written for a not-provided method was looked up at Crossref
        verified = {
            "10.1038/s41467-021-23774-w", "10.1038/s41467-024-46888-3",
            "10.1073/pnas.2202113119", "10.1214/12-AOAS597",
            "10.1111/j.1365-2427.1994.tb01741.x", "10.1093/bioinformatics/btac003",
            "10.1186/s12859-019-3176-8", "10.1186/s40168-025-02270-z",
            "10.3389/fbinf.2022.846922", "10.1073/pnas.1208949110",
            "10.1093/biostatistics/kxx017", "10.1093/bioinformatics/btz704",
            "10.1093/bib/bbaf132", "10.1016/j.celrep.2021.108975",
            "10.1093/bioinformatics/btab664", "10.1128/msystems.01105-20",
            "10.48550/arXiv.2305.10832",  # arXiv DOIs are registered with DataCite
        }
        for entry in get_protocol()["unavailable"]:
            if entry["method"] == "Metaproteogenomics":
                # the review cites several papers, there is no single method paper
                assert "reference" not in entry
                continue
            dois = set(re.findall(r"10\.\d{4,9}/[^\s;)]+", entry.get("reference", "")))
            assert dois, entry
            assert dois <= verified, (entry["method"], dois - verified)
        # the reference travels through the selector and the API payload
        out = select_methods("MOGONET")
        entry = next(e for e in out["not_provided"] if e["method"] == "MOGONET")
        assert "10.1038/s41467-021-23774-w" in entry["reference"]

    def test_every_module_the_protocol_names_is_registered(self):
        proto = get_protocol()
        for step in proto["steps"]:
            for card in step["platform"]:
                assert card["module"] in MODULE_REGISTRY, (step["id"], card)
        for row in proto["method_table"]["rows"]:
            for entry in row["platform"]:
                if "module" in entry:
                    assert entry["module"] in MODULE_REGISTRY, entry
                else:
                    assert entry["playbook"], entry

    def test_fidelity_shown_is_the_module_s_own_declaration(self):
        for row in get_protocol()["method_table"]["rows"]:
            for entry in row["platform"]:
                if "module" not in entry:
                    continue
                spec = MODULE_REGISTRY[entry["module"]]
                assert entry["fidelity"] == (spec.fidelity or "")
                assert entry["fidelity_zh"] in set(FIDELITY_LABELS_ZH.values()) | {""}

    def test_protocol_playbooks_exist(self):
        from app.agent.playbooks import get_playbook

        for entry in get_protocol()["playbooks"]:
            pb = get_playbook(entry["id"])
            assert pb["protocol"] == DEFAULT_PROTOCOL
            assert pb["protocol_steps"] == entry["steps"]

    def test_unknown_protocol_is_an_error(self):
        with pytest.raises(ProtocolError, match="Unknown protocol"):
            get_protocol("no_such_protocol")

    def test_validate_rejects_an_unregistered_module(self):
        proto = copy.deepcopy(get_protocol())
        proto["method_table"]["rows"][0]["platform"][0]["module"] = "not_a_module"
        with pytest.raises(ProtocolError, match="unknown module 'not_a_module'"):
            validate_protocol(proto)

    def test_cards_list_playbooks(self):
        cards = {c["id"]: c for c in list_protocols()}
        assert cards[DEFAULT_PROTOCOL]["n_steps"] == 8
        assert {p["id"] for p in cards[DEFAULT_PROTOCOL]["playbooks"]} == {
            "multiomics_protocol_core", "multiomics_protocol_prediction",
            "multiomics_protocol_subtyping", "multiomics_protocol_knowledge"}
        assert all(p["available"] for p in cards[DEFAULT_PROTOCOL]["playbooks"])


class TestMethodSelector:
    def test_empty_question_returns_the_whole_table_unmatched(self):
        out = select_methods("")
        assert out["matched"] is False
        assert len(out["rows"]) == 10
        assert all(r["score"] == 0 for r in out["rows"])

    def test_prediction_question_selects_the_prediction_row_first(self):
        out = select_methods(
            "which method should I use to check whether the microbiome predicts metabolites?")
        assert out["matched"] is True
        top = out["rows"][0]
        assert top["question_zh"] == "能用菌群预测代谢物吗？"
        assert [e["module"] for e in top["platform"]] == ["melonnpan", "mmvec", "mimenet"]
        assert "caution_zh" in top and "测量值" in top["caution_zh"]

    @pytest.mark.parametrize("question", [
        "患者能分成不同亚型吗？用什么方法",
        "Can patients be divided into subtypes? Which tools?",
        "用 SNF 做患者分型",
    ])
    def test_subtype_question(self, question):
        out = select_methods(question)
        assert out["rows"][0]["question_zh"] == "患者能分成不同亚型吗？"
        assert {e["method"] for e in out["not_provided"]} >= {"MOGONET"}
        assert "multiomics_protocol_subtyping" in [p["id"] for p in out["playbooks"]]

    def test_time_course_row_names_the_longitudinal_playbook(self):
        out = select_methods("time course, several years of sampling")
        assert out["rows"][0]["question_zh"] == "有多年或多时间点数据怎么办？"
        ids = [p["id"] for p in out["playbooks"]]
        assert "longitudinal_multiomics" in ids
        assert {e["method"] for e in out["not_provided"]} == {"timeOmics", "PALM"}

    def test_short_ascii_tags_do_not_fire_inside_other_words(self):
        assert select_methods("mcca of the mocfa model")["matched"] is False
        assert select_methods("microrna differential analysis")["matched"] is False

    def test_row_without_platform_module_says_so(self):
        out = select_methods("DNA与RNA反映的活性有什么差别？")
        assert out["matched"] is True
        row = out["rows"][0]
        assert row["platform"] == []
        assert {e["method"] for e in row["not_provided"]} == {"MIntO", "宏蛋白质基因组学"}

    def test_selector_returns_rows_never_a_plan(self):
        out = select_methods("mantel")
        assert "steps" not in out and "plan" not in out
        assert set(out) >= {"protocol", "rows", "not_provided", "playbooks", "note_zh"}

    def test_plan_notes_for_a_question_without_a_matching_row(self):
        assert protocol_notes_for_plan("make it look nice") == []
        notes = protocol_notes_for_plan("多组学分析应该用什么方法？")
        assert len(notes) == 1 and "method-selector" in notes[0]


class TestProtocolAPI:
    def test_protocols_are_listed(self, client):
        res = client.get("/api/v1/agent/protocols")
        assert res.status_code == 200
        body = res.json()
        assert body["total"] >= 1
        assert DEFAULT_PROTOCOL in [p["id"] for p in body["protocols"]]

    def test_protocol_detail_joins_the_registry(self, client):
        res = client.get(f"/api/v1/agent/protocols/{DEFAULT_PROTOCOL}")
        assert res.status_code == 200
        body = res.json()
        assert len(body["steps"]) == 8 and len(body["method_table"]["rows"]) == 10
        row = body["method_table"]["rows"][0]
        assert row["platform"][0]["module"] == "mantel_test"
        assert row["platform"][0]["fidelity"] == MODULE_REGISTRY["mantel_test"].fidelity
        assert "engines_here" not in body

    def test_unknown_protocol_is_404(self, client):
        assert client.get("/api/v1/agent/protocols/nope").status_code == 404

    def test_method_selector_endpoint(self, client):
        res = client.get("/api/v1/agent/method-selector", params={"q": "患者能分成不同亚型吗"})
        assert res.status_code == 200
        body = res.json()
        assert body["matched"] is True
        assert [e["module"] for e in body["rows"][0]["platform"]] == ["snf", "icluster"]
        assert "MOGONET" in [e["method"] for e in body["not_provided"]]
        assert body["note_zh"] == GUIDE_CAVEAT

    def test_method_selector_without_a_question(self, client):
        body = client.get("/api/v1/agent/method-selector").json()
        assert body["matched"] is False and len(body["rows"]) == 10


class TestPlannerProtocolTemplate:
    @pytest.mark.parametrize("query", [
        "按八步协议分析宏基因组和代谢组",
        "Run the eight-step multi-omics protocol on my metagenome and metabolome",
        "按 Muller 2026 的协议分析宏基因组和代谢组",
        "先检查整体跨组学关联，再定位具体的菌和代谢物",
    ])
    def test_asking_for_the_protocol_plans_steps_1_to_5(self, query):
        plan = _rule_plan(query)
        mods = _modules(plan)
        assert plan.clarification_needed is False
        for module in ("data_validator", "sample_linkage", "omics_qc", "mantel_test",
                       "partial_mantel", "procrustes", "mofa", "adjusted_association",
                       "halla", "mmvec", "report_generator"):
            assert module in mods, (query, module)
        assert any("Matched template: protocol_multiomics" in n for n in plan.notes)
        assert all(s.description for s in plan.steps)
        assert any(s.description.startswith("八步协议 · 第 4 步") for s in plan.steps)

    def test_a_method_named_alongside_is_added_not_substituted(self):
        plan = _rule_plan("按八步协议分析，重点用 mmvec 定位菌和代谢物")
        mods = _modules(plan)
        assert "mmvec" in mods and "sample_linkage" in mods and "mantel_test" in mods
        assert not any("siblings dropped" in n for n in plan.notes)

    def test_protocol_notes_point_at_the_playbooks_and_selector(self):
        notes = _rule_plan("按八步协议分析").notes
        assert any("multiomics_protocol_subtyping" in n for n in notes)
        assert any("GET /agent/method-selector" in n for n in notes)
        # the review is never credited with a numbered protocol
        assert any("The review itself has no numbered protocol" in n for n in notes)

    def test_single_omics_session_keeps_only_what_can_run(self):
        plan = _rule_plan("按八步协议分析", available_data="microbiome_only")
        mods = _modules(plan)
        assert "sample_linkage" in mods and "microbiome_pcoa" in mods
        assert "mantel_test" not in mods and "mmvec" not in mods and "layer_association" not in mods

    def test_a_request_that_lists_its_own_steps_is_not_the_protocol(self):
        for query in ("第一步做 PCoA，第二步 PERMANOVA",
                      "step by step: PCoA, then PERMANOVA"):
            plan = _rule_plan(query)
            assert "sample_linkage" not in _modules(plan), query
            assert not any("protocol_multiomics" in n for n in plan.notes), query

    def test_a_temporal_order_question_is_not_the_protocol(self):
        plan = _rule_plan("按时间顺序分析菌群变化")
        assert not any("protocol_multiomics" in n for n in plan.notes)


class TestPlannerMethodChoice:
    def test_advisory_plan_carries_the_selector_rows(self):
        plan = _rule_plan(
            "which method should I use to check whether the microbiome predicts metabolites?")
        assert _modules(plan) == ["data_validator"]
        assert any(n.startswith("Method selector - 能用菌群预测代谢物吗？") for n in plan.notes)
        assert any("melonnpan" in n and "mimenet" in n for n in plan.notes)
        assert any("Advisory request" in n for n in plan.notes)

    def test_generic_multi_omics_advice_points_at_the_table(self):
        notes = _rule_plan("多组学分析应该用什么方法？").notes
        assert any("GET /agent/method-selector" in n for n in notes)


class TestNotProvidedMethods:
    def test_every_alternative_is_a_registered_module_with_a_working_query(self):
        for name, spec in UNAVAILABLE_METHODS.items():
            for alt in spec["alternatives"]:
                assert alt in MODULE_REGISTRY, (name, alt)
                assert alt in _ALTERNATIVE_QUERIES, (name, alt)
        for module, (_label, query) in _ALTERNATIVE_QUERIES.items():
            assert module in MODULE_REGISTRY, module
            plan = _rule_plan(query)
            assert module in _modules(plan), (module, query, _modules(plan))

    @pytest.mark.parametrize("query, expected", [
        ("用 MOGONET 给患者分型", ["MOGONET"]),
        ("用 iClusterBayes 做多组学聚类", ["iCluster+ / iClusterBayes"]),
        ("用 MIntO 比较 DNA 和 RNA", ["MIntO"]),
        ("Run JIVE on the microbiome and metabolome", ["JIVE"]),
        ("Run PALM on my longitudinal multi-omics data", ["PALM"]),
        ("用 timeOmics 分析纵向多组学", ["timeOmics"]),
        ("MintTea 整合菌群和代谢组找标志物", ["MintTea"]),
        ("run MMETHANE on the paired profiles", ["MMETHANE"]),
        ("co-inertia analysis of microbiome and metabolome", ["CIA"]),
        ("Run AMON on the metabolite table", ["AMON"]),
    ])
    def test_naming_an_unprovided_method_is_refused_with_its_needs(self, query, expected):
        assert _named_unavailable_methods(query) == expected
        spec = UNAVAILABLE_METHODS[expected[0]]
        assert spec.get("needs"), expected

    def test_mogonet_alone_is_a_clarification_with_alternatives(self):
        plan = _rule_plan("用 MOGONET 给患者分型")
        assert plan.steps == [] and plan.clarification_needed
        assert plan.unavailable_methods == ["MOGONET"]
        assert "PyTorch" in plan.notes[0] and "nothing was planned in its place" in plan.notes[0]
        assert any("SNF" in s["label"] for s in plan.suggestions)
        assert any("iCluster" in s["label"] for s in plan.suggestions)

    def test_a_named_alternative_runs_next_to_the_refusal(self):
        plan = _rule_plan("用 MOGONET 和 SNF 给患者分型")
        assert _modules(plan) == ["data_validator", "snf"]
        assert plan.unavailable_methods == ["MOGONET"]
        assert any("MOGONET is not available" in n and "not substituted" in n for n in plan.notes)

    def test_icluster_extensions_are_not_silently_the_base_model(self):
        plan = _rule_plan("用 iClusterBayes 做多组学聚类")
        assert plan.steps == [] and "icluster" not in _modules(plan)
        assert any("iCluster" in s["label"] for s in plan.suggestions)

    def test_no_module_answers_dna_rna(self):
        plan = _rule_plan("用 MIntO 比较 DNA 和 RNA")
        assert plan.steps == []
        assert "no registered module answers this" in plan.notes[0]
        assert "metagenome + metatranscriptome" in plan.notes[0]

    @pytest.mark.parametrize("query", [
        "mint tea intervention study: find differential taxa",
        "the results don't jive with the literature, find differential taxa",
        "palm oil intervention, find differential taxa",
        "cooperative learning between labs, alpha diversity",
    ])
    def test_ordinary_words_are_not_mistaken_for_tools(self, query):
        assert _named_unavailable_methods(query) == []
        plan = _rule_plan(query)
        assert plan.unavailable_methods == [], query
        assert _modules(plan), query

    def test_mimosa_and_anansi_map_to_registered_modules_not_to_the_refusal_list(self):
        assert "MIMOSA2" not in UNAVAILABLE_METHODS and "Anansi" not in UNAVAILABLE_METHODS
        assert "metabolic_contribution" in _modules(_rule_plan("Run MIMOSA on the profiles"))
        assert "knowledge_linked_association" in _modules(
            _rule_plan("Run Anansi with my biochemical link table"))

    def test_existing_refusals_are_unchanged(self):
        plan = _rule_plan("Estimate a FlashWeave network")
        assert plan.unavailable_methods == ["FlashWeave"]
        assert ("FlashWeave is not available to the agent (registered alternatives: "
                "spiec_easi, network_sparcc).") in plan.notes[0]
