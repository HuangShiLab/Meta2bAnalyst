"""Planner-registry parity: the registry is the contract.

What a module's own registry entry says it does - its name and the
technical terms of its description - the rule planner must be able to hear.
The probes (tests/fixtures/planner_parity_probes.json) were fixed before any
routing result was inspected; the pre-fix planner failed 39 of 204 and
answered 35 of those failures with a plan that had not been asked for.
"""
import asyncio
import json
from pathlib import Path

import pytest

from app.agent.planner import AnalysisPlanner

PROBES = json.loads(
    (Path(__file__).parent / "fixtures" / "planner_parity_probes.json").read_text())
BENIGN = {"data_validator", "normalization", "imputation", "report_generator"}
CTX = {
    "mb": {"session_files": ["microbiome_abundance.tsv", "sample_metadata.tsv"],
           "available_data": "microbiome_only"},
    "met": {"session_files": ["metabolome_abundance.csv", "sample_metadata.csv"],
            "available_data": "metabolome_only"},
    "dual": {"session_files": ["microbiome_abundance.tsv", "metabolome_abundance.csv",
                               "sample_metadata.tsv"], "available_data": None},
}

#: probes whose bare noun is NOT bound on purpose. Each must still be
#: refused (clarification), never answered with an unrequested plan.
ACCEPTED_FAILURES = {
    ("spatial_gradient", "gradient"): "bare 'gradient' would capture 'gradient boosting'",
    ("metabolic_contribution", "capacity"): "routed as 'metabolic capacity'; the bare noun is not bound",
    ("metabolic_contribution", "attribution"): "routed as 'metabolic attribution'; the bare noun is not bound",
}


def _probes():
    out = []
    for c in PROBES["canonical"]:
        for lang in ("en", "zh"):
            if c.get(lang):
                out.append((c["module"], lang, c[lang], CTX[c["omics"]], None))
    for d in PROBES["description_terms"]:
        from app.agent.module_registry import get_module_spec
        req = get_module_spec(d["module"]).input_requirements
        if req.get("microbiome") == "required" and req.get("metabolome") == "required":
            omics, word = "dual", "microbiome and metabolome"
        elif req.get("metabolome") == "required":
            omics, word = "met", "metabolome"
        else:
            omics, word = "mb", "microbiome"
        out.append((d["module"], "en",
                    f"Run {d['term']}{d.get('query_suffix', '')} on the {word} data",
                    CTX[omics], d["term"]))
    return out


@pytest.mark.parametrize("module,lang,query,ctx,term", _probes(),
                         ids=[f"{m}-{l}-{t or q[:28]}" for m, l, q, _, t in _probes()])
def test_probe_routes_to_its_module(module, lang, query, ctx, term):
    plan = asyncio.run(AnalysisPlanner(use_llm=False).plan(query, dict(ctx)))
    modules = {s.module for s in plan.steps}
    planned = modules if module in BENIGN else modules - BENIGN
    if (module, term) in ACCEPTED_FAILURES:
        assert plan.clarification_needed and not (modules - BENIGN), (
            f"an accepted non-routing must be a refusal, got {sorted(modules - BENIGN)}")
        return
    assert module in planned and not plan.clarification_needed, (
        f"{query!r} planned {sorted(modules - BENIGN)} "
        f"(clarification={plan.clarification_needed})")


def test_every_registered_module_has_a_canonical_probe():
    from app.agent.module_registry import MODULE_REGISTRY
    covered = {c["module"] for c in PROBES["canonical"]}
    missing = set(MODULE_REGISTRY) - covered - {"data_validator"}
    assert not missing, f"modules without a parity probe: {sorted(missing)}"


def test_accepted_failures_are_declared_in_the_fixture():
    declared = {(d["module"], d["term"]) for d in PROBES["description_terms"]}
    assert ACCEPTED_FAILURES.keys() <= declared
