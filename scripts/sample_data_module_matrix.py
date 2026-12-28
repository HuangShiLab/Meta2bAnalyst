#!/usr/bin/env python3
"""Sample-data module matrix: every registered agent module on the nine bundled datasets.

The unit tests run modules on synthetic data with planted truth, and the
protocol evidence run replays the playbooks on the shipped paired tables. This
script is the third check -- the one a user meets first: load a demo dataset
from the Agent page's selector and ask for any analysis. Each of the 80
registered modules is executed once per demo dataset through the **production
executor**, on a session built exactly the way the selector builds it (create
session, upload every file through the real upload endpoint), so parsing,
orientation, metadata merging and parameter normalisation are all the real
ones. A module asked for on a dataset that lacks what it needs must refuse in
one clear sentence -- that cell is graded too.

Every run is its own process (an embedded-R crash or a hang cannot take the
matrix down; the driver enforces a wall-clock limit) and results are appended
to ``results.jsonl`` as they finish, so an interrupted matrix resumes. Each
cell process gets at most M2B_BLAS_THREADS (default 4) linear-algebra threads:
several containers share one machine, and one thread per core per process
oversubscribed it and turned sub-second decompositions into quarter-hour cells.

It must run inside the backend image (it imports the application and needs R):

    docker run --rm -v <repo>/backend/app:/app/app:ro -v <repo>/sample_data:/data:ro \\
        -v <repo>/scripts:/repo-scripts:ro -v <repo>:/out -w /work \\
        -e PYTHONDONTWRITEBYTECODE=1 -e AUTH_REQUIRED=false \\
        -e DATABASE_URL=sqlite:////work/matrix.db -e UPLOAD_DIR=/work/uploads -e LOG_DIR=/work/logs \\
        meta2banalyst-backend:local sh -c "python -m pip install -q mofapy2==0.7.5; \\
        python -u /repo-scripts/sample_data_module_matrix.py drive --sample-data /data --work /work --out /out"

Usage:
    python scripts/sample_data_module_matrix.py setup    --sample-data DIR --work DIR
    python scripts/sample_data_module_matrix.py drive    --sample-data DIR --work DIR --out DIR [--datasets a,b] [--modules x,y] [--limit-minutes 15]
    python scripts/sample_data_module_matrix.py run-one  --dataset D --module M --work DIR --out FILE
    python scripts/sample_data_module_matrix.py report   --out DIR
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


#: Linear-algebra threads per cell process (OpenBLAS starts one thread per core
#: in every process by default; four containers on sixteen cores oversubscribed
#: the cores and two cells of the 843-sample dataset exceeded the limit on
#: decompositions that take under a second with four threads).
CELL_THREADS = {name: os.environ.get("M2B_BLAS_THREADS", "4")
                for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")

# The browser demo selector entries, file order included
# (frontend/src/lib/demoDatasets.ts). In the multi-omics set the 19-column
# metadata is uploaded last and therefore is the session's metadata; in the
# multi-site set the saliva tables are last.
DATASETS: Dict[str, List[Dict[str, str]]] = {
    "microbiome": [
        {"name": "Matched_microbes_abd_261.tsv", "file_type": "microbiome", "dir": "microbiome"},
        {"name": "Matched_metadata_261.tsv", "file_type": "metadata", "dir": "microbiome"},
    ],
    "metabolome": [
        {"name": "Matched_metabolites_abd_261.txt", "file_type": "metabolome", "dir": "metabolome"},
        {"name": "Matched_metabolites_metadata_261.txt", "file_type": "metadata", "dir": "metabolome"},
    ],
    "multi-omics": [
        {"name": "Matched_microbes_abd_261.tsv", "file_type": "microbiome", "dir": "multi-omics"},
        {"name": "Matched_metabolites_abd_261.txt", "file_type": "metabolome", "dir": "multi-omics"},
        {"name": "Matched_metabolites_metadata_261.txt", "file_type": "metadata", "dir": "multi-omics"},
        {"name": "Matched_metadata_261.tsv", "file_type": "metadata", "dir": "multi-omics"},
    ],
    "multi-site-multi-omics": [
        {"name": "Urine_microbiome_GTDB_abd.txt", "file_type": "microbiome", "dir": "multi-site-multi-omics"},
        {"name": "Saliva_microbiome_GTDB_abd.txt", "file_type": "microbiome", "dir": "multi-site-multi-omics"},
        {"name": "metabolome_neg_saliva_renamed.csv", "file_type": "metabolome", "dir": "multi-site-multi-omics"},
        {"name": "metabolome_pos_saliva_renamed.csv", "file_type": "metabolome", "dir": "multi-site-multi-omics"},
        {"name": "Urine_metadata.txt", "file_type": "metadata", "dir": "multi-site-multi-omics"},
        {"name": "Saliva_metadata.txt", "file_type": "metadata", "dir": "multi-site-multi-omics"},
    ],
    # Two public landmark datasets, cut to one table per layer (their READMEs
    # say how): HMP2/IBDMDB, one sample per participant, species + metabolites;
    # Thomas 2019 CRC shotgun species + group.
    "hmp2-ibd-multi-omics": [
        {"name": "HMP2_species.tsv", "file_type": "microbiome", "dir": "hmp2-ibd-multi-omics"},
        {"name": "HMP2_metabolites.tsv", "file_type": "metabolome", "dir": "hmp2-ibd-multi-omics"},
        {"name": "HMP2_metadata.tsv", "file_type": "metadata", "dir": "hmp2-ibd-multi-omics"},
    ],
    "crc-shotgun": [
        {"name": "thomas_species_abundance.tsv", "file_type": "microbiome", "dir": "crc-shotgun"},
        {"name": "thomas_metadata.tsv", "file_type": "metadata", "dir": "crc-shotgun"},
    ],
    # MetaCardis: one sample per participant, species + named serum metabolites
    "metacardis-cardiometabolic": [
        {"name": "MetaCardis_species.tsv", "file_type": "microbiome", "dir": "metacardis-cardiometabolic"},
        {"name": "MetaCardis_serum_metabolites.tsv", "file_type": "metabolome", "dir": "metacardis-cardiometabolic"},
        {"name": "MetaCardis_metadata.tsv", "file_type": "metadata", "dir": "metacardis-cardiometabolic"},
    ],
    # The upload page's "Use example data" pipelines (backend/examples): 2bRAD-M
    # stages a species table, metadata and a KO table; HUMAnN3 stages pathway
    # abundance and metadata. Both function tables go up as file type
    # "function", exactly as the page sends them. The KO table is the one
    # sample table on which pathway_kegg can do a real enrichment.
    "2brad-m-example": [
        {"name": "2brad_m_species.csv", "file_type": "microbiome", "root": "examples"},
        {"name": "metadata_gut.csv", "file_type": "metadata", "root": "examples"},
        {"name": "2brad_m_function.csv", "file_type": "function", "root": "examples"},
    ],
    "humann3-page-example": [
        {"name": "humann3_pathabundance.tsv", "file_type": "function", "root": "examples"},
        {"name": "humann3_metadata.tsv", "file_type": "metadata", "root": "examples"},
    ],
}

# Column names a user (or the planner) would name for each dataset family.
HUANG = {
    "group_column": "Group",                 # Low_bleeder / High_bleeder
    "reference_group": "Low_bleeder",
    "case_group": "High_bleeder",
    "subject_column": "Host_ID",             # 38 subjects x up to 7 visits
    "time_column": "Timepoint",
    "site_column": "Plaque",                 # PlaqueA / PlaqueB
    "outcome_column": "Bleeding",            # numeric
    "covariates": ["Age", "Gender", "Smoking"],
}
# The metabolome demo's metadata (15 columns) has no Plaque column.
HUANG_METABOLOME_ONLY = dict(HUANG, site_column=None)
# The Agent sees the newest microbiome table (saliva GTDB species), the two
# saliva metabolome tables merged, and the saliva metadata: one site, five
# groups, no subject or visit column.
MULTISITE = {
    "group_column": "Group",                 # S_N, S_PC, S_PCD, S_P, S_PD
    "reference_group": "S_N",
    "case_group": "S_P",
    "site_column": "Position",
    "outcome_column": "Age",
    "covariates": ["Gender"],
}
HUMANN3 = {
    "group_column": "Bleeding",              # Yes / No
    "reference_group": "No",
    "case_group": "Yes",
    "subject_column": "Subject",
    "time_column": "Visit",
    "site_column": "Plaque",                 # High / Low
    "outcome_column": None,
    "covariates": [],
}
TWOBRAD = {
    "group_column": "group",                # Control / Treatment
    "reference_group": "Control",
    "case_group": "Treatment",
    "subject_column": None,                 # one sample per subject
    "time_column": None,
    "site_column": None,
    "outcome_column": "age",
    "covariates": ["sex", "bmi"],
}
# HMP2/IBDMDB cut: 106 participants, CD / UC / nonIBD, species relative
# abundance (%) and LC-MS metabolite features, one sample per participant.
HMP2 = {
    "group_column": "diagnosis",
    "reference_group": "nonIBD",
    "case_group": "CD",
    "subject_column": None,                 # one sample per participant
    "time_column": None,
    "site_column": None,                    # "site" is the sequencing centre
    "outcome_column": "age",
    "covariates": ["sex", "site"],
}
# MetaCardis cut: 843 participants in four groups (HC / MMC / UMCC / IHD),
# species relative abundance and log serum metabolites.
METACARDIS = {
    "group_column": "status",
    "reference_group": "HC",
    "case_group": "IHD",
    "subject_column": None,
    "time_column": None,
    "site_column": None,
    "outcome_column": "crp",                 # numeric
    "covariates": ["age", "sex", "bmi"],
}
# Thomas 2019 CRC: 193 metagenomes, CRC / control, species relative abundance.
CRC = {
    "group_column": "Group",
    "reference_group": "control",
    "case_group": "CRC",
    "subject_column": None,
    "time_column": None,
    "site_column": None,
    "outcome_column": None,                # the metadata has no numeric column
    "covariates": [],
}
FAMILY = {
    "microbiome": HUANG,
    "metabolome": HUANG_METABOLOME_ONLY,
    "multi-omics": HUANG,
    "multi-site-multi-omics": MULTISITE,
    "hmp2-ibd-multi-omics": HMP2,
    "crc-shotgun": CRC,
    "metacardis-cardiometabolic": METACARDIS,
    "2brad-m-example": TWOBRAD,
    "humann3-page-example": HUMANN3,
}

SUMMARY_MODULES = {"report_generator", "validation_plan"}
#: pathway_kegg reads its foreground set from the differential steps of the plan
AFTER_DIFFERENTIAL = {"pathway_kegg"}


def _in_scope(module: str, dataset: str) -> bool:
    """Does the demo session hold the module's required inputs?"""
    from app.agent.module_registry import MODULE_REGISTRY

    req = MODULE_REGISTRY[module].input_requirements or {}
    if dataset in ("multi-omics", "multi-site-multi-omics", "2brad-m-example", "hmp2-ibd-multi-omics",
                   "metacardis-cardiometabolic"):
        have = {"microbiome", "metabolome", "metadata"}
    elif dataset == "humann3-page-example":
        have = {"metabolome", "metadata"}
    else:
        have = {"microbiome", "metadata"}
    for slot, need in req.items():
        if need != "required":
            continue
        if slot in ("results", "data"):
            continue
        if slot not in have:
            return False
    return True


def build_params(module: str, dataset: str, metadata) -> Dict[str, Any]:
    """The parameters a plan would carry for this module on this dataset."""
    params: Dict[str, Any] = {k: v for k, v in FAMILY[dataset].items() if v is not None}
    huang = dataset in ("microbiome", "metabolome", "multi-omics")
    # the HUMAnN3 page example (pathway abundance) comes with Visit / Subject / Plaque / Bleeding only
    ko = dataset == "humann3-page-example"
    # the 2bRAD-M page example: species + KO table, 30 samples, group / age / sex / bmi
    two_brad = dataset == "2brad-m-example"
    # HMP2 cut: three diagnoses, sequencing centre as the batch, age as the numeric outcome
    hmp2 = dataset == "hmp2-ibd-multi-omics"
    # MetaCardis cut: four groups, country as the batch, CRP as the numeric outcome
    cardis = dataset == "metacardis-cardiometabolic"
    # Thomas CRC: species + a two-level group only; its metadata has no batch
    # and no numeric column, so batch_correction, power_analysis and
    # causal_effect are handed the columns a user of the other demos would
    # name and must refuse with a reason
    overrides: Dict[str, Dict[str, Any]] = {
        "metabolome_pca": {"data_type": "metabolome"},
        "metabolome_alpha": {"data_type": "metabolome"},
        "metabolome_marker": {"data_type": "metabolome"},
        "metabolite_class_enrichment": {"data_type": "metabolome"},
        "opls_da": {"data_type": "metabolome"},
        "permanova": {},
        "tsne": {},
        "umap": {},
        "heatmap": {},
        "volcano": {},
        "wgcna": {},
        "normalization": {"method": "clr"},
        # the saliva GTDB table is relative abundance: ComBat-seq (a count model)
        # is refused there, ComBat (location-scale) is the applicable method
        # the saliva GTDB table and the metabolome intensities are not raw
        # counts: ComBat-seq (a count model) is refused there, ComBat
        # (location-scale) is the applicable method
        "batch_correction": ({"batch_column": "Visit"} if huang and dataset != "metabolome"
                             else {"batch_column": "sex", "method": "combat"} if two_brad
                             else {"batch_column": "Visit", "method": "combat"} if ko or dataset == "metabolome"
                             else {"batch_column": "site", "method": "combat"} if hmp2
                             else {"batch_column": "country", "method": "combat"} if cardis
                             else {"batch_column": "Gender", "method": "combat"}),
        "omics_qc": {"batch_column": "Visit" if huang else ("sex" if two_brad else "site" if hmp2
                                                             else "country" if cardis else None),
                     "sample_type_column": "Plaque" if huang else None},
        "mefisto": ({"time_column": "Day", "n_factors": 2} if huang else {"time_column": "Visit"} if ko else {}),
        "paired_differential_test": ({"group_column": "Timepoint", "groups": _two_timepoints(metadata)}
                                     if huang else {"group_column": FAMILY[dataset]["group_column"]}),
        "dmi": ({} if huang else {"subject_column": None, "time_column": None}),
        "icc_stability": ({} if huang else {"subject_column": None, "time_column": None}),
        "spatial_gradient": {},
        "cross_site_permanova": {"n_permutations": 99},
        # every Huang subject was sampled at one plaque site only, so there is
        # no within-subject site pair: model microbiome x metabolome interactions
        # on a numeric metadata target instead
        "gbdt_interaction": ({"target_column": "Bleeding",
                              "top_features_per_site": 5, "max_interactions": 10,
                              "cv_folds": 3, "n_repeats": 2, "n_targets": 3, "n_permutations": 3}
                             if huang else
                             {"target_column": "age", "top_features_per_site": 5, "max_interactions": 10,
                              "cv_folds": 3, "n_repeats": 2, "n_targets": 3, "n_permutations": 3}
                             if two_brad else {}),
        "cross_omics_gbdt": {"n_bootstrap": 5, "cv_folds": 3},
        "source_tracking": {},
        "power_analysis": ({"pilot_target_column": "Bleeding", "pilot_group_column": "Bleeding"} if ko
                           else {"pilot_target_column": "age", "pilot_group_column": "group"} if two_brad
                           else {"pilot_target_column": "crp", "pilot_group_column": "status"} if cardis
                           else {"pilot_target_column": "age", "pilot_group_column": "diagnosis"} if hmp2
                           else {"pilot_target_column": "Bleeding" if huang else "Age",
                                 "pilot_group_column": "Group"}),
        "causal_effect": ({"treatment_column": "Plaque", "outcome_column": "Bleeding"} if ko
                          else {"treatment_column": "Group", "outcome_column": "Bleeding",
                                "reference_level": "Low_bleeder"} if huang
                          else {"treatment_column": "group", "outcome_column": "age",
                                "reference_level": "Control"} if two_brad
                          else {"treatment_column": "diagnosis", "outcome_column": "age",
                                "reference_level": "nonIBD"} if hmp2
                          else {"treatment_column": "status", "outcome_column": "crp",
                                "reference_level": "HC"} if cardis
                          else {"treatment_column": "Gender", "outcome_column": "Age"}),
        "bidirectional_mediation": {"n_bootstrap": 100},
        "layer_association": {"n_permutations": 99, "n_repeats": 2},
        "partial_mantel": {"n_permutations": 99},
        "halla": {"n_permutations": 50},
        "integration_strategy": {"n_repeats": 2},
        "mmvec": {"n_epochs": 20},
        "melonnpan": {"n_repeats": 1, "max_targets": 60},
        "mimenet": {"n_repeats": 1, "max_targets": 20},
        "enterotype": {"k_max": 3},
        "maaslin3": {"fixed_effects": ["Visit"] if huang else (["Bleeding"] if ko else ["group"] if two_brad
                                                             else ["diagnosis"] if hmp2
                                                             else ["status"] if cardis else ["Group"])},
        "ancom_bc": {},
        "pathway_kegg": {},
        "knowledge_linked_association": {},
        "snf": {"n_bootstrap": 20},
        "icluster": {"n_bootstrap": 20},
    }
    if dataset == "multi-site-multi-omics":
        # a five-level group: two-group modules get the largest and the smallest
        counts = metadata["Group"].value_counts() if metadata is not None and "Group" in metadata else None
        if counts is not None and len(counts):
            params["reference_group"] = str(counts.index[-1])
            params["case_group"] = str(counts.index[0])
    params.update(overrides.get(module, {}))
    return {k: v for k, v in params.items() if v is not None}


def _two_timepoints(metadata) -> List[str]:
    """The two most frequent visits (the paired test compares them)."""
    if metadata is None or "Timepoint" not in metadata:
        return []
    counts = metadata["Timepoint"].value_counts()
    return [str(x) for x in counts.index[:2]]


def summary_prefix(dataset: str, metadata) -> List[Dict[str, Any]]:
    """A short realistic plan whose results the summary modules compile."""
    g = {"group_column": FAMILY[dataset]["group_column"]}
    # microbiome steps only where the session holds a microbiome table (a
    # refused prefix step would make every summary step "skipped")
    steps = []
    if dataset in ("microbiome", "multi-omics", "multi-site-multi-omics", "2brad-m-example",
                   "hmp2-ibd-multi-omics", "crc-shotgun", "metacardis-cardiometabolic"):
        steps += [
            {"id": "s_alpha", "module": "microbiome_alpha", "params": dict(g), "depends_on": []},
            {"id": "s_pcoa", "module": "microbiome_pcoa", "params": dict(g), "depends_on": []},
            {"id": "s_perm", "module": "permanova", "params": dict(g, permutations=99), "depends_on": []},
        ]
    if dataset not in ("microbiome", "crc-shotgun"):
        steps += [
            {"id": "s_metpca", "module": "metabolome_pca", "params": dict(g), "depends_on": []},
            {"id": "s_metperm", "module": "permanova", "params": dict(g, permutations=99, data_type="metabolome"),
             "depends_on": []},
        ]
    if dataset in ("multi-omics", "hmp2-ibd-multi-omics", "metacardis-cardiometabolic"):
        steps.append({"id": "s_cross", "module": "cross_correlation", "params": {}, "depends_on": []})
    return steps


def _drive(executor, plan):
    async def _collect():
        return [ev async for ev in executor.execute(plan)]

    return asyncio.run(_collect())


def _short(value: Any, depth: int = 0) -> Any:
    """Keep headline numbers, drop tables."""
    if isinstance(value, dict):
        if depth >= 2:
            return f"<{len(value)} keys>"
        return {str(k): _short(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        if len(value) > 12:
            return f"<{len(value)} items>"
        return [_short(v, depth + 1) for v in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        if isinstance(value, float):
            return round(value, 5)
        return value if not isinstance(value, str) else value[:120]
    return f"<{type(value).__name__}>"


def _summarise_result(res: Any) -> Dict[str, Any]:
    if not isinstance(res, dict):
        return {"result_type": type(res).__name__}
    out: Dict[str, Any] = {"result_keys": sorted(map(str, res.keys()))[:40]}
    for key in ("statistics", "summary", "provenance", "engine", "warnings", "subject_collapse",
                "repeated_measures", "error", "r_engine_used"):
        if key in res:
            out[key] = _short(res[key])
    plots = res.get("plots") or res.get("plot_data")
    out["n_plots"] = len(plots) if isinstance(plots, (list, dict)) else (1 if plots else 0)
    return out


def run_one(dataset: str, module: str, work: Path, out_file: Path) -> Dict[str, Any]:
    os.environ.setdefault("AUTH_REQUIRED", "false")
    from app.agent.executor import WorkflowExecutor
    from app.agent.planner import ExecutionPlan, PlanStep
    from app.api.routes.agent import _load_session_data
    from app.database import SessionLocal

    sessions = json.loads((work / "sessions.json").read_text())
    session_id = sessions[dataset]
    db = SessionLocal()
    try:
        microbiome_df, metabolome_df, metadata_df = _load_session_data(session_id, db)
    finally:
        db.close()

    t0 = time.time()
    record: Dict[str, Any] = {
        "dataset": dataset, "module": module, "in_scope": _in_scope(module, dataset),
        "data": {
            "microbiome": list(microbiome_df.shape) if microbiome_df is not None else None,
            "metabolome": list(metabolome_df.shape) if metabolome_df is not None else None,
            "metadata": list(metadata_df.shape) if metadata_df is not None else None,
            "metadata_columns": [str(c) for c in metadata_df.columns][:40] if metadata_df is not None else None,
        },
    }
    executor = WorkflowExecutor(session_id=session_id)
    executor.set_session_data(microbiome_df, metabolome_df, metadata_df)

    params = build_params(module, dataset, metadata_df)
    record["params"] = params
    if module == "data_validator":
        steps = [PlanStep(id="s1", module="data_validator", params={}, depends_on=[])]
        target = "s1"
    elif module in SUMMARY_MODULES or module in AFTER_DIFFERENTIAL:
        steps = [PlanStep(id="step1_validate", module="data_validator", params={}, depends_on=[])]
        for s in summary_prefix(dataset, metadata_df):
            steps.append(PlanStep(id=s["id"], module=s["module"], params=s["params"], depends_on=["step1_validate"]))
        if module in AFTER_DIFFERENTIAL and dataset not in ("microbiome", "crc-shotgun"):
            # the KO table is the session's metabolome layer: a differential
            # step on it supplies the foreground set
            steps.append(PlanStep(id="s_metmarker", module="metabolome_marker", params=params,
                                  depends_on=["step1_validate"]))
        steps.append(PlanStep(id="s_target", module=module, params=params,
                              depends_on=[s.id for s in steps[1:]]))
        target = "s_target"
    else:
        steps = [PlanStep(id="step1_validate", module="data_validator", params={}, depends_on=[]),
                 PlanStep(id="s_target", module=module, params=params, depends_on=["step1_validate"])]
        target = "s_target"

    plan = ExecutionPlan(query=f"sample-data matrix: {module} on {dataset}", steps=steps,
                         estimated_time="")
    status, error, corrections = "unknown", "", []
    try:
        events = _drive(executor, plan)
        for ev in events:
            if ev.step_id == target:
                payload = ev.payload if isinstance(ev.payload, dict) else {}
                if ev.event_type == "step_complete":
                    status = "complete"
                    corrections = payload.get("param_corrections") or []
                elif ev.event_type == "step_error":
                    status, error = "error", str(payload.get("error", ""))[:600]
                elif ev.event_type == "step_skipped":
                    status, error = "skipped", str(payload.get("reason", ""))[:600]
            elif ev.step_id == "step1_validate" and ev.event_type == "step_error":
                record["validator_error"] = str((ev.payload or {}).get("error", ""))[:400]
    except Exception as e:  # noqa: BLE001
        status, error = "exception", f"{type(e).__name__}: {str(e)[:500]}"
    record["status"] = status
    record["elapsed_s"] = round(time.time() - t0, 1)
    record["error"] = error
    if corrections:
        record["param_corrections"] = corrections
    if target in executor.state:
        record["result"] = _summarise_result(executor.state[target])
    if module not in SUMMARY_MODULES and "step1_validate" in executor.state:
        val = executor.state["step1_validate"]
        record["validator"] = _summarise_result(val) if isinstance(val, dict) else str(type(val))
    out_file.write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str))
    return record


def cmd_setup(sample_data: Path, work: Path, examples_dir: Optional[Path] = None) -> None:
    os.environ.setdefault("AUTH_REQUIRED", "false")
    work.mkdir(parents=True, exist_ok=True)
    from fastapi.testclient import TestClient

    from app.database import Base, engine
    from app.main import app

    # the tables the server creates on startup (no lifespan here: no worker
    # probes, no schedulers -- only the HTTP routes)
    Base.metadata.create_all(bind=engine)
    client = TestClient(app)
    sessions = json.loads((work / "sessions.json").read_text()) if (work / "sessions.json").exists() else {}
    examples_dir = examples_dir or (sample_data.parent / "backend" / "examples")
    for dataset, files in DATASETS.items():
        if dataset in sessions:
            continue
        resp = client.post("/api/v1/sessions", json={"name": f"matrix - {dataset}"})
        assert resp.status_code in (200, 201), (dataset, resp.status_code, resp.text[:300])
        sid = resp.json()["id"]
        for f in files:
            if f.get("root") == "examples":
                path = examples_dir / f["name"]
            else:
                path = sample_data / f["dir"] / f["name"]
            with path.open("rb") as fh:
                up = client.post(f"/api/v1/sessions/{sid}/upload", data={"file_type": f["file_type"]},
                                 files={"file": (f["name"], fh.read(), "application/octet-stream")})
            ok = up.status_code in (200, 201, 202)
            print(f"  {dataset:26s} {f['name']:38s} {f['file_type']:11s} -> {up.status_code}"
                  + ("" if ok else " " + up.text[:200]), flush=True)
            assert ok, (dataset, f["name"], up.status_code, up.text[:300])
        sessions[dataset] = sid
        print(f"{dataset}: session {sid}", flush=True)
    (work / "sessions.json").write_text(json.dumps(sessions, indent=1))


def cmd_drive(sample_data: Path, work: Path, out: Path, datasets: Optional[str], modules: Optional[str],
              limit_minutes: float, rerun: bool, examples_dir: Optional[Path] = None) -> None:
    from app.agent.module_registry import MODULE_REGISTRY

    cmd_setup(sample_data, work, examples_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "runs").mkdir(exist_ok=True)
    (out / "logs").mkdir(exist_ok=True)
    results_path = out / "results.jsonl"
    done = set()
    if results_path.exists() and not rerun:
        for line in results_path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                done.add((r["dataset"], r["module"]))
    want_datasets = (datasets.split(",") if datasets else list(DATASETS))
    want_modules = (modules.split(",") if modules else sorted(MODULE_REGISTRY))
    todo = [(d, m) for d in want_datasets for m in want_modules if (d, m) not in done]
    print(f"{len(done)} runs already recorded; {len(todo)} to do (limit {limit_minutes} min each)", flush=True)
    t_all = time.time()
    for i, (d, m) in enumerate(todo, 1):
        rec_path = out / "runs" / f"{d}__{m}.json"
        log_path = out / "logs" / f"{d}__{m}.log"
        cmd = [sys.executable, __file__, "run-one", "--dataset", d, "--module", m,
               "--work", str(work), "--out", str(rec_path)]
        t0 = time.time()
        rec: Dict[str, Any]
        with log_path.open("w") as log:
            try:
                proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=limit_minutes * 60,
                                      cwd="/app", env=dict(os.environ, PYTHONUNBUFFERED="1", **CELL_THREADS))
                if rec_path.exists():
                    rec = json.loads(rec_path.read_text())
                    if proc.returncode != 0:
                        rec["status"] = "crash_after_record"
                else:
                    tail = log_path.read_text()[-1800:]
                    rec = {"dataset": d, "module": m, "status": "crash", "elapsed_s": round(time.time() - t0, 1),
                           "error": f"exit {proc.returncode}", "stderr_tail": tail}
            except subprocess.TimeoutExpired:
                rec = {"dataset": d, "module": m, "status": "timeout", "elapsed_s": round(time.time() - t0, 1),
                       "error": f"exceeded {limit_minutes} min wall clock",
                       "stderr_tail": log_path.read_text()[-1800:]}
        if rec.get("status") != "complete":
            rec.setdefault("stderr_tail", log_path.read_text()[-1800:])
        with results_path.open("a") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        print(f"[{i}/{len(todo)}] {d:26s} {m:28s} {rec['status']:18s} {rec['elapsed_s']:>7.1f}s"
              + (f"  {rec.get('error', '')[:110]}" if rec.get("error") else ""), flush=True)
    print(f"done in {round(time.time() - t_all)} s", flush=True)


def cmd_report(out: Path) -> None:
    from app.agent.module_registry import MODULE_REGISTRY

    rows = [json.loads(l) for l in (out / "results.jsonl").read_text().splitlines() if l.strip()]
    latest: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        latest[(r["dataset"], r["module"])] = r
    matrix = [latest[k] for k in sorted(latest)]
    (out / "matrix.json").write_text(json.dumps(matrix, indent=1, ensure_ascii=False, default=str))
    by: Dict[str, int] = {}
    for r in matrix:
        by[r["status"]] = by.get(r["status"], 0) + 1
    print(f"{len(matrix)} cells:", dict(by))
    for r in matrix:
        if r["status"] != "complete":
            print(f"  {r['dataset']:26s} {r['module']:28s} {r['status']:10s} "
                  f"{str(r.get('error', ''))[:150]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("setup")
    p.add_argument("--sample-data", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--examples-dir")
    p = sub.add_parser("drive")
    p.add_argument("--sample-data", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--datasets")
    p.add_argument("--modules")
    p.add_argument("--limit-minutes", type=float, default=15.0)
    p.add_argument("--rerun", action="store_true")
    p.add_argument("--examples-dir", help="backend/examples (for the HUMAnN3 example session)")
    p = sub.add_parser("run-one")
    p.add_argument("--dataset", required=True)
    p.add_argument("--module", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("report")
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "setup":
        cmd_setup(Path(a.sample_data), Path(a.work), Path(a.examples_dir) if a.examples_dir else None)
    elif a.cmd == "drive":
        cmd_drive(Path(a.sample_data), Path(a.work), Path(a.out), a.datasets, a.modules,
                  a.limit_minutes, a.rerun, Path(a.examples_dir) if a.examples_dir else None)
    elif a.cmd == "run-one":
        rec = run_one(a.dataset, a.module, Path(a.work), Path(a.out))
        print(f"{a.dataset} {a.module}: {rec['status']} ({rec['elapsed_s']}s) {rec.get('error', '')[:200]}")
    elif a.cmd == "report":
        cmd_report(Path(a.out))


if __name__ == "__main__":
    main()
