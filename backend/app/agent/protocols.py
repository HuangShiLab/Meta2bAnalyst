"""Analysis protocols: literature-grounded analysis orders for the agent.

A protocol is the third plan template next to playbooks and paper2agent.
Where a playbook encodes the analysis practice for a *class of studies*, a
protocol records an *analysis order proposed in the literature* - here the
eight-step order that a Chinese reading guide to Muller, Bamberger &
Borenstein (Nat. Microbiol. 2026) proposes for metagenome + metabolome data -
together with each step's goal, decision points and pitfalls, the methods the
source names for it, and Meta2bAnalyst's own mapping of those methods onto
registered modules, with fidelity and an explicit "not provided" list.

Provenance is kept straight on purpose: the review itself organises methods
by four research questions and contains no numbered protocol, so the eight
steps are attributed to the reading guide, never to the review.

Protocols live as JSON files in ./protocols/. Everything a protocol says
about the platform (module names, fidelity, resources) is joined at load time
from the module registry, so a method row can never point at a module that
does not exist, and the fidelity label shown is the one the module itself
declares.

The quick-reference table doubles as a method selector: ``select_methods``
matches a free-text question against the table's rows and returns the rows
with their platform mapping - never a plan. Choosing what to run stays with
the user; the playbooks referenced by the protocol are the runnable starting
points.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

PROTOCOLS_DIR = Path(__file__).parent / "protocols"

DEFAULT_PROTOCOL = "multiomics_muller2026"

#: fidelity vocabulary of the module registry, in the words a user reads
FIDELITY_LABELS_ZH: Dict[str, str] = {
    "published software": "官方软件（通过发表该方法的软件包运行）",
    "reimplementation": "如实重实现（按原论文模型重写，不是原软件包）",
    "in the style of": "in the style of（按同一思路实现，不是已发表的方法本身）",
    "approximation": "近似（结果中明示为近似）",
}


class ProtocolError(ValueError):
    """Raised for malformed protocol files or unknown protocol ids."""


_cache: Optional[Dict[str, Dict[str, Any]]] = None


def _load_all() -> Dict[str, Dict[str, Any]]:
    global _cache
    if _cache is None:
        protocols: Dict[str, Dict[str, Any]] = {}
        for path in sorted(PROTOCOLS_DIR.glob("*.json")):
            proto = json.loads(path.read_text(encoding="utf-8"))
            validate_protocol(proto)
            protocols[proto["id"]] = proto
        _cache = protocols
    return _cache


def _module_ids(value: Any) -> Iterator[str]:
    """Every module id in a protocol fragment (strings, or dicts with ``module``)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        if isinstance(value.get("module"), str):
            yield value["module"]
        for key in ("steps", "pitfalls", "method_table", "rows", "platform", "modules"):
            if key in value:
                yield from _module_ids(value[key])
    elif isinstance(value, list):
        for item in value:
            yield from _module_ids(item)


def validate_protocol(proto: Dict[str, Any]) -> None:
    """Fail fast on malformed protocol files (also exercised by tests)."""
    from app.agent.module_registry import MODULE_REGISTRY

    for key in ("id", "title", "title_en", "summary", "source", "steps",
                "pitfalls", "method_table", "playbooks"):
        if key not in proto:
            raise ProtocolError(f"protocol missing required key: {key}")
    steps = proto["steps"]
    numbers = [s["n"] for s in steps]
    if numbers != list(range(1, len(steps) + 1)):
        raise ProtocolError(f"{proto['id']}: steps must be numbered 1..n")
    for module in _module_ids(proto):
        if module not in MODULE_REGISTRY:
            raise ProtocolError(
                f"{proto['id']}: unknown module '{module}' (not in MODULE_REGISTRY)")
    for entry in proto["method_table"]["rows"]:
        for item in entry.get("platform", []):
            if not (item.get("module") or item.get("playbook")):
                raise ProtocolError(
                    f"{proto['id']}: platform entry without module or playbook: {item}")
            if not item.get("method"):
                raise ProtocolError(f"{proto['id']}: platform entry without a method label")
        if not entry.get("tags"):
            raise ProtocolError(
                f"{proto['id']}: method-table row without selector tags: "
                f"{entry.get('question_zh')}")
    row_steps = {r["step"] for r in proto["method_table"]["rows"]}
    if not row_steps <= set(numbers):
        raise ProtocolError(
            f"{proto['id']}: method-table rows point at steps outside 1..{len(steps)}")
    for entry in proto["playbooks"]:
        if not entry.get("id") or not entry.get("steps"):
            raise ProtocolError(f"{proto['id']}: playbook entry needs id and steps")


def _fidelity_label(fidelity: Optional[str]) -> str:
    return FIDELITY_LABELS_ZH.get(fidelity or "", fidelity or "")


def _module_card(module: str) -> Dict[str, Any]:
    """Registry facts about a module, as shown next to a method-table row."""
    from app.agent.module_registry import MODULE_REGISTRY

    spec = MODULE_REGISTRY.get(module)
    if spec is None:  # validate_protocol forbids this; kept for joined payloads
        return {"module": module, "available": False}
    return {
        "module": module,
        "available": True,
        "category": spec.category,
        "description": spec.description,
        "fidelity": spec.fidelity or "",
        "fidelity_zh": _fidelity_label(spec.fidelity),
        "fidelity_note": spec.fidelity_note or "",
        "resources": spec.resources or "",
        "reference": spec.reference or "",
        "input_requirements": dict(spec.input_requirements or {}),
    }


def _playbook_card(playbook_id: str) -> Dict[str, Any]:
    from app.agent.playbooks import list_playbooks

    for card in list_playbooks():
        if card["id"] == playbook_id:
            return dict(card, available=True)
    return {"id": playbook_id, "available": False}


def _runtime_engines() -> Dict[str, Any]:
    """Which optional engines THIS deployment can reach (probed, cached by the
    services; reported only on request because the first probe starts R)."""
    out: Dict[str, Any] = {}
    try:
        from app.services.r_analysis import rpy2_available
        out["R (rpy2)"] = bool(rpy2_available())
    except Exception as exc:  # pragma: no cover - broken installation
        out["R (rpy2)"] = f"probe failed: {exc}"
    try:
        from app.services.r_mixomics import mixomics_available
        out["R mixOmics (DIABLO, sPLS)"] = bool(mixomics_available())
    except Exception as exc:  # pragma: no cover
        out["R mixOmics (DIABLO, sPLS)"] = f"probe failed: {exc}"
    try:
        from app.services.r_wgcna import wgcna_available
        out["R WGCNA"] = bool(wgcna_available())
    except Exception as exc:  # pragma: no cover
        out["R WGCNA"] = f"probe failed: {exc}"
    try:
        from app.services.mofa import mofapy2_available
        out["mofapy2 (MOFA+)"] = bool(mofapy2_available())
    except Exception as exc:  # pragma: no cover
        out["mofapy2 (MOFA+)"] = f"probe failed: {exc}"
    return out


def _source_card(proto: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": proto["id"],
        "version": proto.get("version", ""),
        "title": proto["title"],
        "title_en": proto["title_en"],
        "summary": proto["summary"],
        "summary_en": proto.get("summary_en", ""),
        "source": proto["source"],
    }


def list_protocols() -> List[Dict[str, Any]]:
    """Card-level metadata for the protocol picker."""
    cards = []
    for proto in _load_all().values():
        cards.append(dict(
            _source_card(proto),
            n_steps=len(proto["steps"]),
            n_method_rows=len(proto["method_table"]["rows"]),
            n_not_provided=len(proto["unavailable"]),
            playbooks=[_playbook_card(e["id"]) for e in proto["playbooks"]],
        ))
    return cards


def get_protocol(protocol_id: str = DEFAULT_PROTOCOL,
                 runtime: bool = False) -> Dict[str, Any]:
    """Full protocol with every platform mapping joined to the registry."""
    try:
        proto = _load_all()[protocol_id]
    except KeyError:
        raise ProtocolError(
            f"Unknown protocol '{protocol_id}'. Available: {sorted(_load_all())}")

    def _joined(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for entry in entries:
            if entry.get("module"):
                out.append(dict(entry, **_module_card(entry["module"])))
            else:
                out.append(dict(entry, **_playbook_card(entry["playbook"])))
        return out

    steps = [dict(step, platform=[_module_card(m) for m in step["modules"]])
             for step in proto["steps"]]
    pitfalls = [dict(p, platform=[_module_card(m) for m in p.get("modules", [])])
                for p in proto["pitfalls"]]
    rows = [dict(row, platform=_joined(row.get("platform", [])))
            for row in proto["method_table"]["rows"]]
    playbooks = [dict(entry, **_playbook_card(entry["id"]))
                 for entry in proto["playbooks"]]
    out = dict(proto)
    out.update({
        "steps": steps,
        "pitfalls": pitfalls,
        "method_table": dict(proto["method_table"], rows=rows),
        "playbooks": playbooks,
        "fidelity_labels": FIDELITY_LABELS_ZH,
    })
    if runtime:
        out["engines_here"] = _runtime_engines()
    return out


# ── method selector ───────────────────────────────────────────────────────

#: ASCII tags match as whole words; this suffix lets a tag's last word agree
#: with the question ("predict metabolite" also hears "predicts metabolites")
_SUFFIX = r"(?:e?s|e?d|ing)?"


def _tag_hit(tag: str, q: str) -> bool:
    """ASCII tags match as whole words (plural / verb endings allowed on each
    word), Chinese tags as substrings - so the short tag ``cca`` never fires
    inside another word while ``亚型`` still fires inside a sentence."""
    if tag.isascii():
        words = tag.split()
        body = r"\s+".join(re.escape(w) + _SUFFIX for w in words)
        return re.search(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])", q) is not None
    return tag in q


def _playbooks_for_steps(protocol: Dict[str, Any], step_numbers) -> List[str]:
    wanted = set(step_numbers)
    ids: List[str] = []
    for entry in protocol["playbooks"]:
        if wanted & set(entry["steps"]) and entry["id"] not in ids:
            ids.append(entry["id"])
    return ids


# table rows name two not-provided methods in Chinese; the reference list uses the English names
_NOT_PROVIDED_ALIASES = {"Anansi 内置数据库": "Anansi database", "宏蛋白质基因组学": "Metaproteogenomics"}


def _not_provided_references(protocol: Dict[str, Any]) -> Dict[str, str]:
    """method name -> verified citation, for the methods the platform does not run."""
    refs: Dict[str, str] = {}
    for entry in protocol.get("unavailable", []):
        if entry.get("reference"):
            refs[entry["method"]] = entry["reference"]
    for zh_name, en_name in _NOT_PROVIDED_ALIASES.items():
        if en_name in refs:
            refs[zh_name] = refs[en_name]
    return refs


def _with_reference(item: Dict[str, Any], refs: Dict[str, str]) -> Dict[str, Any]:
    reference = refs.get(item.get("method", ""))
    return dict(item, reference=reference) if reference else dict(item)


def _row_with_references(row: Dict[str, Any], score: int, hits: List[str],
                         refs: Dict[str, str]) -> Dict[str, Any]:
    """Copy of a table row whose not-provided items carry their verified citation."""
    return dict(row, score=score, matched_tags=hits,
                not_provided=[_with_reference(item, refs) for item in row.get("not_provided", [])])


def select_methods(query: str,
                   protocol_id: str = DEFAULT_PROTOCOL) -> Dict[str, Any]:
    """Match a free-text question against the protocol's quick-reference table.

    Returns the matched rows with their platform mapping, what is not
    provided for them, and the playbooks that cover the matched steps. With
    no matching row the whole table is returned and ``matched`` is False -
    the selector never guesses a single method from an unrelated question.
    """
    protocol = get_protocol(protocol_id)
    q = (query or "").strip().lower()
    rows = protocol["method_table"]["rows"]
    refs = _not_provided_references(protocol)
    scored = []
    for index, row in enumerate(rows):
        hits = [tag for tag in row.get("tags", []) if _tag_hit(tag, q)]
        if hits:
            scored.append((len(hits), -index, row, hits))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    matched = [_row_with_references(row, score, hits, refs) for score, _idx, row, hits in scored]
    if matched:
        chosen = matched
    else:
        chosen = [_row_with_references(row, 0, [], refs) for row in rows]
    steps = {row["step"] for row in chosen}
    # playbooks covering the matched steps, plus any playbook a matched row
    # names directly (e.g. the longitudinal playbook for the time-course row)
    playbook_ids = _playbooks_for_steps(protocol, steps)
    for row in chosen:
        for entry in row.get("platform", []):
            if entry.get("playbook") and entry["playbook"] not in playbook_ids:
                playbook_ids.append(entry["playbook"])
    return {
        "protocol": _source_card(protocol),
        "query": query,
        "matched": bool(matched),
        "rows": chosen,
        "not_provided": [item for row in chosen for item in row.get("not_provided", [])],
        "playbooks": [_playbook_card(pid) for pid in playbook_ids],
        "note_zh": protocol["method_table"].get("note_zh", ""),
        "note_en": protocol["method_table"].get("note_en", ""),
        "fidelity_labels": FIDELITY_LABELS_ZH,
    }


def protocol_notes_for_plan(query: str,
                            protocol_id: str = DEFAULT_PROTOCOL,
                            limit: int = 4) -> List[str]:
    """Planner-facing summary of ``select_methods``: one note per matched row.

    Used for advisory plans ("which method should I use for ..."), where the
    answer is a recommendation, not a DAG.
    """
    try:
        selection = select_methods(query, protocol_id)
    except ProtocolError as exc:  # malformed protocol must not break planning
        logger.warning("protocol selector unavailable: %s", exc)
        return []
    if not selection["matched"]:
        # nothing specific: for a multi-omics question still point at the table
        if re.search(r"multi[- ]?omics|多组学|宏基因组|metagenom|代谢组|metabolom|integrat|整合",
                     query or "", re.IGNORECASE):
            return [
                "No single quick-reference row matches this question; "
                "GET /agent/method-selector (empty q) returns the whole table with the "
                "platform modules, fidelity and what is not provided, and "
                "GET /agent/protocols/multiomics_muller2026 the eight-step order with its "
                "decision points and pitfalls."
            ]
        return []
    notes = []
    for row in selection["rows"][:limit]:
        modules = ", ".join(
            e["module"] if e.get("module") else f"playbook {e['playbook']}"
            for e in row["platform"])
        missing = ", ".join(e["method"] for e in row["not_provided"])
        text = f"Method selector - {row['question_zh']} ({row['question_en']}): "
        text += (f"available here: {modules}" if modules
                 else "no module on this platform answers this")
        if missing:
            text += f"; not provided: {missing}"
        notes.append(text)
    notes.append(
        "Method selector rows come from the quick-reference table of the reading "
        "guide to Muller, Bamberger & Borenstein (Nat. Microbiol. 2026); "
        "GET /agent/method-selector?q=... returns them with fidelity labels.")
    return notes
