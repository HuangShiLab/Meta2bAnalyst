"""Papers whose plan-from-paper result the platform keeps on file.

Reading a paper needs the LLM.  When the LLM cannot be reached -- rate-limited,
out of quota, not configured -- a paper the platform has already mapped is
served from ``knowledge/paper_plans/`` instead of failing: the same kind of
plan plan-from-paper returns, with its provenance (when and how it was made)
stated in the result, and still only a *proposal* the user confirms.

A saved plan is never preferred over a fresh reading: it is older than the
registry (modules added later are missing from it), so it is used only when
the fresh reading is impossible.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

KNOWN_PAPERS_DIR = Path(__file__).resolve().parents[1] / "knowledge" / "paper_plans"

#: a DOI as it appears in running text; trailing punctuation belongs to the sentence
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\[\]]+)", re.I)
_TRAILING = ".,;:)]}'\""
_PMID_RE = re.compile(r"\bPMID:\s*(\d{6,9})", re.I)
_PMCID_RE = re.compile(r"\b(PMC\d{4,9})\b", re.I)

#: Where a paper says who it is: its own DOI / PMID / PMCID sit on the first
#: page, its title at the very top.  Identifiers further down belong to the
#: reference list -- a paper *citing* a known paper must not be served that
#: paper's plan.
_HEAD_CHARS = 8000
_TITLE_CHARS = 2500

_CACHE: Dict[str, Any] = {"mtime": None, "records": {}}


def _read_all() -> Dict[str, Dict[str, Any]]:
    records: Dict[str, Dict[str, Any]] = {}
    for path in sorted(KNOWN_PAPERS_DIR.glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("known paper %s could not be read: %s", path.name, e)
            continue
        if not isinstance(rec, dict) or not rec.get("id") or not rec.get("doi") or not rec.get("steps"):
            logger.warning("known paper %s lacks id, doi or steps; skipped", path.name)
            continue
        records[str(rec["id"])] = rec
    return records


def load_known_papers() -> Dict[str, Dict[str, Any]]:
    """id -> record; re-read after a record file changed (a deploy)."""
    newest = max((p.stat().st_mtime for p in KNOWN_PAPERS_DIR.glob("*.json")), default=0.0)
    if _CACHE["mtime"] != newest:
        _CACHE["records"] = _read_all()
        _CACHE["mtime"] = newest
    return _CACHE["records"]


def citation(record: Dict[str, Any]) -> str:
    """"Zhang et al. 2026, Microbiome" -- short, for messages and plan titles."""
    return f"{record.get('authors_short') or 'et al.'} {record.get('year')}, {record.get('journal') or 'n/a'}"


def list_known_papers() -> List[Dict[str, Any]]:
    """The records without their steps, newest paper first."""
    out = []
    for rec in load_known_papers().values():
        out.append({k: v for k, v in rec.items() if k != "steps"} | {"n_steps": len(rec["steps"])})
    out.sort(key=lambda r: (-(r.get("year") or 0), r.get("id")))
    return out


def normalise_doi(doi: str) -> str:
    """Lower-case, without a resolver prefix or sentence punctuation."""
    d = str(doi).strip()
    d = re.sub(r"^(?:https?://)?(?:dx\.)?doi\.org/", "", d, flags=re.I)
    d = re.sub(r"^doi:\s*", "", d, flags=re.I)
    return d.rstrip(_TRAILING).lower()


def extract_dois(text: str) -> List[tuple]:
    """``(position, normalised DOI)`` for every DOI in ``text``, in order."""
    found: List[tuple] = []
    seen = set()
    for m in _DOI_RE.finditer(text or ""):
        d = normalise_doi(m.group(1))
        if "/" in d and d not in seen:
            seen.add(d)
            found.append((m.start(1), d))
    return found


def _squash(text: str) -> str:
    """Letters and digits only, lower-case: line breaks, hyphenation at a line
    end and typographic dashes in a PDF then do not matter."""
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def match_known_paper(text: str) -> Optional[Dict[str, Any]]:
    """The saved record for the paper ``text`` was taken from, if any.

    Matched by its title (letters and digits only, at the top of the text),
    then by DOI, PMID or PMCID (first page only, the first one that
    appears).  Returns the record with ``matched_by`` added; ``None`` for any
    other text, so a paper that merely cites a known one is never mistaken
    for it.
    """
    records = load_known_papers()
    if not records or not text:
        return None
    top = _squash(text[:_TITLE_CHARS])
    for rec in records.values():
        title = _squash(rec.get("title") or "")
        if len(title) >= 25 and title in top:
            return dict(rec, matched_by="title")

    head = text[:_HEAD_CHARS]
    mine: Dict[str, Dict[str, Any]] = {}       # normalised identifier -> record
    for rec in records.values():
        for how in ("doi", "pmid", "pmcid"):
            value = str(rec.get(how) or "")
            if value:
                mine[normalise_doi(value) if how == "doi" else value.upper()] = rec
    found = extract_dois(head)
    for pattern in (_PMID_RE, _PMCID_RE):
        found += [(m.start(1), m.group(1).upper()) for m in pattern.finditer(head)]
    # the paper's own identifier is the first one on its first page
    for _pos, value in sorted(found):
        if value in mine:
            how = "doi" if "/" in value else ("pmid" if value.isdigit() else "pmcid")
            return dict(mine[value], matched_by=how)
    return None


def saved_plan_result(record: Dict[str, Any], reason: str,
                      llm_error: Optional[str] = None) -> Dict[str, Any]:
    """The saved plan in the shape of ``paper_to_plan.plan_from_text``.

    The steps go through the same validator as a fresh plan, so a module that
    has since been removed cannot reach the executor.
    """
    from app.agent.planner import AnalysisPlanner, ExecutionPlan, _estimate_time

    steps = AnalysisPlanner._validate_llm_steps(record.get("steps") or [])
    if not steps:
        raise ValueError(f"the saved plan for {record['id']} has no executable step")
    who = citation(record)
    plan = ExecutionPlan(
        query=f"Reproduce the analysis workflow of {who} (doi:{record['doi']})",
        steps=steps,
        estimated_time=_estimate_time(len(steps)),
        notes=[
            f"Saved plan: the platform's plan for {who} (doi:{record['doi']}), kept on "
            f"{record.get('saved')}; the uploaded file was NOT re-read this time because "
            f"the LLM was unavailable ({reason}).",
            "Review it like any plan-from-paper proposal: modules added to the platform after "
            "the plan was saved are not in it.",
        ],
    )
    return {
        "plan": plan,
        "analyses_found": list(record.get("analyses_found") or []),
        "unmatched_analyses": list(record.get("unmatched_analyses") or []),
        "plan_provenance": "saved_plan",
        "saved_plan": {
            "id": record["id"],
            "title": record.get("title"),
            "citation": who,
            "doi": record.get("doi"),
            "pmid": record.get("pmid"),
            "pmcid": record.get("pmcid"),
            "journal": record.get("journal"),
            "year": record.get("year"),
            "saved": record.get("saved"),
            "how_it_was_made": record.get("provenance"),
            "matched_by": record.get("matched_by"),
            "reason": reason,
            "llm_error": llm_error,
        },
        "built_with": _built_with_of(record),
    }


def _built_with_of(record: Dict[str, Any]) -> Dict[str, Any]:
    """The saved plan's record in the shape of paper_to_plan.built_with.

    The model is read from the provenance sentence the plan was saved with; a plan
    written by hand, or one whose generating model was not recorded, has none. The
    registry a saved plan was read with is the registry of its date and is not
    reconstructed; the current count is given beside it.
    """
    from app.agent.module_registry import MODULE_REGISTRY

    made = record.get("provenance") or ""
    m = re.search(r"\(([^()]*?)\)", made)
    model = m.group(1) if (m and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]*", m.group(1))) else None
    return {"kind": "saved plan", "model": model, "provider": None, "on": record.get("saved"),
            "registry_modules": None, "registry_modules_now": len(MODULE_REGISTRY), "how_it_was_made": made}
