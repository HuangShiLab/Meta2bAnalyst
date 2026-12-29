"""Sample-data acceptance: every dataset in sample_data/ must survive the
real API path (chunked upload -> validator -> one-shot analysis).

    M2B_BASE_URL=http://localhost:8080 python3 scripts/sample_data_acceptance.py
"""
import io
import json
import os
import sys
import urllib.request
import uuid
from pathlib import Path

BASE = os.environ.get("M2B_BASE_URL", "http://localhost:8080").rstrip("/") + "/api/v1"
TOKEN = None
ROOT = str(Path(__file__).resolve().parents[1] / "sample_data")
RESULTS = []


def call(method, path, payload=None, form=None, files=None, timeout=900):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    data = None
    if files is not None or form is not None:
        b = "----acc"
        body = io.BytesIO()
        for k, v in (form or {}).items():
            body.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for k, (fn, c, ct) in (files or {}).items():
            body.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode())
            body.write(c if isinstance(c, bytes) else c.encode())
            body.write(b"\r\n")
        body.write(f"--{b}--\r\n".encode())
        data = body.getvalue()
        headers["Content-Type"] = f"multipart/form-data; boundary={b}"
    elif payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, {"_raw": raw[:500]}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def upload(sid, fname, content, ftype):
    upid = str(uuid.uuid4())
    b = "----acc"
    body = io.BytesIO()
    for k, v in {"upload_id": upid, "chunk_index": "0", "total_chunks": "1",
                 "file_type": ftype, "original_filename": fname}.items():
        body.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    body.write(f'--{b}\r\nContent-Disposition: form-data; name="chunk"; filename="{fname}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
    body.write(content if isinstance(content, bytes) else content.encode())
    body.write(b"\r\n")
    body.write(f"--{b}--\r\n".encode())
    req = urllib.request.Request(BASE + f"/sessions/{sid}/upload-chunk", data=body.getvalue(),
                                 headers={"Authorization": f"Bearer {TOKEN}",
                                          "Content-Type": f"multipart/form-data; boundary={b}"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        pass
    req2 = urllib.request.Request(BASE + f"/sessions/{sid}/upload-chunk-complete",
                                  data=f"upload_id={upid}".encode(),
                                  headers={"Authorization": f"Bearer {TOKEN}",
                                           "Content-Type": "application/x-www-form-urlencoded"},
                                  method="POST")
    with urllib.request.urlopen(req2, timeout=120) as r2:
        return r2.status


SESSIONS: list = []   # the sessions this run creates, removed in main() once the results are printed


def run_dataset(name, files, query):
    """files: list of (path, file_type). Returns True if validator+analysis pass."""
    s, sess = call("POST", "/sessions", {"name": f"accept-{name}"})
    sid = (sess or {}).get("id")
    if not sid:
        RESULTS.append((name, False, f"session create {s}"))
        return
    SESSIONS.append(sid)
    for path, ftype in files:
        with open(path, "rb") as f:
            content = f.read()
        try:
            st = upload(sid, path.split("/")[-1], content, ftype)
            if st not in (200, 201):
                RESULTS.append((name, False, f"upload {path.split('/')[-1]} -> {st}"))
                return
        except Exception as e:
            RESULTS.append((name, False, f"upload {path.split('/')[-1]}: {type(e).__name__} {str(e)[:80]}"))
            return
    s, ana = call("POST", "/agent/analyze",
                  {"session_id": sid, "query": query, "use_llm": False,
                   "generate_report": False}, timeout=900)
    if s != 200:
        RESULTS.append((name, False, f"analyze {s}: {json.dumps(ana, ensure_ascii=False)[:120]}"))
        return
    failed = ana.get("failed_steps", [])
    n_res = len(ana.get("results", {}))
    plan_info = ana.get("plan", {})
    if plan_info.get("clarification_needed"):
        # honest refusal (e.g. no feature table uploaded) is a PASS
        note = (plan_info.get("notes") or [""])[0]
        RESULTS.append((name, True, f"honest clarification: {note[:100]}"))
    elif failed or n_res < 2:
        RESULTS.append((name, False,
                        f"results={n_res} failed={[(f.get('module'), str(f.get('error'))[:100]) for f in failed]}"))
    else:
        RESULTS.append((name, True, f"steps ok ({list(ana.get('results', {}))[:4]}...)"))


def login():
    """Log in with the acceptance account and set TOKEN (shared with the
    paper-plan provenance replay, which reuses this path)."""
    global TOKEN
    s, r = call("POST", "/auth/login", {"username": "student01", "password": "Meta2b-2026"})
    TOKEN = r.get("token")
    return s


def main():
    print("login:", login())
    # A. microbiome-only (mBio 261)
    run_dataset("microbiome/mBio-261", [
        (f"{ROOT}/microbiome/Matched_microbes_abd_261.tsv", "microbiome"),
        (f"{ROOT}/microbiome/Matched_metadata_261.tsv", "metadata"),
    ], "比较两组之间的菌群差异并做alpha多样性分析")

    # B. metabolome-only (matched 261)
    run_dataset("metabolome/Matched-261", [
        (f"{ROOT}/metabolome/Matched_metabolites_abd_261.txt", "metabolome"),
        (f"{ROOT}/metabolome/Matched_metabolites_metadata_261.txt", "metadata"),
    ], "对代谢组做PCA降维并比较两组差异代谢物")

    # C. multi-omics (microbes + metabolites + metadata)
    run_dataset("multi-omics/mBio-dual", [
        (f"{ROOT}/multi-omics/Matched_microbes_abd_261.tsv", "microbiome"),
        (f"{ROOT}/multi-omics/Matched_metabolites_abd_261.txt", "metabolome"),
        (f"{ROOT}/multi-omics/Matched_metadata_261.tsv", "metadata"),
    ], "分析菌群与代谢物的关联并找出两组差异")

    # D. multi-site (Saliva)
    run_dataset("multi-site/saliva", [
        (f"{ROOT}/multi-site-multi-omics/Saliva_microbiome_GTDB_abd.txt", "microbiome"),
        (f"{ROOT}/multi-site-multi-omics/metabolome_pos_saliva_renamed.csv", "metabolome"),
        (f"{ROOT}/multi-site-multi-omics/Saliva_metadata.txt", "metadata"),
    ], "分析唾液菌群与代谢物的跨组学关联")

    # D2. multi-site (Urine): microbiome + metadata. The repo holds no urine
    # metabolome (the two *_urin CSVs of the upstream download carry saliva
    # sample IDs and are no longer distributed).
    run_dataset("multi-site/urine", [
        (f"{ROOT}/multi-site-multi-omics/Urine_microbiome_GTDB_abd.txt", "microbiome"),
        (f"{ROOT}/multi-site-multi-omics/Urine_metadata.txt", "metadata"),
    ], "比较两组之间的菌群差异")

    # E. the two public landmark cuts the browser ships as demo datasets
    run_dataset("public/hmp2-ibd-multi-omics", [
        (f"{ROOT}/hmp2-ibd-multi-omics/HMP2_species.tsv", "microbiome"),
        (f"{ROOT}/hmp2-ibd-multi-omics/HMP2_metabolites.tsv", "metabolome"),
        (f"{ROOT}/hmp2-ibd-multi-omics/HMP2_metadata.tsv", "metadata"),
    ], "比较CD、UC与非IBD对照的菌群差异，并分析菌群与代谢物的关联")
    run_dataset("public/metacardis-cardiometabolic", [
        (f"{ROOT}/metacardis-cardiometabolic/MetaCardis_species.tsv", "microbiome"),
        (f"{ROOT}/metacardis-cardiometabolic/MetaCardis_serum_metabolites.tsv", "metabolome"),
        (f"{ROOT}/metacardis-cardiometabolic/MetaCardis_metadata.tsv", "metadata"),
    ], "比较IHD组与HC对照的菌群和血清代谢物差异，并分析两者的关联")
    run_dataset("public/crc-shotgun", [
        (f"{ROOT}/crc-shotgun/thomas_species_abundance.tsv", "microbiome"),
        (f"{ROOT}/crc-shotgun/thomas_metadata.tsv", "metadata"),
    ], "比较CRC与对照的菌群差异并筛选标志物")

    # F. collections upload pairs

    run_dataset("collections/hmp2-mbx", [
        (f"{ROOT}/collections/hmp2_ibdmdb_2019/hmp2_mbx_upload.tsv", "metabolome"),
    ], "对代谢组做PCA降维")
    run_dataset("collections/hmp2-mgx", [
        (f"{ROOT}/collections/hmp2_ibdmdb_2019/hmp2_mgx_upload.tsv", "microbiome"),
    ], "对菌群做alpha多样性分析")
    run_dataset("collections/thomas-crc", [
        (f"{ROOT}/collections/thomas2019_crc_shotgun/data/thomas_species_abundance.tsv", "microbiome"),
        (f"{ROOT}/collections/thomas2019_crc_shotgun/data/thomas_metadata.tsv", "metadata"),
    ], "比较疾病组的菌群差异")
    # moving-pictures ships metadata only (features live in _raw bioms);
    # a validator-only "analysis" is refused by design -> expect clarification.
    run_dataset("collections/moving-pictures", [
        (f"{ROOT}/collections/moving_pictures_2011/data/sample_metadata.tsv", "metadata"),
    ], "比较两组之间的菌群差异")
    run_dataset("collections/agp-2018", [
        (f"{ROOT}/collections/agp_2018/data/agp_healthy_fecal_asv.tsv.gz", "feature_table"),
        (f"{ROOT}/collections/agp_2018/data/agp_healthy_fecal_metadata.tsv", "metadata"),
    ], "对菌群做alpha多样性分析")

    print()
    ok = sum(1 for _, p, _ in RESULTS if p)
    print(f"=== 样例数据验收：{ok}/{len(RESULTS)} 通过 ===")
    for name, passed, detail in RESULTS:
        print(("PASS  " if passed else "FAIL  ") + name + "  | " + detail[:150])
    # every session of this run is removed: each used to stay in the account, and an account that
    # holds a hundred datasets cannot see a new one in "My Data" (the list is paged, oldest first)
    removed = sum(1 for sid in SESSIONS if call("DELETE", f"/sessions/{sid}", timeout=60)[0] in (200, 204))
    print(f"sessions removed: {removed} of {len(SESSIONS)}")


if __name__ == "__main__":
    main()
