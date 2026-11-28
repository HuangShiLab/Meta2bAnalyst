"""Feature-request intake: JSONL recording, aggregation, pool rendering."""
import json

import pytest

from app.services.feature_requests import (
    POOL_BEGIN,
    POOL_END,
    aggregate_by_name,
    load_requests,
    record_feature_request,
    render_pool_section,
    update_requirement_pool,
)


def _entry(log_dir, name="SparCC network analysis", user="student01", **kw):
    return record_feature_request(
        analyses=[{"name": name, "omics_type": kw.pop("omics_type", "microbiome")}],
        user_id=2 if user else None,
        username=user,
        source="paper2agent",
        session_id="sess-1",
        log_dir=log_dir,
        **kw,
    )


class TestRecord:
    def test_appends_structured_jsonl(self, tmp_path):
        entry = _entry(tmp_path)
        lines = (tmp_path / "feature_requests.jsonl").read_text().splitlines()
        assert len(lines) == 1
        stored = json.loads(lines[0])
        assert stored["username"] == "student01"
        assert stored["user_id"] == 2
        assert stored["source"] == "paper2agent"
        assert stored["analyses"] == [
            {"name": "SparCC network analysis", "omics_type": "microbiome"}
        ]
        assert stored["ts"] == entry["ts"]

    def test_multiple_submissions_append(self, tmp_path):
        _entry(tmp_path, name="A")
        _entry(tmp_path, name="B")
        assert len(load_requests(tmp_path)) == 2

    def test_empty_names_rejected(self, tmp_path):
        with pytest.raises(ValueError):
            record_feature_request(
                analyses=[{"name": "  "}, {}],
                user_id=None, username=None, log_dir=tmp_path,
            )
        assert load_requests(tmp_path) == []

    def test_corrupt_lines_skipped(self, tmp_path):
        _entry(tmp_path)
        with (tmp_path / "feature_requests.jsonl").open("a") as fh:
            fh.write("{not json\n")
        assert len(load_requests(tmp_path)) == 1


class TestAggregate:
    def test_frequency_ranking_and_case_insensitive_dedup(self, tmp_path):
        _entry(tmp_path, name="SparCC", user="u1")
        _entry(tmp_path, name="sparcc", user="u2")
        _entry(tmp_path, name="DIABLO integration", user="u1")
        ranked = aggregate_by_name(load_requests(tmp_path))
        assert [r["name"] for r in ranked] == ["SparCC", "DIABLO integration"]
        assert ranked[0]["count"] == 2
        assert ranked[0]["n_users"] == 2
        assert ranked[1]["count"] == 1

    def test_render_empty_pool(self):
        section = render_pool_section([])
        assert POOL_BEGIN in section and POOL_END in section
        assert "暂无用户提交" in section


class TestPoolUpdate:
    def test_creates_pool_file_when_missing(self, tmp_path):
        _entry(tmp_path / "logs")
        pool = tmp_path / "docs" / "requirement_pool.md"
        n = update_requirement_pool(pool, log_dir=tmp_path / "logs")
        assert n == 1
        text = pool.read_text()
        assert "用户反馈缺口" in text
        assert "SparCC network analysis" in text

    def test_rewrites_only_marked_section(self, tmp_path):
        logs = tmp_path / "logs"
        _entry(logs, name="A")
        pool = tmp_path / "requirement_pool.md"
        update_requirement_pool(pool, log_dir=logs)
        pool.write_text(
            "# 需求池\n\n## 文献驱动缺口\n\n手工内容保留\n\n"
            + pool.read_text().split("## 用户反馈缺口")[1]
        )
        _entry(logs, name="B")
        update_requirement_pool(pool, log_dir=logs)
        text = pool.read_text()
        assert "手工内容保留" in text          # untouched sections survive
        assert "| A |" in text and "| B |" in text
        assert text.count(POOL_BEGIN) == 1      # no duplicated sections
