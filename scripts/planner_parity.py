"""Planner-registry parity check.

The module registry is the contract between what the platform says it can do
and what the agent will plan. This script asks, for every probe in
backend/tests/fixtures/planner_parity_probes.json, whether the rule planner
puts the probe's own module into the plan:

  * canonical probes   - one request per module, phrased as the registry
                         entry names the module (English and Chinese);
  * description probes - technical terms distinctive to one module's registry
                         description, embedded in "Run <term> on the <omics>
                         data".

A probe passes when its module is among the planned modules (ignoring the
always-injected scaffolding) and the planner did not ask for clarification.
The parity rate is a property of the planner, reported pre/post any change.

Run inside the backend container:
    docker cp scripts/planner_parity.py backend:/app/
    docker exec backend python /app/planner_parity.py --json /tmp/parity.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, "/app")

from app.agent.planner import AnalysisPlanner  # noqa: E402

BENIGN = {"data_validator", "normalization", "imputation", "report_generator"}
#: planner session contexts (same schema as the benchmark runners:
#: ``session_files`` is the key the planner reads)
CTX = {
    "mb": {"session_files": ["microbiome_abundance.tsv", "sample_metadata.tsv"],
           "available_data": "microbiome_only"},
    "met": {"session_files": ["metabolome_abundance.csv", "sample_metadata.csv"],
            "available_data": "metabolome_only"},
    "dual": {"session_files": ["microbiome_abundance.tsv", "metabolome_abundance.csv",
                               "sample_metadata.tsv"], "available_data": None},
}
OMICS_WORD = {"mb": "microbiome", "met": "metabolome", "dual": "microbiome and metabolome"}


def build_probes(data: Dict) -> List[Dict]:
    probes: List[Dict] = []
    for c in data["canonical"]:
        for lang in ("en", "zh"):
            if c.get(lang):
                probes.append({"family": "canonical", "module": c["module"],
                               "lang": lang, "term": None, "query": c[lang],
                               "ctx": CTX[c["omics"]]})
    for d in data["description_terms"]:
        omics = next(k for k in ("mb", "met", "dual")
                     if CTX[k] is not None and _requires(d["module"], k))
        probes.append({"family": "description", "module": d["module"], "lang": "en",
                       "term": d["term"],
                       "query": f"Run {d['term']}{d.get('query_suffix', '')}"
                                f" on the {OMICS_WORD[omics]} data",
                       "ctx": CTX[omics]})
    return probes


def _requires(module: str, omics: str) -> bool:
    from app.agent.module_registry import get_module_spec
    req = get_module_spec(module).input_requirements
    if omics == "dual":
        return req.get("microbiome") == "required" and req.get("metabolome") == "required"
    if omics == "met":
        return req.get("metabolome") == "required" and req.get("microbiome") != "required"
    return req.get("metabolome") != "required"


async def run(probes: List[Dict]) -> List[Dict]:
    planner = AnalysisPlanner(use_llm=False)
    out = []
    for p in probes:
        plan = await planner.plan(p["query"], dict(p["ctx"]))
        all_modules = {s.module for s in plan.steps}
        planned = sorted(all_modules - BENIGN)
        clarify = bool(plan.clarification_needed)
        # scaffolding modules (validator, normalization, imputation, report)
        # are always injected, so they are looked up in the unfiltered set
        target_present = p["module"] in (all_modules if p["module"] in BENIGN
                                         else set(planned))
        out.append({**{k: p[k] for k in ("family", "module", "lang", "term", "query")},
                    "pass": target_present and not clarify,
                    "clarification": clarify, "planned": planned})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probes", default="/app/tests/fixtures/planner_parity_probes.json")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    data = json.loads(Path(a.probes).read_text())
    rows = asyncio.run(run(build_probes(data)))

    def rate(sub):
        return f"{sum(1 for r in sub if r['pass'])}/{len(sub)}"

    print(f"parity  canonical        {rate([r for r in rows if r['family'] == 'canonical'])}")
    print(f"parity  canonical en     {rate([r for r in rows if r['family'] == 'canonical' and r['lang'] == 'en'])}")
    print(f"parity  canonical zh     {rate([r for r in rows if r['family'] == 'canonical' and r['lang'] == 'zh'])}")
    print(f"parity  description      {rate([r for r in rows if r['family'] == 'description'])}")
    print(f"parity  ALL              {rate(rows)}")
    print("\n-- failures --")
    for r in rows:
        if not r["pass"]:
            how = "clarification" if r["clarification"] else f"planned={r['planned']}"
            print(f"  [{r['family']}/{r['lang']}] {r['module']:28s} <- {r['query'][:70]!r}  {how}")
    if a.json:
        Path(a.json).write_text(json.dumps(
            {"n_probes": len(rows), "n_pass": sum(1 for r in rows if r["pass"]),
             "by_family": {f: {"n": sum(1 for r in rows if r["family"] == f),
                               "pass": sum(1 for r in rows if r["family"] == f and r["pass"])}
                           for f in ("canonical", "description")},
             "rows": rows}, ensure_ascii=False, indent=1))
        print(f"\njson -> {a.json}")


if __name__ == "__main__":
    main()
