#!/usr/bin/env python3
"""Aggregate feature-request logs into docs/requirement_pool.md.

Reads the JSONL log written by the backend (POST /agent/feature-requests)
and rewrites the "用户反馈缺口" section of the requirement pool, ranked by
frequency.

Usage (dev workspace):
    python scripts/aggregate_feature_requests.py

Usage (against the running Docker stack):
    docker compose -f docker/docker-compose.yml exec -T backend \
        cat /app/logs/feature_requests.jsonl > /tmp/feature_requests.jsonl
    python scripts/aggregate_feature_requests.py --log /tmp/feature_requests.jsonl
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.services.feature_requests import (  # noqa: E402
    aggregate_by_name,
    load_requests,
    render_pool_section,
    POOL_BEGIN,
    POOL_END,
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--log", type=Path, default=None,
                    help="Path to feature_requests.jsonl (default: backend logs dir)")
    ap.add_argument("--pool", type=Path,
                    default=Path(__file__).resolve().parent.parent / "docs" / "requirement_pool.md",
                    help="Path to requirement_pool.md")
    args = ap.parse_args()

    if args.log:
        # load_requests expects a directory; point it at the file's parent
        # only when the file is named feature_requests.jsonl — otherwise read
        # the file directly.
        import json
        entries = []
        for line in args.log.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    else:
        entries = load_requests()

    ranked = aggregate_by_name(entries)
    section = render_pool_section(ranked)

    pool_path: Path = args.pool
    text = pool_path.read_text(encoding="utf-8") if pool_path.exists() else ""
    if POOL_BEGIN in text and POOL_END in text:
        pre = text.split(POOL_BEGIN)[0].rstrip() + "\n\n"
        post = text.split(POOL_END)[1].lstrip("\n")
        new_text = pre + section + "\n" + post
    else:
        header = "## 用户反馈缺口（paper2agent unmatched_analyses 提交）\n\n"
        new_text = (text.rstrip() + "\n\n" + header + section + "\n") if text else (
            "# Meta2bAnalyst 模块开发需求池\n\n" + header + section + "\n"
        )
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    pool_path.write_text(new_text, encoding="utf-8")
    print(f"需求池已更新：{len(ranked)} 个去重条目 → {pool_path}")


if __name__ == "__main__":
    main()
