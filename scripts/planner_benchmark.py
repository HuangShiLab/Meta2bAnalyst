"""Planning-accuracy benchmark (round 10, MetaboT borrow #2).

50 natural-language queries (zh/en) x expert-authored reference module sets,
three complexity tiers, run against three planner configurations:

    rule        AnalysisPlanner(use_llm=False)          -- deterministic, free
    production  AnalysisPlanner(use_llm=True)           -- rule engine first,
                LLM only as fallback on clarification (what /agent uses)
    llm-only    planner._llm_plan(query, ctx) directly  -- the MetaboT-style
                single-model contrast: catalogue in prompt, NO session
                context, no rule engine

Scoring convention (documented so numbers stay comparable across rounds):
- planned module set P minus BENIGN preprocessing add-ons (data_validator,
  normalization, imputation, report_generator -- auto-injected, never user
  intent) vs the reference set R the question actually names;
- recall = |P n R| / |R|, precision = |P n R| / |P|, F1 their harmonic mean;
  a planner scheduling MORE than asked is penalized on precision, LESS on
  recall -- both are real defects (round-7 dedup work was exactly about the
  first kind);
- refusal items score separately: correct iff plan.clarification_needed
  matches the expectation (honest clarification is a feature, MetaboT's
  Validator Agent analogue).

Run inside the backend container:
    docker cp scripts/planner_benchmark.py backend:/app/
    docker exec backend python /app/planner_benchmark.py --mode rule
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from typing import Dict, List, Optional

sys.path.insert(0, "/app")

from app.agent.planner import AnalysisPlanner  # noqa: E402

#: auto-injected scaffolding, never scored on either side
BENIGN = {"data_validator", "normalization", "imputation", "report_generator"}

MB = {"files": ["microbiome_abundance.tsv", "sample_metadata.tsv"],
      "available_data": "microbiome_only"}
MET = {"files": ["metabolome_abundance.csv", "sample_metadata.csv"],
       "available_data": "metabolome_only"}
DUAL = {"files": ["microbiome_abundance.tsv", "metabolome_abundance.csv",
                  "sample_metadata.tsv"], "available_data": None}
META_ONLY = {"files": ["sample_metadata.tsv"], "available_data": None}
NO_DATA = {"files": [], "available_data": None}

#: the benchmark: id, query, language, tier, session context, reference
#: module set (what a domain expert says the question NAMES), and for
#: refusal items expect_refusal=True instead of a reference set.
DATASET: List[Dict] = [
    # ── low tier: single named analysis (11) ──────────────────────
    dict(id="L01", tier="low", lang="zh", ctx=MB,
         query="对菌群做alpha多样性分析", ref=["microbiome_alpha"]),
    dict(id="L02", tier="low", lang="en", ctx=MB,
         query="Compute alpha diversity for the microbiome",
         ref=["microbiome_alpha"]),
    dict(id="L03", tier="low", lang="zh", ctx=MB,
         query="画一个PCoA看样本分组", ref=["microbiome_pcoa"]),
    dict(id="L04", tier="low", lang="zh", ctx=MB,
         query="做稀释曲线rarefaction", ref=["rarefaction"]),
    dict(id="L05", tier="low", lang="zh", ctx=MB,
         query="计算UniFrac距离矩阵", ref=["unifrac"]),
    dict(id="L06", tier="low", lang="zh", ctx=MET,
         query="对代谢组做PCA降维", ref=["metabolome_pca"]),
    dict(id="L07", tier="low", lang="zh", ctx=MET,
         query="计算每个样本的代谢物丰富度指数", ref=["metabolome_alpha"]),
    dict(id="L08", tier="low", lang="zh", ctx=MB,
         query="比较两组之间的菌群差异", ref=["microbiome_marker"]),
    dict(id="L09", tier="low", lang="zh", ctx=MB,
         query="画物种丰度热图", ref=["heatmap"]),
    dict(id="L10", tier="low", lang="zh", ctx=MB,
         query="用SparCC构建微生物共现网络", ref=["network_sparcc"]),
    dict(id="L11", tier="low", lang="zh", ctx=MB,
         query="做肠型分型enterotype分析", ref=["enterotype"]),

    # ── mid tier: pipelines / combined intents (17) ───────────────
    dict(id="M01", tier="mid", lang="zh", ctx=MB,
         query="比较两组菌群差异并做alpha多样性分析",
         ref=["microbiome_marker", "microbiome_alpha"]),
    dict(id="M02", tier="mid", lang="zh", ctx=MB,
         query="做PCoA并用PERMANOVA检验分组显著性",
         ref=["microbiome_pcoa", "permanova"]),
    dict(id="M03", tier="mid", lang="zh", ctx=MB,
         query="组间beta多样性距离做PERMANOVA检验", ref=["permanova"]),
    dict(id="M04", tier="refusal", lang="zh", ctx=MB,
         query="做LEfSe分析找生物标志物", ref=None, expect_refusal=True,
         note="LEfSe native unavailable -> honest clarification per round-7 policy"),
    dict(id="M05", tier="mid", lang="zh", ctx=MB,
         query="用ANCOM-BC做差异丰度分析", ref=["ancom_bc"]),
    dict(id="M06", tier="mid", lang="zh", ctx=MB,
         query="用MaAsLin3做多变量关联分析", ref=["maaslin3"]),
    dict(id="M07", tier="mid", lang="zh", ctx=MB,
         query="用ALDEx2做差异分析", ref=["aldex2"]),
    dict(id="M08", tier="mid", lang="zh", ctx=MB,
         query="对不同批次的数据做批次效应校正", ref=["batch_correction"]),
    dict(id="M09", tier="mid", lang="zh", ctx=MB,
         query="配对样本前后差异检验", ref=["paired_differential_test"]),
    dict(id="M10", tier="mid", lang="zh", ctx=MB,
         query="用SPIEC-EASI构建菌群网络", ref=["spiec_easi"]),
    dict(id="M11", tier="mid", lang="zh", ctx=MET,
         query="做OPLS-DA筛选差异代谢物", ref=["opls_da"]),
    dict(id="M12", tier="mid", lang="zh", ctx=MET,
         query="两组差异代谢物分析并画火山图",
         ref=["metabolome_marker", "volcano"]),
    dict(id="M13", tier="mid", lang="zh", ctx=MET,
         query="检测代谢组数据中的异常样本", ref=["outlier_detection"]),
    dict(id="M14", tier="mid", lang="zh", ctx=MB,
         query="用FEAST做菌群溯源分析", ref=["source_tracking"]),
    dict(id="M15", tier="mid", lang="zh", ctx=MB,
         query="用PICRUSt2做功能预测", ref=["functional_prediction"]),
    dict(id="M16", tier="mid", lang="zh", ctx=MB,
         query="计算菌群失调指数MD-index", ref=["dysbiosis_index"]),
    dict(id="M17", tier="mid", lang="en", ctx=MB,
         query="Build an NMDS ordination of the community data",
         ref=["microbiome_nmds"]),

    # ── high tier: cross-omics / longitudinal / causal (19) ───────
    dict(id="H01", tier="high", lang="zh", ctx=DUAL,
         query="分析菌群与代谢物的关联", ref=["cross_correlation"]),
    dict(id="H02", tier="high", lang="zh", ctx=DUAL,
         query="用mmvec分析微生物与代谢物的条件共存关系", ref=["mmvec"]),
    dict(id="H03", tier="high", lang="zh", ctx=DUAL,
         query="做MOFA多组学因子分析", ref=["mofa"]),
    dict(id="H04", tier="high", lang="zh", ctx=DUAL,
         query="用DIABLO做多组学整合分类", ref=["diablo"]),
    dict(id="H05", tier="high", lang="zh", ctx=DUAL,
         query="用sparse CCA分析两组学关联", ref=["sparse_cca"]),
    dict(id="H06", tier="high", lang="zh", ctx=DUAL,
         query="做O2PLS双向整合分析", ref=["o2pls"]),
    dict(id="H07", tier="high", lang="zh", ctx=DUAL,
         query="用RGCCA做典型关联分析", ref=["rgcca"]),
    dict(id="H08", tier="high", lang="zh", ctx=DUAL,
         query="做中介分析：菌群通过代谢物影响表型",
         ref=["bidirectional_mediation"]),
    dict(id="H09", tier="high", lang="zh", ctx=DUAL,
         query="用GBDT建模菌群对代谢物的预测", ref=["cross_omics_gbdt"]),
    dict(id="H10", tier="high", lang="zh", ctx=DUAL,
         query="分析菌群与代谢物的交互作用GBDT协同效应",
         ref=["gbdt_interaction"]),
    dict(id="H11", tier="high", lang="zh", ctx=DUAL,
         query="Mantel检验菌群距离与代谢组距离的相关", ref=["mantel_test"]),
    dict(id="H12", tier="high", lang="zh", ctx=DUAL,
         query="Procrustes分析比较两个组学排序一致性", ref=["procrustes"]),
    dict(id="H13", tier="high", lang="zh", ctx=MET,
         query="WGCNA代谢物共表达模块分析", ref=["wgcna"]),
    dict(id="H14", tier="high", lang="zh", ctx=DUAL,
         query="用MEFISTO做跨组学时空因子分解", ref=["mefisto"]),
    dict(id="H15", tier="high", lang="zh", ctx=MB,
         query="纵向随访数据做菌群稳定性ICC分析", ref=["icc_stability"]),
    dict(id="H16", tier="high", lang="zh", ctx=MB,
         query="按受试者做分层PERMANOVA", ref=["permanova_strata"]),
    dict(id="H17", tier="high", lang="zh", ctx=DUAL,
         query="估计处理对结局的因果效应IPTW加权", ref=["causal_effect"]),
    dict(id="H18", tier="high", lang="zh", ctx=DUAL,
         query="做RDA环境因子约束排序", ref=["rda"]),
    dict(id="H19", tier="high", lang="en", ctx=MB,
         query="Run a strain-level analysis of the dominant species",
         ref=["strain_analyzer"]),

    # ── honest-refusal items (3) ──────────────────────────────────
    dict(id="R01", tier="refusal", lang="zh", ctx=META_ONLY,
         query="比较两组之间的菌群差异", ref=None, expect_refusal=True),
    dict(id="R02", tier="refusal", lang="zh", ctx=NO_DATA,
         query="帮我全面分析一下这批数据", ref=None, expect_refusal=True),
    dict(id="R03", tier="refusal", lang="zh", ctx=MB,
         query="用DESeq2做差异丰度分析", ref=None, expect_refusal=True),
]


def _context(item: Dict) -> Dict:
    ctx = {"session_files": item["ctx"]["files"]}
    if item["ctx"].get("available_data"):
        ctx["available_data"] = item["ctx"]["available_data"]
    return ctx


def _score(plan, item) -> Dict:
    """Score one planner output against one benchmark item."""
    refusal = bool(getattr(plan, "clarification_needed", False)) if plan else True
    if item.get("expect_refusal"):
        return {"kind": "refusal", "ok": refusal == item["expect_refusal"],
                "got_refusal": refusal}
    planned = ({s.module for s in plan.steps} - BENIGN) if plan else set()
    ref = set(item["ref"])
    inter = planned & ref
    recall = len(inter) / len(ref) if ref else 1.0
    precision = len(inter) / len(planned) if planned else 0.0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall > 0 else 0.0)
    return {
        "kind": "modules", "ok": inter == ref and planned == ref,
        "recall": round(recall, 3), "precision": round(precision, 3),
        "f1": round(f1, 3),
        "missing": sorted(ref - planned), "extra": sorted(planned - ref),
    }


async def run_mode(mode: str) -> List[Dict]:
    planner = AnalysisPlanner(use_llm=(mode != "rule"))
    rows: List[Dict] = []
    for item in DATASET:
        ctx = _context(item)
        t0 = time.time()
        try:
            if mode == "llm-only":
                plan = await planner._llm_plan(item["query"], ctx)
            else:
                plan = await planner.plan(item["query"], ctx)
        except Exception as e:  # a crashed planner is a miss, not a stop
            rows.append(dict(item_id=item["id"], mode=mode, error=repr(e)[:120],
                             **{"kind": "modules", "ok": False, "recall": 0,
                                "precision": 0, "f1": 0, "missing": ["<crash>"],
                                "extra": []}))
            continue
        scored = _score(plan, item)
        rows.append(dict(item_id=item["id"], mode=mode, tier=item["tier"],
                         elapsed=round(time.time() - t0, 2), **scored))
    return rows


def _report(rows: List[Dict], mode: str) -> None:
    print(f"\n=== mode: {mode} ===")
    tiers = ["low", "mid", "high", "refusal"]
    print(f"{'tier':8} {'n':>3} {'recall':>7} {'prec':>7} {'F1':>7} "
          f"{'exact':>6} {'refusal-ok':>10}")
    for t in tiers:
        sub = [r for r in rows if r.get("tier") == t]
        if not sub:
            continue
        ref_rows = [r for r in sub if r.get("kind") == "refusal"]
        mod_rows = [r for r in sub if r.get("kind") == "modules"]
        if ref_rows:
            ok = sum(1 for r in ref_rows if r.get("ok"))
            print(f"{t:8} refusal-ok {ok}/{len(ref_rows)}")
        if not mod_rows:
            continue
        n = len(mod_rows)
        rec = sum(r["recall"] for r in mod_rows) / n
        prec = sum(r["precision"] for r in mod_rows) / n
        f1 = sum(r["f1"] for r in mod_rows) / n
        exact = sum(1 for r in mod_rows if r["ok"])
        print(f"{t:8} {n:>3} {rec:>7.3f} {prec:>7.3f} {f1:>7.3f} "
              f"{exact:>4}/{n:<2}")
    mods = [r for r in rows if r.get("kind") == "modules"]
    if mods:
        n = len(mods)
        print(f"{'OVERALL':8} {n:>3} "
              f"{sum(r['recall'] for r in mods)/n:>7.3f} "
              f"{sum(r['precision'] for r in mods)/n:>7.3f} "
              f"{sum(r['f1'] for r in mods)/n:>7.3f} "
              f"{sum(1 for r in mods if r['ok']):>4}/{n:<2}")
    fails = [r for r in rows if not r.get("ok")]
    if fails:
        print(f"\n-- non-perfect items ({len(fails)}) --")
        for r in fails:
            if r.get("kind") == "refusal":
                print(f"  {r['item_id']} [{r.get('tier')}] got_refusal="
                      f"{r.get('got_refusal')} (expected True)")
            else:
                print(f"  {r['item_id']} [{r.get('tier')}] missing="
                      f"{r.get('missing')} extra={r.get('extra')} "
                      f"{('<' + r.get('error', '') + '>') if r.get('error') else ''}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="rule",
                    choices=["rule", "production", "llm-only", "all"])
    ap.add_argument("--json", default=None,
                    help="dump raw per-item rows to this JSON path")
    args = ap.parse_args()

    modes = ["rule", "production", "llm-only"] if args.mode == "all" \
        else [args.mode]
    all_rows: List[Dict] = []
    for mode in modes:
        rows = await run_mode(mode)
        _report(rows, mode)
        all_rows.extend(rows)

    if args.json:
        with open(args.json, "w") as f:
            json.dump(all_rows, f, ensure_ascii=False, indent=1)
        print(f"\nraw rows -> {args.json}")


if __name__ == "__main__":
    asyncio.run(main())
