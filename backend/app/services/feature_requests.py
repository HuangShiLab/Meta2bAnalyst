"""Feature-request intake: record analyses users want but the platform lacks.

paper2agent surfaces analyses found in a paper that have no registered module
(``unmatched_analyses``). This service lets users file those gaps as feature
requests. Entries are appended to a JSONL log (one line per submission) and
can be aggregated into the requirement pool document
(``docs/requirement_pool.md``) ranked by frequency.

Log format (JSONL):
    {"ts": "2026-11-29T04:50:00+00:00", "user_id": 2, "username": "student01",
     "source": "paper2agent", "session_id": "...", "context": "...",
     "analyses": [{"name": "...", "omics_type": "microbiome"|null}, ...]}
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

LOG_FILENAME = "feature_requests.jsonl"

# Markers delimiting the auto-generated section in docs/requirement_pool.md;
# the aggregator rewrites only what sits between them.
POOL_BEGIN = "<!-- user-gap:begin -->"
POOL_END = "<!-- user-gap:end -->"


def _log_path(log_dir: Optional[Path] = None) -> Path:
    root = Path(log_dir) if log_dir else Path(settings.LOG_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root / LOG_FILENAME


def record_feature_request(
    analyses: List[Dict[str, Any]],
    user_id: Optional[int],
    username: Optional[str],
    source: str = "paper2agent",
    session_id: Optional[str] = None,
    context: Optional[str] = None,
    log_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Append one submission to the JSONL log; return the stored entry."""
    clean = []
    for a in analyses:
        name = str(a.get("name") or "").strip()
        if not name:
            continue
        clean.append({
            "name": name,
            "omics_type": (a.get("omics_type") or None),
        })
    if not clean:
        raise ValueError("no usable analysis names in request")

    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "user_id": user_id,
        "username": username,
        "source": source,
        "session_id": session_id,
        "context": context,
        "analyses": clean,
    }
    path = _log_path(log_dir)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    logger.info(
        "feature request recorded: user=%s source=%s analyses=%s",
        username, source, [a["name"] for a in clean],
    )
    return entry


def load_requests(log_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Read all submissions; tolerate and skip corrupt lines."""
    path = _log_path(log_dir)
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            logger.warning(f"skipping corrupt line in {path.name}: {line[:80]}")
    return entries


def aggregate_by_name(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rank requested analyses by frequency (case-insensitive name key)."""
    counts: Counter = Counter()
    display: Dict[str, str] = {}
    omics: Dict[str, Counter] = {}
    users: Dict[str, set] = {}
    last_ts: Dict[str, str] = {}
    for e in entries:
        for a in e.get("analyses", []):
            key = a["name"].strip().lower()
            counts[key] += 1
            display.setdefault(key, a["name"].strip())
            if a.get("omics_type"):
                omics.setdefault(key, Counter())[a["omics_type"]] += 1
            if e.get("username"):
                users.setdefault(key, set()).add(e["username"])
            last_ts[key] = max(last_ts.get(key, ""), e.get("ts", ""))
    ranked = []
    for key, n in counts.most_common():
        top_omics = omics[key].most_common(1)[0][0] if key in omics else None
        ranked.append({
            "name": display[key],
            "count": n,
            "n_users": len(users.get(key, ())),
            "omics_type": top_omics,
            "last_requested": last_ts.get(key),
        })
    return ranked


def render_pool_section(ranked: List[Dict[str, Any]]) -> str:
    """Render the markdown table for the requirement-pool user-gap section."""
    lines = [
        POOL_BEGIN,
        "",
        f"共 {sum(r['count'] for r in ranked)} 次提交，{len(ranked)} 个去重条目。"
        f"（自动生成于 {datetime.now(timezone.utc).date().isoformat()}，"
        "由 `scripts/aggregate_feature_requests.py` 更新）",
        "",
        "| 排名 | 用户请求的分析 | 频次 | 用户数 | 组学类型 | 最近请求 |",
        "|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(ranked, 1):
        lines.append(
            f"| {i} | {r['name']} | {r['count']} | {r['n_users']} "
            f"| {r['omics_type'] or '—'} | {(r['last_requested'] or '')[:10]} |"
        )
    if not ranked:
        lines.append("| — | （暂无用户提交） | | | | |")
    lines += ["", POOL_END]
    return "\n".join(lines)


def update_requirement_pool(
    pool_path: Path,
    log_dir: Optional[Path] = None,
) -> int:
    """Rewrite the user-gap section of the requirement pool doc.

    If the markers are absent, appends a new section at the end. Returns the
    number of distinct analyses ranked.
    """
    ranked = aggregate_by_name(load_requests(log_dir))
    section = render_pool_section(ranked)
    pool_path = Path(pool_path)
    text = pool_path.read_text(encoding="utf-8") if pool_path.exists() else ""

    if POOL_BEGIN in text and POOL_END in text:
        pre = text.split(POOL_BEGIN)[0].rstrip() + "\n\n"
        post = text.split(POOL_END)[1].lstrip("\n")
        new_text = pre + section + "\n" + post
    else:
        header = "## 用户反馈缺口（paper2agent unmatched_analyses 提交）\n\n"
        new_text = text.rstrip() + "\n\n" + header + section + "\n" if text else (
            "# Meta2bAnalyst 模块开发需求池\n\n" + header + section + "\n"
        )
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    pool_path.write_text(new_text, encoding="utf-8")
    return len(ranked)
