"""Deterministic entity resolution for LLM-authored plan parameters.

MetaboT (Bekbergenova et al., J Cheminformatics 18:146, 2026) measured that
hallucinated identifiers dominate single-model failures (96% of failing
queries used raw labels instead of resolved identifiers). Their remedy --
never let the LLM mint identifiers from parametric memory -- applies to us
as: every entity an LLM plan names (metadata column, group level) is
resolved against the session's actual tables here, deterministically,
before execution.

Resolution cascade per entity:

    exact -> normalized (case/separator-insensitive) -> token-subset
          -> role synonyms -> fuzzy (difflib, stdlib)

(token-subset precedes the synonyms because "age_years" naming the real
Age column is stronger evidence than the word-overlap synonym tier, which
would otherwise pick whichever role synonym happens to come first)

Every hit carries its method and similarity so the executor can disclose
the provenance as a ``param_correction`` (kind = ``column_<method>`` /
``level_<method>``). Two safety guards keep the fuzzy tiers honest:

- ambiguity guard: when two different candidates score within
  ``AMBIGUITY_MARGIN`` of the best match, nothing is resolved (a wrong
  auto-correction is worse than the module's own "column not found");
- generic-token rule: token-subset matches only count when the surplus
  tokens are generic decorations ("years", "value", ...), so
  "age_years" -> "Age" resolves but "group_status" stays ambiguous
  between "Group" and "Status".
"""
from __future__ import annotations

import difflib
from typing import Any, List, NamedTuple, Optional, Sequence, Tuple

#: similarity a difflib hit must reach to auto-apply
FUZZY_THRESHOLD = 0.80
#: token-subset matches (curated, safe decorations) score just above it
SUBSET_SCORE = 0.85
#: best and second-best closer than this = ambiguous, refuse to guess
AMBIGUITY_MARGIN = 0.03
#: decorations that make a longer LLM name a harmless superset of a real
#: column name ("age_years" -> "Age", "bmi_value" -> "BMI")
_GENERIC_TOKENS = {
    "years", "year", "value", "values", "column", "col", "id", "ids",
    "name", "level", "score", "index", "status", "type", "data", "num",
    "number", "code", "label", "grouping", "category", "group", "grp",
}


def _norm_key(value: Any) -> str:
    return str(value).strip().lower().replace(" ", "_").replace("-", "_")


def _tokens(norm: str) -> List[str]:
    return [t for t in norm.split("_") if t]


class Resolution(NamedTuple):
    """A resolved entity plus how it was resolved, for disclosure."""
    name: str
    method: str      # exact | normalized | synonym | subset | fuzzy
    similarity: float


def _fuzzy_scores(query_norm: str, candidates: Sequence[str]) -> List[Tuple[str, float]]:
    """difflib similarity of ``query_norm`` against each candidate (already
    normalized by the caller). Same-column duplicates collapse to the max."""
    scores: dict = {}
    for cand in candidates:
        ratio = difflib.SequenceMatcher(None, query_norm, cand).ratio()
        if ratio > scores.get(cand, 0.0):
            scores[cand] = ratio
    return sorted(scores.items(), key=lambda kv: -kv[1])


def _best_unambiguous(scored: List[Tuple[str, float]], threshold: float) -> Optional[Tuple[str, float]]:
    """Top hit only when it clears ``threshold`` AND is not statistically
    tied with a different candidate."""
    if not scored:
        return None
    best, best_score = scored[0]
    if best_score < threshold:
        return None
    if len(scored) > 1 and scored[1][1] >= best_score - AMBIGUITY_MARGIN:
        return None
    return best, best_score


def resolve_column(
    value: Any,
    columns: List[str],
    synonyms: Tuple[str, ...] = (),
    numeric_columns: Optional[List[str]] = None,
) -> Optional[Resolution]:
    """Resolve a requested column name against the actual table columns.

    ``numeric_columns`` (a subset of ``columns``): when given, fuzzy-tier
    hits are only accepted on numeric columns -- an outcome/target must
    never fuzzy-snap onto a grouping variable. Exact/normalized/synonym
    tiers stay unrestricted because an LLM naming a real column by either
    of those forms is intent, not noise.
    """
    if not isinstance(value, str) or not value.strip() or not columns:
        return None
    if value in columns:
        return Resolution(value, "exact", 1.0)

    norm_map: dict = {}
    for c in columns:
        norm_map.setdefault(_norm_key(c), c)

    key = _norm_key(value)
    if key in norm_map:
        return Resolution(norm_map[key], "normalized", 1.0)

    # token-subset: the LLM name is the real column plus generic decoration
    q_tokens = set(_tokens(key))
    if len(q_tokens) > 1:
        subset_hits = [
            c for norm, c in norm_map.items()
            if q_tokens > set(_tokens(norm))            # strict superset
            and (q_tokens - set(_tokens(norm))) <= _GENERIC_TOKENS
            and (numeric_columns is None or c in numeric_columns)
        ]
        # two different columns both explain the name -> ambiguous
        if len({*subset_hits}) == 1:
            return Resolution(subset_hits[0], "subset", SUBSET_SCORE)
        if len(subset_hits) > 1:
            return None

    # role synonyms (strong terms first, mirroring the executor's ordering)
    synset = {_norm_key(s) for s in synonyms}
    if synset and (key in synset or (synset & set(key.split("_")))):
        for s in synonyms:
            hit = norm_map.get(_norm_key(s))
            if hit is not None:
                return Resolution(hit, "synonym", 1.0)

    # difflib fuzzy (full string)
    scored = _fuzzy_scores(key, list(norm_map))
    while scored:
        hit = _best_unambiguous(scored, FUZZY_THRESHOLD)
        if hit is None:
            return None
        cand_norm, ratio = hit
        column = norm_map[cand_norm]
        if numeric_columns is None or column in numeric_columns:
            return Resolution(column, "fuzzy", round(ratio, 3))
        # right string, wrong dtype: drop it and consider the runner-up
        # (only when the runner-up is NOT its duplicate for another column)
        scored = [(c, s) for c, s in scored if c != cand_norm]

    return None


def resolve_group_level(value: Any, levels: Sequence[str]) -> Optional[Resolution]:
    """Resolve a requested group level ("controls", "treated group") against
    the actual levels of a grouping column."""
    if not isinstance(value, str) or not value.strip() or not levels:
        return None
    levels = [str(v) for v in levels]
    if value in levels:
        return Resolution(value, "exact", 1.0)

    norm_map: dict = {}
    for lv in levels:
        norm_map.setdefault(_norm_key(lv), lv)
    key = _norm_key(value)
    if key in norm_map:
        return Resolution(norm_map[key], "normalized", 1.0)

    # containment: one side contains the other ("controls" contains
    # "control"; "treated group" contains "treated") and the surplus is a
    # plural suffix or generic decoration
    for norm, lv in norm_map.items():
        shorter, longer = (key, norm) if len(key) <= len(norm) else (norm, key)
        if len(shorter) >= 3 and shorter in longer:
            remainder = longer.replace(shorter, "", 1).strip("_")
            if (not remainder or len(remainder) <= 1
                    or set(_tokens(remainder)) <= _GENERIC_TOKENS):
                return Resolution(lv, "subset", SUBSET_SCORE)

    scored = _fuzzy_scores(key, list(norm_map))
    hit = _best_unambiguous(scored, FUZZY_THRESHOLD)
    if hit is None:
        return None
    return Resolution(norm_map[hit[0]], "fuzzy", round(hit[1], 3))
