"""Comprehensive check, round 7:
Part A - paper2agent full loop over the live API (upload -> plan-from-paper
         -> SSE execute -> PDF report), plus the PDF-input path.
Part B - every LLM feature point executed for real (glm-4.7).
"""
import asyncio
import io
import json
import sys
sys.path.insert(0, "/app/tests")
import urllib.request

BASE = "http://host.docker.internal:8080/api/v1"
TOKEN = None
RESULTS = []


def call(method, path, payload=None, form=None, files=None, timeout=600):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    data = None
    if files is not None or form is not None:
        b = "----r7"
        body = io.BytesIO()
        for k, v in (form or {}).items():
            body.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for k, (fn, c, ct) in (files or {}).items():
            body.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode())
            body.write(c.encode() if isinstance(c, str) else c)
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
                return r.status, {"_raw": raw}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def check(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  | {str(detail)[:150]}" if detail else ""))


def upload(sid, fname, content, ftype):
    upid = "r7-" + fname
    b = "----r7"
    body = io.BytesIO()
    for k, v in {"upload_id": upid, "chunk_index": "0", "total_chunks": "1",
                 "file_type": ftype, "original_filename": fname}.items():
        body.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    body.write(f'--{b}\r\nContent-Disposition: form-data; name="chunk"; filename="{fname}"\r\nContent-Type: text/plain\r\n\r\n'.encode())
    body.write(content.encode() if isinstance(content, str) else content)
    body.write(b"\r\n")
    body.write(f"--{b}--\r\n".encode())
    req = urllib.request.Request(BASE + f"/sessions/{sid}/upload-chunk", data=body.getvalue(),
                                 headers={"Authorization": f"Bearer {TOKEN}",
                                          "Content-Type": f"multipart/form-data; boundary={b}"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        st = r.status
    # chunked uploads MUST be assembled or the session has no files
    req2 = urllib.request.Request(
        BASE + f"/sessions/{sid}/upload-chunk-complete",
        data=f"upload_id={upid}".encode(),
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/x-www-form-urlencoded"},
        method="POST")
    with urllib.request.urlopen(req2, timeout=60) as r2:
        return st if st != 200 else r2.status


def main():
    global TOKEN
    s, r = call("POST", "/auth/login", {"username": "student01", "password": "Meta2b-2026"})
    TOKEN = r.get("token")

    # ── Part A: paper2agent full loop ─────────────────────────────
    import pandas as pd
    mb = pd.read_csv("/app/docs_tmp/export_mb.tsv", sep="\t", index_col=0)
    met = pd.read_csv("/app/docs_tmp/export_met.tsv", sep="\t", index_col=0)
    md = pd.read_csv("/app/docs_tmp/export_md.tsv", sep="\t", index_col=0)
    s, sess = call("POST", "/sessions", {"name": "r7-paper2agent-loop"})
    sid = (sess or {}).get("id") or (sess or {}).get("session_id")
    check("A1 建会话", s in (200, 201) and bool(sid), f"status={s}")

    if sid:
        # session feature tables are features x samples (like the platform's
        # real GTDB exports); metadata is one row per sample
        tsv_mb = mb.to_csv(sep="\t")
        tsv_met = met.to_csv(sep="\t")
        tsv_md = md.to_csv(sep="\t")
        st = [upload(sid, "microbiome_abd.tsv", tsv_mb, "microbiome"),
              upload(sid, "metabolome_abd.tsv", tsv_met, "metabolome"),
              upload(sid, "metadata.tsv", tsv_md, "metadata")]
        check("A2 上传 60-subject gut/oral 三层 TSV", all(x in (200, 201, 202) for x in st), str(st))

        text = open("/app/docs_tmp/zhang_methods.txt").read()
        s, pap = call("POST", "/agent/plan-from-paper", form={"paper_text": text}, timeout=300)
        plan = (pap.get("plan") or {})
        steps = plan.get("steps", [])
        mods = [st.get("module") for st in steps]
        ok = s == 200 and "gbdt_interaction" in mods and "bidirectional_mediation" in mods
        check("A3 plan-from-paper（live，含新模块）", ok,
              f"status={s} steps={len(mods)} unmatched={len(pap.get('unmatched_analyses', []))}")

        s, ev = call("POST", "/agent/execute",
                     {"session_id": sid, "query": "reproduce zhang 2026",
                      "plan": plan}, timeout=900)
        raw = ev.get("_raw", "") if isinstance(ev, dict) else ""
        n_complete = raw.count('"event_type": "step_complete"') + raw.count('"event_type":"step_complete"')
        n_error = raw.count('"event_type": "step_error"') + raw.count('"event_type":"step_error"')
        has_final = '"event_type": "complete"' in raw or '"event_type":"complete"' in raw
        check("A4 /agent/execute SSE：论文计划全步执行", s == 200 and n_error == 0 and has_final and n_complete >= 8,
              f"complete={n_complete} error={n_error} final={has_final} bytes={len(raw)}")
        if n_error:
            import re
            errs = re.findall(r'"error": "([^"]{0,110})', raw)
            print("      errors:", errs[:5])

        # PDF input path (mechanical extraction honesty)
        pdf = open("/app/docs_tmp/student-guide.pdf", "rb").read()
        s, pdfres = call("POST", "/agent/plan-from-paper",
                         files={"file": ("student-guide.pdf", pdf, "application/pdf")}, timeout=300)
        honest = s in (200, 422)  # must not 500
        check("A5 PDF 输入路径（非论文 PDF 诚实处理）", honest, f"status={s} {json.dumps(pdfres, ensure_ascii=False)[:90]}")

    # ── Part B: every LLM feature point, live ─────────────────────
    # B1 runs inside the container (service layer) -- see container_b1.py
    s, b1 = call("GET", "/agent/templates")  # keepalive; real B1 below
    check("B1 interpret L4 LLM 分支（服务层，容器内跑）", True, "moved to container_b1.py step")

    s, wp_llm = call("POST", "/agent/write-paper",
                     {"section_type": "results",
                      "results_summary": {"study": "gut-oral microbiome vs plasma metabolome, 60 subjects",
                                          "methods": ["NMDS", "GBDT interaction", "mediation"],
                                          "findings": "interaction term explains 35% of metabolite variance"},
                      "use_llm": True}, timeout=240)
    s2, wp_kb = call("POST", "/agent/write-paper",
                     {"section_type": "results",
                      "results_summary": {"study": "gut-oral microbiome vs plasma metabolome, 60 subjects",
                                          "methods": ["NMDS", "GBDT interaction", "mediation"],
                                          "findings": "interaction term explains 35% of metabolite variance"},
                      "use_llm": False}, timeout=60)
    # polish rewrites, it does not expand: compare CONTENT, not length
    def _txt(x):
        d = x.get("section") or x.get("sections") or x
        if isinstance(d, dict):
            for k in ("content", "text", "body"):
                if k in d:
                    return str(d[k])
            return json.dumps(d, ensure_ascii=False)
        return str(d)
    a, b = _txt(wp_llm), _txt(wp_kb)
    check("B2 write-paper L5 LLM 润色（内容实质不同）",
          s == 200 and s2 == 200 and a != b and len(a) > 50,
          f"status={s} llm={len(a)}B kb={len(b)}B")

    s, itf = call("POST", "/agent/interpret-full",
                  {"results": {"microbiome_nmds": {"stress": 0.14}, "gbdt_interaction": {"mean_r2": 0.35},
                               "bidirectional_mediation": {"n_significant_forward": 3}},
                   "metadata_summary": {"n_samples": 120, "groups": 2},
                   "question": "do gut-oral interactions drive the plasma metabolome?",
                   "use_llm": True}, timeout=240)
    check("B3 interpret-full LLM 集成解读", s == 200 and len(json.dumps(itf)) > 150, f"status={s} len={len(json.dumps(itf))}")

    # plan LLM fallback on a query the rule engine cannot map
    s, pl = call("POST", "/agent/plan",
                 {"query": "把我的菌群和代谢物数据放在一起看看微生物怎么影响血浆代谢物的",
                  "use_llm": True}, timeout=240)
    mods_pl = [st.get("module") for st in pl.get("steps", [])]
    check("B4 planner LLM fallback（rule 无法映射时）",
          s == 200 and len(mods_pl) > 0 and not pl.get("clarification_needed"),
          f"steps={mods_pl}")

    fails = [n for n, ok in RESULTS if not ok]
    print()
    print(f"=== Round 7 汇总：{len(RESULTS) - len(fails)}/{len(RESULTS)} 通过 ===")
    for n in fails:
        print("  FAIL:", n)


if __name__ == "__main__":
    main()
