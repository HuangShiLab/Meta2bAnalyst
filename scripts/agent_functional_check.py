"""AI agent 功能巡检（API 层端到端）。开发/QA 工具。

对运行中的栈逐项调用 Agent 的 HTTP 接口（默认 http://localhost:8080，可用环境变量
M2B_BASE_URL 改指向别的部署）。未配置大语言模型的部署上，只有 LLM 才能完成的项目
记为“跳过”，其余项目照常检查（此时走的是无 key 时的规则/模板回退）。
"""
import io
import json
import os
import time
import urllib.request
import uuid
from pathlib import Path

BASE = os.environ.get("M2B_BASE_URL", "http://localhost:8080").rstrip("/") + "/api/v1"
REPO = Path(__file__).resolve().parents[1]
TOKEN = None
RESULTS = []


def call(method, path, payload=None, form=None, files=None, timeout=180, token=None, base=None):
    url = BASE + path
    headers = {"Authorization": f"Bearer {token or TOKEN}"}
    data = None
    if files is not None or form is not None:
        boundary = "----m2bcheck"
        body = io.BytesIO()
        fields = dict(form or {})
        for k, v in fields.items():
            body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for k, (fname, content, ctype) in (files or {}).items():
            body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\nContent-Type: {ctype}\r\n\r\n'.encode())
            body.write(content if isinstance(content, bytes) else content.encode())
            body.write(b"\r\n")
        body.write(f"--{boundary}--\r\n".encode())
        data = body.getvalue()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request((base or BASE) + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def check(name, ok, detail=""):
    RESULTS.append((name, ok, str(detail)[:200]))
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:150] if detail else ""))


def skip(name, detail=""):
    RESULTS.append((name, None, str(detail)[:200]))
    print("SKIP  " + name + ("  | " + str(detail)[:150] if detail else ""))


def upload_file(sid, fname, content, ftype, token=None, base=None):
    upid = str(uuid.uuid4())
    files = {"chunk": (fname, content.encode() if isinstance(content, str) else content, "text/plain")}
    s, r = call("POST", f"/sessions/{sid}/upload-chunk",
                form={"upload_id": upid, "chunk_index": "0", "total_chunks": "1",
                      "file_type": ftype, "original_filename": fname},
                files=files, timeout=60, token=token or TOKEN, base=base or BASE)
    if s not in (200, 201, 202):
        return s, r
    s2, r2 = call("POST", f"/sessions/{sid}/upload-chunk-complete",
                  form={"upload_id": upid}, timeout=60, token=token or TOKEN, base=base or BASE)
    return (s2, r2) if s2 != 404 else (s, r)


def main():
    global TOKEN
    s, r = call("POST", "/auth/login", {"username": "student01", "password": "Meta2b-2026"})
    TOKEN = r.get("token")
    check("认证登录", s == 200 and bool(TOKEN), f"status={s}")

    # ── A. 目录与知识层 ──
    s, mods = call("GET", "/agent/modules")
    m = mods.get("modules", {})
    cats = {}
    for v in m.values():
        cats[v.get("category", "?")] = cats.get(v.get("category", "?"), 0) + 1
    check("A1 模块目录（每项带类别）", s == 200 and len(m) > 0 and all(v.get("category") for v in m.values()),
          f"{len(m)} 个 | 分类: {dict(sorted(cats.items()))}")
    s, spec = call("GET", "/agent/modules/gbdt_interaction")
    check("A2 新模块详情 gbdt_interaction", s == 200 and spec.get("category") == "integration",
          f"params={len(spec.get('parameters', {}))}")
    s, kb = call("GET", "/agent/knowledge/search?q=dysbiosis")
    body = json.dumps(kb)
    check("A3 知识库检索", s == 200 and len(body) > 50, f"len={len(body)}")
    s, cards = call("GET", "/agent/knowledge/paper-cards")
    n = len(cards) if isinstance(cards, list) else len(cards.get("cards", cards or {}))
    check("A4 文献卡库", s == 200, f"{n} 张")
    s, tpl = call("GET", "/agent/templates")
    check("A5 分析模板目录", s == 200, f"{len(tpl) if isinstance(tpl, (list, dict)) else '?'} 项")
    s, pb = call("GET", "/agent/playbooks")
    check("A6 Playbook 目录", s == 200, f"{len(pb) if isinstance(pb, (list, dict)) else '?'} 项")

    # ── B. 规划层 ──
    q = "分析两组间的差异菌群，并用双向中介分析探索菌群影响代谢物的机制"
    s, plan = call("POST", "/agent/plan", {"query": q, "use_llm": False}, timeout=60)
    seq = [st.get("module") for st in plan.get("steps", [])]
    check("B1 规划(rule)识别中介需求", s == 200 and "bidirectional_mediation" in seq, f"steps={seq}")
    s, plan2 = call("POST", "/agent/plan",
                    {"query": "用交互GBDT分析gut和oral菌群对血浆代谢物的协同效应", "use_llm": False}, timeout=60)
    seq2 = [st.get("module") for st in plan2.get("steps", [])]
    check("B2 规划(rule)命中 gbdt_interaction", "gbdt_interaction" in seq2, f"steps={seq2}")
    s, plan3 = call("POST", "/agent/plan", {"query": q, "use_llm": True}, timeout=180)
    seq3 = [st.get("module") for st in plan3.get("steps", [])]
    check("B3 规划(use_llm=true；未配置 key 时走规则回退)", s == 200 and len(seq3) > 0, f"steps={seq3}")

    # ── C. paper2agent（live LLM，multipart）──
    text = (REPO / "docs/literature_pool/methods_fulltext/zhang2026_microbiome_methods.txt").read_text()
    s, pap = call("POST", "/agent/plan-from-paper", form={"paper_text": text}, timeout=300)
    steps_p = pap.get("plan", {})
    steps_p = steps_p.get("steps", []) if isinstance(steps_p, dict) else []
    mods_p = [st.get("module") for st in steps_p]
    ok_p = s == 200 and "gbdt_interaction" in mods_p and "bidirectional_mediation" in mods_p
    if s == 422 and "not configured" in str(pap.get("detail", "")):
        skip("C1 paper2agent 论文→计划（需要 LLM）", "本部署未配置 LLM（422）")
    else:
        check("C1 paper2agent 论文→计划（live）", ok_p, f"status={s} steps={len(mods_p)}: {mods_p[:6]}")

    # ── D. 会话端到端 ──
    s, sess = call("POST", "/sessions", {"name": "agent-check-functional"})
    sid = sess.get("id") or sess.get("session_id")
    check("D1 创建会话", s in (200, 201) and bool(sid), f"status={s}")
    if not sid:
        _summary()
        return
    d = REPO / "sample_data/multi-site-multi-omics"
    files = [
        ("Saliva_microbiome_GTDB_abd.txt", "microbiome"),
        ("metabolome_neg_saliva_renamed.csv", "metabolome"),
        ("Saliva_metadata.txt", "metadata"),
    ]
    up_ok, up_detail = True, []
    for fname, ftype in files:
        s2, r2 = upload_file(sid, fname, (d / fname).read_text(), ftype)
        up_ok = up_ok and s2 in (200, 201, 202)
        up_detail.append(f"{ftype}:{s2}")
    check("D2 三层多组学数据上传", up_ok, " ".join(up_detail))

    s, ana = call("POST", "/agent/analyze",
                  {"session_id": sid, "query": "先做数据质量校验，再做微生物组NMDS排序分析",
                   "use_llm": False, "generate_report": False}, timeout=300)
    results_map = ana.get("results", {})
    failed_steps = ana.get("failed_steps", [])
    check("D3 one-shot 分析（validate+NMDS 真实数据）",
          s == 200 and len(results_map) >= 2 and len(failed_steps) == 0,
          f"results={list(results_map)} failed={[f.get('module') for f in failed_steps]}")

    # LLM 解释层：喂 NMDS 的真实统计输出
    nmds_res = results_map.get("step2_nmds", {})
    stats = nmds_res.get("statistics", {})
    s, interp = call("POST", "/agent/interpret",
                     {"analysis_type": "nmds", "statistics": stats or {"stress": 0.15, "n_samples": 26}},
                     timeout=180)
    narr = (interp.get("summary") or "") + (interp.get("detailed") or "")
    check("D4 结果解释（LLM；未配置 key 时走模板）", s == 200 and len(narr) > 40, f"status={s} len={len(narr)}")

    s, fr = call("POST", "/agent/feature-requests",
                 {"session_id": sid,
                  "analyses": [{"name": "巡检回归-SparCC误判样本", "omics_type": "microbiome"}],
                  "source": "functional_check"}, timeout=60)
    check("D5 unmatched→需求池反馈闭环", s in (200, 201), f"status={s}")

    _summary()


def _summary():
    fails = [r for r in RESULTS if r[1] is False]
    skips = [r for r in RESULTS if r[1] is None]
    print()
    print(f"=== 巡检汇总：{len(RESULTS) - len(fails) - len(skips)}/{len(RESULTS)} 通过，跳过 {len(skips)} ===")
    for name, ok, detail in fails:
        print("  FAIL:", name, "|", detail)


if __name__ == "__main__":
    main()
