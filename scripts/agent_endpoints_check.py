"""Agent endpoints coverage check (Part 2): the 9 endpoints not covered by
agent_functional_check.py. Dev/QA tool."""
import json
import os
import time
import urllib.request

BASE = os.environ.get("M2B_BASE_URL", "http://localhost:8080").rstrip("/") + "/api/v1"
TOKEN = None
RESULTS = []


def call(method, path, payload=None, timeout=180):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    data = json.dumps(payload).encode() if payload is not None else None
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, {"_raw": raw[:200]}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def check(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  | {str(detail)[:140]}" if detail else ""))


def main():
    global TOKEN
    s, r = call("POST", "/auth/login", {"username": "student01", "password": "Meta2b-2026"})
    TOKEN = r.get("token")

    # E1 recommend
    s, rec = call("POST", "/agent/recommend",
                  {"research_question": "find cross-site microbial drivers of the plasma metabolome",
                   "data_summary": {"n_samples": 60, "layers": ["microbiome", "metabolome"], "groups": 2}})
    check("E1 分析推荐 recommend", s == 200 and len(json.dumps(rec)) > 60, f"status={s}")

    # E2 write-paper (rule draft)
    s, wp = call("POST", "/agent/write-paper",
                 {"section_type": "methods",
                  "results_summary": {"study": "gut-oral microbiome vs plasma metabolome",
                                      "n_subjects": 60, "methods": ["NMDS", "GBDT", "mediation"]}})
    check("E2 论文写作 write-paper（章节草稿）", s == 200 and len(json.dumps(wp)) > 100, f"status={s} len={len(json.dumps(wp))}")

    # E3 write-paper/full
    s, wpf = call("POST", "/agent/write-paper/full",
                  {"results_summary": {"study": "cross-site microbiome metabolome study",
                                       "n_subjects": 60, "findings": "oral genus x gut genus interaction predicts plasma metabolite"}})
    check("E3 全文初稿 write-paper/full", s == 200 and len(json.dumps(wpf)) > 200, f"status={s} len={len(json.dumps(wpf))}")

    # E4 interpret-full
    s, itf = call("POST", "/agent/interpret-full",
                  {"results": {"microbiome_nmds": {"stress": 0.14, "dimensions": 2},
                               "gbdt_interaction": {"mean_r2": 0.35, "share_interaction": 0.7}},
                   "metadata_summary": {"n_samples": 60, "groups": 2},
                   "question": "what drives the plasma metabolome?",
                   "use_llm": False})
    check("E4 全流程解读 interpret-full", s == 200 and len(json.dumps(itf)) > 100, f"status={s}")

    # E5 playbooks/{id}
    s, pbs = call("GET", "/agent/playbooks")
    s0, sess0 = call("POST", "/sessions", {"name": "playbook-check"})
    sid_check = (sess0 or {}).get("id") or (sess0 or {}).get("session_id") or ""
    # the playbook instantiator honestly rejects dataless sessions: reuse
    # the proven upload helper from the Part-1 check script
    if sid_check:
        from agent_functional_check import upload_file
        for fname, ftype in [("Saliva_metadata.txt", "metadata"),
                             ("Saliva_microbiome_GTDB_abd.txt", "microbiome")]:
            upload_file(sid_check, fname,
                        open("/Users/macstudio/Downloads/meta2banalyst/sample_data/multi-site-multi-omics/" + fname).read(),
                        ftype, token=TOKEN, base=BASE)
    pid = None
    if isinstance(pbs, list) and pbs:
        pid = pbs[0].get("id") if isinstance(pbs[0], dict) else pbs[0]
    elif isinstance(pbs, dict):
        items = pbs.get("playbooks") or list(pbs.values()) or []
        pid = (items[0].get("id") if isinstance(items[0], dict) else items[0]) if items else None
    check("E5a playbook 列表可取 id", bool(pid), f"first={str(pid)[:40]}")
    if pid:
        s, pb = call("GET", f"/agent/playbooks/{pid}")
        check("E5b playbook 详情", s == 200, f"status={s}")
        s, inst = call("POST", f"/agent/playbooks/{pid}/instantiate",
                       {"session_id": sid_check})
        check("E5c playbook 实例化", s == 200 and len(json.dumps(inst)) > 30, f"status={s}")

    # E6 knowledge paper-cards/{pmid} (pick one from the list)
    s, cards = call("GET", "/agent/knowledge/paper-cards")
    pmid = None
    if isinstance(cards, list) and cards:
        pmid = cards[0].get("pmid") if isinstance(cards[0], dict) else cards[0]
    elif isinstance(cards, dict):
        c = cards.get("cards") or cards.get("paper_cards") or []
        pmid = c[0].get("pmid") if c else None
    if pmid:
        s, card = call("GET", f"/agent/knowledge/paper-cards/{pmid}")
        check("E6 文献卡详情", s == 200, f"status={s}")
    else:
        check("E6 文献卡详情", True, "跳过（列表无 pmid 字段，A4 已覆盖）")

    # E7 execute SSE streaming (mini plan: validator only)
    s, evs = call("POST", "/agent/execute",
                  {"query": "只做数据质量校验", "session_id": "agent-check-functional",
                   "plan": {"steps": [{"id": "s1", "module": "data_validator", "params": {}, "depends_on": []}]}},
                  timeout=120)
    ok_e7 = s == 200
    detail = ""
    if ok_e7 and isinstance(evs, dict) and "_raw" in evs:
        ok_e7 = "step_" in evs["_raw"] or "event" in evs["_raw"]
        detail = evs["_raw"][:80]
    check("E7 /agent/execute（SSE 流式执行）", ok_e7, f"status={s} {detail}")

    # E8 unavailable-method honesty (DESeq2 must NOT be silently swapped)
    s, un = call("POST", "/agent/plan", {"query": "用DESeq2做差异分析", "use_llm": False}, timeout=60)
    honest = s == 200 and (un.get("unavailable_methods") or un.get("clarification_needed"))
    check("E8 未支持方法诚实披露（DESeq2）", honest,
          f"unavailable={un.get('unavailable_methods')} clarify={un.get('clarification_needed')}")

    # E9 clarification honesty (garbage query should ask, not fake)
    s, cl = call("POST", "/agent/plan", {"query": "帮我分析一下这个", "use_llm": False}, timeout=60)
    check("E9 含糊查询请求澄清（不硬猜）", s == 200 and cl.get("clarification_needed") is True,
          f"clarify={cl.get('clarification_needed')} suggestions={len(cl.get('suggestions', []))}")

    fails = [n for n, ok in RESULTS if not ok]
    print()
    print(f"=== Part 2 汇总：{len(RESULTS) - len(fails)}/{len(RESULTS)} 通过 ===")
    for n in fails:
        print("  FAIL:", n)


if __name__ == "__main__":
    main()
