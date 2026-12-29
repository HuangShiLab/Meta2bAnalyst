#!/usr/bin/env python3
"""Sample-data endpoint check: every analysis-page API endpoint on the demo sessions.

The module matrix (sample_data_module_matrix.py) drives the Agent executor;
this script drives the HTTP endpoints the four analysis pages call, with the
request bodies the pages send, on the same demo sessions, in-process through
FastAPI's TestClient (no worker: large jobs take the synchronous fallback).
For each call it records the status, the wall time, and -- what a 2xx alone
does not say -- whether the result carries content and whether it hides an
``error`` (source tracking used to answer 200 with the error text as its
"result").

    docker run --rm ... (same mounts and env as the module matrix) \\
        python /repo-scripts/sample_data_endpoint_check.py --work /work --out /out/endpoints.json
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

Strain = Dict[str, Any]

HUANG_GROUP = {"group_column": "Group", "reference_group": "Low_bleeder"}
VISIT_GROUP = {"group_column": "Visit"}


def _diff(method: str, **extra) -> Dict[str, Any]:
    params = {"test_method": method, "pvalue_threshold": 0.05, "p_adj_method": "BH"}
    params.update(extra)
    return {"group_column": "Group", "parameters": params}


# endpoint -> (dataset, body, expectation); expectation: "content" | "refusal"
CASES: List[Dict[str, Any]] = [
    # ── Microbiome page (the microbiome demo: genus table + metadata)
    {"dataset": "microbiome", "path": "alpha-diversity", "expect": "content",
     "body": {"parameters": {"indices": ["shannon", "simpson"], "group_column": "Group",
                             "test_method": "Kruskal-Wallis"}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "beta-diversity", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis"}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "pcoa", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "ordination": "pcoa"}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "nmds", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "ordination": "nmds"}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "permanova", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "n_permutations": 99}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "anosim", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "n_permutations": 99}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "differential", "expect": "content", "body": _diff("wilcoxon")},
    {"dataset": "microbiome", "path": "differential", "expect": "content", "body": _diff("ttest")},
    # LEfSe has no published implementation here and MaAsLin3's R package is not
    # installed: both are refused without an explicit opt-in, and run labelled with it
    {"dataset": "microbiome", "path": "differential", "expect": "refusal", "body": _diff("lefse", lda_threshold=2.0)},
    {"dataset": "microbiome", "path": "differential", "expect": "content",
     "body": _diff("lefse", lda_threshold=2.0, allow_approximation=True)},
    {"dataset": "microbiome", "path": "differential", "expect": "content",
     "body": _diff("ancombc", zero_cut=0.9, lib_cut=0, struc_zero=True, p_adj_method="BH")},
    {"dataset": "microbiome", "path": "differential", "expect": "refusal",
     "body": _diff("maaslin3", normalization="TSS", transform="LOG", fixed_effects=["Group"])},
    {"dataset": "microbiome", "path": "differential", "expect": "content",
     "body": _diff("maaslin3", normalization="TSS", transform="LOG", fixed_effects=["Group"],
                   allow_approximation=True)},
    {"dataset": "microbiome", "path": "lefse", "expect": "refusal",
     "body": {"group_column": "Group", "parameters": {"lda_threshold": 2.0}}},
    {"dataset": "microbiome", "path": "lefse", "expect": "content",
     "body": {"group_column": "Group", "parameters": {"lda_threshold": 2.0, "allow_approximation": True}}},
    {"dataset": "microbiome", "path": "random-forest", "expect": "content", "body": {"group_column": "Group"}},
    {"dataset": "microbiome", "path": "heatmap", "expect": "content",
     "body": {"parameters": {"top_n": 50, "cluster_method": "complete"}}},
    {"dataset": "microbiome", "path": "stacked-bar", "expect": "content", "body": {"group_column": "Group"}},
    {"dataset": "microbiome", "path": "library-size", "expect": "content", "body": {"group_column": "Group"}},
    {"dataset": "microbiome", "path": "rarefaction", "expect": "content", "body": {"group_column": "Group"}},
    {"dataset": "microbiome", "path": "taxonomy-bar", "expect": "content",
     "body": {"group_column": "Group", "tax_level": "genus", "top_n": 15}},
    {"dataset": "microbiome", "path": "core-microbiome", "expect": "content",
     "body": {"group_column": "Group", "prevalence_threshold": 0.5, "abundance_threshold": 0.01}},
    {"dataset": "microbiome", "path": "network", "expect": "content",
     "body": {"method": "sparcc", "threshold": 0.3, "pvalue_threshold": 0.05, "n_permutations": 20,
              "top_n_features": 45}},
    {"dataset": "microbiome", "path": "correlation", "expect": "content",
     "body": {"target": "feature", "method": "spearman", "threshold": 0.3, "pvalue_threshold": 0.05,
              "group_column": "Group"}},
    {"dataset": "microbiome", "path": "phylogenetic", "expect": "refusal",
     "body": {"weighted": True, "group_column": "Group", "n_permutations": 99}},
    # UniFrac needs a tree: the page's option used to compute Bray-Curtis under
    # that name; Aitchison (CLR + Euclidean) is computed as requested
    {"dataset": "microbiome", "path": "pcoa", "expect": "refusal",
     "body": {"parameters": {"metric": "unifrac", "ordination": "pcoa"}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "permanova", "expect": "refusal",
     "body": {"parameters": {"metric": "weighted_unifrac", "n_permutations": 99}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "pcoa", "expect": "content",
     "body": {"parameters": {"metric": "aitchison", "ordination": "pcoa"}, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "pathway", "expect": "refusal", "body": {}},
    {"dataset": "microbiome", "path": "functional-prediction", "expect": "refusal",
     "body": {"method": "picrust2", "group_column": "Group"}},
    {"dataset": "microbiome", "path": "advanced-dimred", "expect": "content",
     "body": {"method": "tsne", "group_column": "Group"}},
    {"dataset": "microbiome", "path": "advanced-dimred", "expect": "content",
     "body": {"method": "umap", "group_column": "Group"}},
    {"dataset": "microbiome", "path": "hierarchical-clustering", "expect": "content",
     "body": {"cluster_axis": "both", "distance_metric": "braycurtis", "linkage_method": "ward",
              "n_clusters": 3, "top_n_features": 45, "group_column": "Group"}},
    {"dataset": "microbiome", "path": "source-tracking", "expect": "refusal", "body": {"source_column": "source_type"}},
    {"dataset": "microbiome", "path": "aldex2", "expect": "content",
     "body": {"group_column": "Group", "test_method": "welch"}},
    {"dataset": "microbiome", "path": "songbird", "expect": "content",
     "body": {"group_column": "Group", "epochs": 100}},
    {"dataset": "microbiome", "path": "enterotype", "expect": "content",
     "body": {"n_clusters": 3, "distance_metric": "jaccard"}},
    {"dataset": "microbiome", "path": "wgcna", "expect": "content",
     "body": {"power": 6, "min_module_size": 10, "merge_cut_height": 0.25, "group_column": "Group"}},
    # ── Multi-omics page (the multi-omics demo; the page's default grouping is Visit)
    {"dataset": "multi-omics", "path": "pcoa", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "n_components": 3}, **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "metabolomics", "expect": "content",
     "body": {"analysis_type": "pca", **VISIT_GROUP, "n_components": 5, "transformation": "zscore"}},
    {"dataset": "multi-omics", "path": "permanova", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "n_permutations": 99}, **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "metabolomics", "expect": "content",
     "body": {"analysis_type": "marker_discovery", **VISIT_GROUP, "reference_group": "T4",
              "test_method": "welch", "pvalue_threshold": 0.05, "fc_threshold": 1.5,
              "transformation": "log1p"}},
    {"dataset": "multi-omics", "path": "metabolomics", "expect": "content",
     "body": {"analysis_type": "marker_discovery", "data_source": "microbiome", **VISIT_GROUP,
              "reference_group": "T4", "test_method": "mannwhitney", "pvalue_threshold": 0.05,
              "fc_threshold": 1.5, "transformation": "clr"}},
    {"dataset": "multi-omics", "path": "cross-omics", "expect": "content",
     "body": {"analysis_type": "procrustes", **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "cross-omics", "expect": "content",
     "body": {"analysis_type": "mantel"}},
    {"dataset": "multi-omics", "path": "cross-omics", "expect": "content",
     "body": {"analysis_type": "correlation", "correlation_method": "spearman"}},
    {"dataset": "multi-omics", "path": "sparse-cca", "expect": "content",
     "body": {"n_components": 2, "sparsity_x": 0.3, "sparsity_y": 0.3, **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "rda", "expect": "content",
     "body": {"n_components": 2, "test_permutation": True, "n_permutations": 99, **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "o2pls", "expect": "content",
     "body": {"n_joint": 2, "n_ortho_x": 1, "n_ortho_y": 1, **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "mofa", "expect": "content",
     "body": {"n_factors": 5, **VISIT_GROUP}},
    {"dataset": "multi-omics", "path": "diablo", "expect": "content",
     "body": {"n_components": 2, **VISIT_GROUP}},
    # ── Multi-site page (the multi-site demo: Position is the site column,
    #    the five-level Group the grouping; no subject or time column)
    {"dataset": "multi-site-multi-omics", "path": "multisite-pcoa", "expect": "content",
     "body": {"site_column": "Position", "group_column": "Group", "distance_metric": "braycurtis",
              "ordination_method": "pcoa"}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-permanova", "expect": "content",
     "body": {"site_column": "Position", "group_column": "Group", "permutations": 99}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-markers", "expect": "content",
     "body": {"site_column": "Position", "reference_site": "S"}},
    # cross-sectional metadata: no time column, so no trajectory; an unknown
    # reference site used to give "0 significant markers" instead of a refusal
    {"dataset": "multi-site-multi-omics", "path": "multisite-temporal", "expect": "refusal",
     "body": {"site_column": "Position", "time_column": "Visit", "subject_column": "Subject"}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-temporal", "expect": "refusal",
     "body": {"site_column": "Position", "distance_metric": "braycurtis"}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-markers", "expect": "refusal",
     "body": {"site_column": "Position", "reference_site": "Oral"}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-pcoa", "expect": "content",
     "body": {"site_column": "Position", "group_column": "Gender", "distance_metric": "aitchison"}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-network-compare", "expect": "content",
     "body": {"site_column": "Position", "threshold": 0.3}},
    {"dataset": "multi-site-multi-omics", "path": "multisite-pcoa", "expect": "refusal",
     "body": {"site_column": "Site", "group_column": "Group"}},   # the page's hard-coded default
    # ── Strain page (strain2bscan example + two-group metadata)
    {"dataset": "strain", "path": "strain/composition", "expect": "content",
     "body": {"analysis_type": "strain_profile", "parameters": {"visualization_type": "stacked", "group_column": "Group"}}},
    {"dataset": "strain", "path": "strain/alpha", "expect": "content",
     "body": {"analysis_type": "strain_profile", "parameters": {"analysis_type": "alpha", "group_column": "Group"}}},
    {"dataset": "strain", "path": "strain/beta", "expect": "content",
     "body": {"analysis_type": "strain_profile", "parameters": {"analysis_type": "beta", "group_column": "Group"}}},
    {"dataset": "strain", "path": "strain/differential", "expect": "content",
     "body": {"analysis_type": "strain_profile", "parameters": {"scope": "within-species", "method": "wilcoxon", "group_column": "Group"}}},
    {"dataset": "strain", "path": "strain/dominance", "expect": "content",
     "body": {"analysis_type": "strain_profile", "parameters": {"group_column": "Group"}}},
    {"dataset": "strain", "path": "strain/replacement", "expect": "content",
     "body": {"analysis_type": "strain_profile",
              "parameters": {"group_var": "Group", "group1": "Case", "group2": "Control"}}},
    {"dataset": "strain", "path": "strain/differential", "expect": "refusal",
     "body": {"analysis_type": "strain_profile", "parameters": {"group_var": "Treatment"}}},
    # ── The upload page's "Use example data" pipelines (backend/examples), with
    # the function tables going up as file type "function" as the page sends them
    # 2bRAD-M: species + metadata + KO table. The KEGG page analyses the KO
    # table (it used to read the species table and be refused). The KO -> pathway map is fetched from
    # KEGG: with a network the call returns content; without one it is refused with the server named
    # ("content_or_offline": either is as expected, anything else is not).
    {"dataset": "2brad-m-example", "path": "pathway", "expect": "content_or_offline",
     "body": {"group_column": "group"}},
    {"dataset": "2brad-m-example", "path": "alpha-diversity", "expect": "content",
     "body": {"parameters": {"indices": ["shannon", "simpson"], "group_column": "group",
                             "test_method": "Kruskal-Wallis"}, "group_column": "group"}},
    {"dataset": "2brad-m-example", "path": "pcoa", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "ordination": "pcoa"}, "group_column": "group"}},
    {"dataset": "2brad-m-example", "path": "differential", "expect": "content",
     "body": {"group_column": "group", "parameters": {"test_method": "wilcoxon", "pvalue_threshold": 0.05,
                                                       "p_adj_method": "BH"}}},
    # HUMAnN3: pathway abundance + metadata only. The pages analyse the pathway
    # table as the feature table (every page used to answer 404); KEGG needs KOs.
    {"dataset": "humann3-page-example", "path": "pcoa", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "ordination": "pcoa"}, "group_column": "Bleeding"}},
    {"dataset": "humann3-page-example", "path": "permanova", "expect": "content",
     "body": {"parameters": {"metric": "braycurtis", "n_permutations": 99}, "group_column": "Bleeding"}},
    {"dataset": "humann3-page-example", "path": "pathway", "expect": "refusal", "body": {}}
]

_SKIP_KEYS = {"error", "message", "note", "status", "warnings", "provenance"}


def _content_size(result: Any) -> int:
    """Rough size of the payload a result page can show."""
    if not isinstance(result, dict):
        return 0
    total = 0
    for k, v in result.items():
        if k in _SKIP_KEYS:
            continue
        try:
            total += len(json.dumps(v, default=str))
        except Exception:  # noqa: BLE001
            total += 1
    return total


def ensure_strain_session(work: Path, sample_data: Path) -> None:
    """The strain page needs a strain table: the repo's strain2bscan example
    plus a two-group metadata (as e2e/modules.spec.ts provisions it)."""
    os.environ.setdefault("AUTH_REQUIRED", "false")
    sessions_path = work / "sessions.json"
    sessions = json.loads(sessions_path.read_text())
    from fastapi.testclient import TestClient

    from app.database import Base, SessionLocal, engine
    from app.main import app
    from app.models import Session as SessionRow

    Base.metadata.create_all(bind=engine)
    if "strain" in sessions:
        # the remembered id must exist in THIS database (the check may run
        # against a fresh copy of the matrix database)
        db = SessionLocal()
        try:
            known = db.query(SessionRow).filter(SessionRow.id == sessions["strain"]).first() is not None
        finally:
            db.close()
        if known:
            return
    client = TestClient(app)
    sid = client.post("/api/v1/sessions", json={"name": "matrix - strain"}).json()["id"]
    strain_csv = Path("/repo-examples/strain2bscan_output.csv").read_text()
    sample_ids = list(dict.fromkeys(line.split(",")[0] for line in strain_csv.strip().split("\n")[1:]))
    meta = "sample_id,Group\n" + "\n".join(f"{s},{'Case' if i % 2 == 0 else 'Control'}"
                                            for i, s in enumerate(sample_ids)) + "\n"
    for ftype, name, payload in (("metadata", "strain_metadata.csv", meta.encode()),
                                 ("strain", "strain2bscan_output.csv", strain_csv.encode())):
        up = client.post(f"/api/v1/sessions/{sid}/upload", data={"file_type": ftype},
                         files={"file": (name, payload, "application/octet-stream")})
        assert up.status_code in (200, 201, 202), (name, up.status_code, up.text[:200])
    sessions["strain"] = sid
    # atomic: a matrix cell may be reading the same file in another container
    tmp = sessions_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(sessions, indent=1))
    os.replace(tmp, sessions_path)


def run(work: Path, out: Path, only: Optional[str]) -> None:
    os.environ.setdefault("AUTH_REQUIRED", "false")
    from fastapi.testclient import TestClient

    from app.main import app

    sessions = json.loads((work / "sessions.json").read_text())
    client = TestClient(app)
    rows = []
    cases = [c for c in CASES if not only or only in c["path"]]
    for i, case in enumerate(cases, 1):
        sid = sessions[case["dataset"]]
        t0 = time.time()
        try:
            resp = client.post(f"/api/v1/sessions/{sid}/analyze/{case['path']}", json=case["body"])
            status = resp.status_code
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        except Exception as e:  # noqa: BLE001 - the client itself must not hide a crash
            status, body = -1, {"detail": f"{type(e).__name__}: {str(e)[:300]}"}
        elapsed = round(time.time() - t0, 1)
        payload = body.get("result_data") if isinstance(body.get("result_data"), dict) else body
        detail = str(body.get("detail") or body.get("error_message") or "")[:400]
        hidden_error = str(payload.get("error") or "")[:300] if isinstance(payload, dict) else ""
        size = _content_size(payload)
        if status == -1:
            # the route raised instead of answering: a 500 to a browser, never a result (2026-12-29: an
            # unhandled RuntimeError from the KEGG fetch reached this branch and was recorded as 'ok')
            verdict = "raised"
        elif case["expect"] == "content_or_offline" and status >= 400:
            verdict = "refused" if status < 500 and "kegg" in detail.lower() else "http_error"
        elif status >= 400:
            verdict = "refused" if case["expect"] == "refusal" and status < 500 else "http_error"
        elif case["expect"] == "refusal":
            verdict = "should_have_refused"
        elif hidden_error:
            verdict = "error_inside_200"
        elif status in (200, 201) and body.get("status") in ("pending", "running"):
            verdict = "queued_no_worker"
        elif size < 40:
            verdict = "empty_result"
        else:
            verdict = "ok"
        row = {"dataset": case["dataset"], "path": case["path"], "body": case["body"],
               "expect": case["expect"], "status": status, "elapsed_s": elapsed, "verdict": verdict,
               "job_status": body.get("status"), "detail": detail, "hidden_error": hidden_error,
               "content_size": size,
               "result_keys": sorted(map(str, payload.keys()))[:30] if isinstance(payload, dict) else None}
        rows.append(row)
        print(f"[{i}/{len(cases)}] {case['dataset']:26s} {case['path']:28s} {status} {verdict:20s} "
              f"{elapsed:>6.1f}s size={size}" + (f" | {detail or hidden_error}"[:160] if verdict not in ("ok", "refused") else ""),
              flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    by: Dict[str, int] = {}
    for r in rows:
        by[r["verdict"]] = by.get(r["verdict"], 0) + 1
    print("VERDICTS:", dict(by))
    bad = [r for r in rows if r["verdict"] not in ("ok", "refused")]
    if bad:
        print(f"FAIL: {len(bad)} call(s) neither returned content nor were refused with an explanation", flush=True)
        raise SystemExit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only")
    a = ap.parse_args()
    ensure_strain_session(Path(a.work), Path("/data"))
    run(Path(a.work), Path(a.out), a.only)


if __name__ == "__main__":
    main()
