"""Analysis playbooks: curated, study-type-keyed plan templates.

A playbook is the "article archetype" counterpart of paper2agent: where
plan-from-paper reproduces *one specific paper*, a playbook encodes the
common analysis practice for a *class* of studies (longitudinal multi-omics,
case-control 16S, ...), so users get a validated workflow by picking a card
instead of writing a prompt. Playbooks may belong to a *protocol*
(``protocol`` / ``protocol_steps`` keys; see ``app.agent.protocols``), which
records the literature-grounded analysis order they implement.

Playbooks live as JSON files in ./playbooks/. Each declares its required
data layers and metadata columns (roles like ``group_column``), and its
steps use ``{role}`` placeholders in params. Instantiation resolves the
placeholders against the session's actual metadata, reusing the executor's
column-snapping machinery so playbook, paper2agent, and LLM plans all speak
through the same normalization contract:

- user-supplied ``column_mapping`` wins;
- otherwise the role name snaps to the closest metadata column
  (exact -> normalized -> synonym group);
- ``reference_level``/``reference_group`` resolves against the *levels* of
  the resolved group column (first sorted level by default, which for
  time-ordered designs is the baseline);
- a required role that cannot be resolved is an honest error naming the
  missing role and the available columns — never a silently wrong analysis.

Three extensions serve the multi-omics protocol playbooks:

- **list roles** (``_LIST_ROLES``) resolve to a *list* of columns:
  ``covariate_columns`` auto-detects the metadata columns that look like
  covariates to adjust for (age, sex, BMI, batch, drugs, diet ...; never
  the grouping, subject, time or sample columns), and ``link_by`` is the
  design key (subject [+ timepoint] [+ site]) used to pair two omics layers
  whose sample IDs differ. An unresolved list role simply drops the param.
- **conditional steps** (``requires_roles``) are left out when one of the
  roles they need is unresolved - a session without a disease grouping gets
  the composition / association steps of the protocol and not a failing
  group comparison.
- every resolution, skip and auto-detection is recorded in ``corrections``
  so the confirm screen can disclose exactly how the template met the data.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.agent.executor import _COLUMN_SYNONYMS, _snap_column_name

logger = logging.getLogger(__name__)

PLAYBOOKS_DIR = Path(__file__).parent / "playbooks"

#: roles whose value is a metadata *level* of the resolved group column,
#: not a column name; they default to the FIRST sorted level (baseline:
#: DAY0/T0/Control in typical designs)
_LEVEL_ROLES = {"reference_level", "reference_group"}

#: level roles that default to the LAST sorted level instead — the
#: "after"/treatment side of a paired comparison (e.g. DAY28 vs DAY0)
_LAST_LEVEL_ROLES = {"comparison_group"}

#: roles whose value is a LIST of metadata columns
_LIST_ROLES = {"covariate_columns", "link_by"}

#: the plain roles the ``link_by`` design key is built from (subject is
#: mandatory, timepoint and site are added when they resolve)
_LINK_KEY_ROLES = ("subject_column", "time_column", "site_column")

# A playbook may override a role's synonyms (``role_synonyms``): the protocol
# playbooks keep "visit" / "timepoint" out of ``group_column``, because there
# the grouping is a disease / phenotype, not the follow-up visit.

#: role -> synonym set override (defaults to the executor's per-role set)
_ROLE_SYNONYMS: Dict[str, tuple] = {
    "group_column": _COLUMN_SYNONYMS.get("group_column", ()),
    "subject_column": _COLUMN_SYNONYMS.get("subject_column", ()),
    "time_column": _COLUMN_SYNONYMS.get("time_column", ()),
    "site_column": _COLUMN_SYNONYMS.get("site_column", ()),
    "batch_column": _COLUMN_SYNONYMS.get("batch_column", ()),
}

#: whole-word tokens (of a normalised metadata column name) that mark a
#: column as a covariate the association modules should adjust for - the
#: factors the eight-step protocol names: age, sex, drugs, diet, study batch
#: (and, in the review's 5-ASA example, disease severity)
_COVARIATE_TOKENS = frozenset({
    "age", "sex", "gender", "bmi", "weight", "height", "waist", "ethnicity", "race",
    "batch", "batches", "plate", "run", "lane", "cohort", "center", "centre", "country",
    "drug", "drugs", "medication", "medications", "medicine", "meds",
    "antibiotic", "antibiotics", "abx", "ppi", "pump", "proton", "metformin",
    "statin", "statins", "nsaid", "nsaids", "steroid", "steroids",
    "biologic", "biologics", "asa", "mesalazine", "mesalamine", "immunosuppressant",
    "diet", "diets", "dietary", "fiber", "fibre", "protein", "fat", "carb", "carbs",
    "carbohydrate", "calorie", "calories", "alcohol", "coffee", "meat", "vegetable",
    "smoking", "smoker", "tobacco", "cigarette",
    "severity", "activity", "mayo", "harvey", "scai",
})

#: tokens that mark a column as identity / design, never a covariate: the
#: sample's subject, the sample itself, when or where it was taken
_NEVER_COVARIATE_TOKENS = frozenset({
    "subject", "host", "individual", "participant", "patient", "donor", "person",
    "volunteer", "mouse", "sample", "specimen", "timepoint", "time", "visit",
    "week", "day", "month", "year", "date", "site", "location",
})

#: a covariate with more missing values than this is skipped rather than
#: silently throwing away that share of the samples
_COVARIATE_MAX_MISSING = 0.20

#: body measurements are covariates only when nothing else qualifies the name:
#: "Weight", "weight_kg" and "Body_weight" are; "Plaque_weight" (the mass of the
#: sampled plaque) or "Birth_weight" measure something else
_BODY_MEASUREMENT_TOKENS = frozenset({"weight", "height", "waist"})
_BODY_MEASUREMENT_MODIFIERS = frozenset({
    "body", "kg", "kgs", "lbs", "lb", "cm", "circumference", "hip", "index", "self",
    "reported", "measured", "current", "baseline",
})

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _name_tokens(column: Any) -> set:
    """Tokens of a column name: lower-cased, split on separators and camelCase."""
    norm = _CAMEL.sub("_", str(column))
    return {t for t in re.split(r"[^0-9a-z]+", norm.lower()) if t}


def detect_covariates(metadata_df: Optional[pd.DataFrame],
                      exclude: Tuple[str, ...] = ()) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Metadata columns that look like covariates to adjust for.

    Returns ``(found, skipped)``; ``skipped`` holds ``(column, reason)`` for
    columns that carry a covariate token but were left out (mostly missing,
    or an ID in disguise). Never returns a column in ``exclude`` (the
    resolved grouping, subject, time and site roles).
    """
    found: List[str] = []
    skipped: List[Tuple[str, str]] = []
    if metadata_df is None or metadata_df.empty:
        return found, skipped
    n = len(metadata_df)
    excluded = {str(c) for c in exclude}
    for col in metadata_df.columns:
        col = str(col)
        if col in excluded:
            continue
        tokens = _name_tokens(col)
        if not tokens or tokens & _NEVER_COVARIATE_TOKENS:
            continue
        if not tokens & _COVARIATE_TOKENS:
            continue
        if tokens & _BODY_MEASUREMENT_TOKENS \
                and not tokens <= _BODY_MEASUREMENT_TOKENS | _BODY_MEASUREMENT_MODIFIERS:
            skipped.append((col, "the name pairs a body measurement with something else "
                                 "(e.g. the weight of a sample), so it is not treated as a covariate"))
            continue
        series = metadata_df[col]
        missing = float(series.isna().mean())
        if missing > _COVARIATE_MAX_MISSING:
            skipped.append((col, f"{missing:.0%} missing values"))
            continue
        if series.nunique(dropna=True) <= 1:
            # nothing to adjust for, and the services refuse a constant covariate
            skipped.append((col, "constant in this session"))
            continue
        if not pd.api.types.is_numeric_dtype(series) and series.nunique() > max(10, 0.3 * n):
            skipped.append((col, "nearly one distinct value per sample (an ID, not a covariate)"))
            continue
        found.append(col)
    return found, skipped


class PlaybookError(ValueError):
    """Raised for malformed playbooks or unresolvable instantiation."""


_cache: Optional[Dict[str, Dict[str, Any]]] = None


def _load_all() -> Dict[str, Dict[str, Any]]:
    global _cache
    if _cache is None:
        pbs: Dict[str, Dict[str, Any]] = {}
        for path in sorted(PLAYBOOKS_DIR.glob("*.json")):
            pb = json.loads(path.read_text(encoding="utf-8"))
            validate_playbook(pb)
            pbs[pb["id"]] = pb
        _cache = pbs
    return _cache


def validate_playbook(pb: Dict[str, Any]) -> None:
    """Fail fast on malformed playbook files (also exercised by tests)."""
    from app.agent.module_registry import MODULE_REGISTRY

    for key in ("id", "title", "study_type", "required_data",
                "required_columns", "steps"):
        if key not in pb:
            raise PlaybookError(f"playbook missing required key: {key}")
    ids = [s["id"] for s in pb["steps"]]
    if len(ids) != len(set(ids)):
        raise PlaybookError(f"{pb['id']}: duplicate step ids")
    documented = set(pb.get("required_columns") or {}) | set(pb.get("optional_columns") or {})
    for step in pb["steps"]:
        module = step.get("module")
        if module not in MODULE_REGISTRY:
            raise PlaybookError(
                f"{pb['id']}: step {step['id']} uses unregistered module '{module}'")
        for dep in step.get("depends_on") or []:
            if dep not in ids:
                raise PlaybookError(
                    f"{pb['id']}: step {step['id']} depends on unknown step '{dep}'")
        if step["id"] in (step.get("depends_on") or []):
            raise PlaybookError(f"{pb['id']}: step {step['id']} depends on itself")
    for role in (pb.get("role_synonyms") or {}):
        if role not in documented or role in _LEVEL_ROLES or role in _LIST_ROLES:
            raise PlaybookError(
                f"{pb['id']}: role_synonyms names '{role}', which is not a documented column role")
    for step in pb["steps"]:
        for role in step.get("requires_roles") or []:
            if role in _LEVEL_ROLES or role in _LIST_ROLES:
                raise PlaybookError(
                    f"{pb['id']}: step {step['id']} conditions on role '{role}', which "
                    f"is not a plain column role")
            if role not in documented:
                raise PlaybookError(
                    f"{pb['id']}: step {step['id']} requires undocumented role '{role}'")


def list_playbooks() -> List[Dict[str, Any]]:
    """Card-level metadata for the picker UI (no step bodies)."""
    out = []
    for pb in _load_all().values():
        out.append({
            "id": pb["id"],
            "title": pb["title"],
            "title_en": pb.get("title_en", ""),
            "study_type": pb["study_type"],
            "article_archetype": pb.get("article_archetype", ""),
            "description": pb.get("description", ""),
            "protocol": pb.get("protocol", ""),
            "protocol_steps": pb.get("protocol_steps", []),
            "required_data": pb["required_data"],
            "required_columns": pb["required_columns"],
            "optional_columns": pb.get("optional_columns", {}),
            "expected_outputs": pb.get("expected_outputs", []),
            "n_steps": len(pb["steps"]),
        })
    return out


def get_playbook(playbook_id: str) -> Dict[str, Any]:
    try:
        return _load_all()[playbook_id]
    except KeyError:
        raise PlaybookError(
            f"Unknown playbook '{playbook_id}'. "
            f"Available: {sorted(_load_all())}")


def _placeholders(value: Any) -> List[str]:
    """Collect {role} placeholders from a param value (strings only)."""
    if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
        return [value[1:-1]]
    if isinstance(value, list):
        return [r for v in value for r in _placeholders(v)]
    if isinstance(value, dict):
        return [r for v in value.values() for r in _placeholders(v)]
    return []


def declared_roles(pb: Dict[str, Any]) -> List[str]:
    """Roles actually used by the steps (may be a subset of declared columns)."""
    roles = set()
    for step in pb["steps"]:
        for v in (step.get("params") or {}).values():
            roles.update(_placeholders(v))
    return sorted(roles)


def _split_list_mapping(value: Any) -> List[str]:
    """User mapping for a list role: a list, or a comma-separated string."""
    if isinstance(value, str):
        return [c.strip() for c in value.split(",") if c.strip()]
    if isinstance(value, (list, tuple)):
        return [str(c).strip() for c in value if str(c).strip()]
    raise PlaybookError(f"列表角色需要列名列表或以逗号分隔的字符串，收到: {value!r}")


def instantiate_playbook(
    playbook_id: str,
    metadata_df,
    column_mapping: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Resolve a playbook's placeholders against session metadata.

    Args:
        playbook_id: playbook to instantiate.
        metadata_df: session metadata (samples x variables); levels are read
            from the resolved group column for reference-level roles.
        column_mapping: optional user override, role -> column name (or
            level name for reference-level roles; a list / comma-separated
            string for list roles).

    Returns:
        {"plan": {...}, "resolved_roles": {...}, "corrections": [...],
         "skipped_steps": [...]}

    Raises:
        PlaybookError: a required role could not be resolved. The message
            names the missing role and lists the available columns.
    """
    pb = get_playbook(playbook_id)
    mapping = dict(column_mapping or {})
    columns = [str(c) for c in metadata_df.columns] if metadata_df is not None else []

    required = dict(pb.get("required_columns") or {})
    optional = dict(pb.get("optional_columns") or {})
    used = set(declared_roles(pb))
    conditioned = {r for step in pb["steps"] for r in (step.get("requires_roles") or [])}

    resolved: Dict[str, Any] = {}
    corrections: List[Dict[str, str]] = []
    missing: List[str] = []

    def _note(role: str, to: Any, kind: str) -> None:
        shown = ", ".join(to) if isinstance(to, list) else to
        corrections.append({"role": role, "to": shown, "kind": kind})

    # 1. Column-naming roles (required first, then optional; level roles are
    # resolved against group-column levels in stage 2, not against columns).
    level_roles = _LEVEL_ROLES | _LAST_LEVEL_ROLES
    for role in list(required) + [r for r in optional if r not in level_roles]:
        if role in _LIST_ROLES:
            continue
        # a component of the design key is wanted whenever link_by is used,
        # even if no step placeholders it directly
        builds_link = role in _LINK_KEY_ROLES and "link_by" in used
        if role not in used and role not in conditioned and role not in mapping and not builds_link:
            continue
        user_val = mapping.get(role)
        if user_val:
            if user_val in columns:
                resolved[role] = user_val
                _note(role, user_val, "user_mapping")
                continue
            raise PlaybookError(
                f"column_mapping['{role}'] = '{user_val}' 不在元数据列中。"
                f"可用列: {columns}")
        override = (pb.get("role_synonyms") or {}).get(role)
        snapped = _snap_column_name(role, columns,
                                    tuple(override) if override else _ROLE_SYNONYMS.get(role, ()))
        if snapped:
            resolved[role] = snapped
            _note(role, snapped, "column_snap")
        elif role in required:
            missing.append(role)

    if missing:
        raise PlaybookError(
            f"该剧本需要元数据列 {missing}（{'; '.join(required[r] for r in missing)}），"
            f"但当前会话的元数据列为: {columns}。"
            f"请补充元数据，或在列映射中手动指定。")

    # 1b. List roles.
    for role in _LIST_ROLES:
        if role not in used or role in resolved:
            continue
        user_val = mapping.get(role)
        if user_val:
            names = _split_list_mapping(user_val)
            bad = [c for c in names if c not in columns]
            if bad or not names:
                raise PlaybookError(
                    f"column_mapping['{role}'] = '{user_val}' 不在元数据列中。"
                    f"可用列: {columns}")
            resolved[role] = names
            _note(role, names, "user_mapping")
            continue
        if role == "covariate_columns":
            exclude = tuple(resolved.get(r) for r in
                            ("group_column", "subject_column", "time_column", "site_column")
                            if resolved.get(r))
            names, skipped = detect_covariates(metadata_df, exclude)
            if names:
                resolved[role] = names
                _note(role, names, "covariate_auto")
            for col, why in skipped:
                _note(role, col, f"covariate_skipped ({why})")
        elif role == "link_by":
            # a design key identifies a person's sample only with the subject
            # column; a timepoint or site alone would pair different people
            subject = resolved.get("subject_column")
            if subject:
                keys = [subject] + [resolved[r] for r in ("time_column", "site_column")
                                    if resolved.get(r)]
                resolved[role] = keys
                _note(role, keys, "design_key")
                # whether the key really tells the samples apart is checked
                # against the layer tables at run time (align_layers reports
                # ambiguous and unmatched keys); the metadata alone cannot
                # tell a repeated visit from the second layer's row

    # 2. Level roles: resolve against the levels of the group column.
    group_col = resolved.get("group_column") or resolved.get("time_column")
    for role in optional:
        if role not in _LEVEL_ROLES and role not in _LAST_LEVEL_ROLES:
            continue
        if role not in used and role not in mapping:
            continue
        user_val = mapping.get(role)
        levels: List[str] = []
        if group_col and metadata_df is not None and group_col in metadata_df.columns:
            levels = sorted(str(v) for v in metadata_df[group_col].dropna().unique())
        if user_val:
            if levels and user_val not in levels:
                raise PlaybookError(
                    f"column_mapping['{role}'] = '{user_val}' 不是 {group_col} 的水平。"
                    f"可用水平: {levels}")
            resolved[role] = user_val
            _note(role, user_val, "user_mapping")
        elif levels:
            # Reference roles take the first sorted level (baseline:
            # DAY0/T0/Control); comparison roles take the last (e.g. DAY28).
            default = levels[-1] if role in _LAST_LEVEL_ROLES else levels[0]
            resolved[role] = default
            _note(role, default, "level_default")

    # 3. Substitute placeholders in step params; drop unresolved optionals.
    def _sub(value: Any) -> Any:
        if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
            role = value[1:-1]
            return resolved.get(role, _DROP)
        if isinstance(value, list):
            # Drop unresolved optional roles inside lists so e.g.
            # ["{reference_group}", "{comparison_group}"] never leaks a
            # sentinel into a param.
            return [sv for sv in (_sub(v) for v in value) if sv is not _DROP]
        if isinstance(value, dict):
            # keep nested dicts (e.g. keepX/keepY per block) and drop keys
            # whose placeholder did not resolve
            return {k: sv for k, v in value.items()
                    if (sv := _sub(v)) is not _DROP}
        return value

    # 4. Conditional steps: leave out a step whose required role is unresolved
    #    (e.g. a group comparison in a session without a grouping), and take
    #    it out of the other steps' dependencies.
    skipped_steps: List[Dict[str, Any]] = []
    dropped_ids = set()
    for step in pb["steps"]:
        unmet = [r for r in (step.get("requires_roles") or []) if r not in resolved]
        if unmet:
            dropped_ids.add(step["id"])
            skipped_steps.append({"step": step["id"], "module": step["module"],
                                  "missing_roles": unmet,
                                  "description": step.get("description", "")})
            _note(unmet[0], step["id"], "step_skipped")

    steps = []
    for step in pb["steps"]:
        if step["id"] in dropped_ids:
            continue
        params = {}
        for k, v in (step.get("params") or {}).items():
            sv = _sub(v)
            if sv is not _DROP:
                params[k] = sv
        steps.append({
            "id": step["id"],
            "module": step["module"],
            "params": params,
            "depends_on": [d for d in (step.get("depends_on") or []) if d not in dropped_ids],
            "description": step.get("description", ""),
        })

    plan = {
        "query": f"playbook:{pb['id']}",
        "n_steps": len(steps),
        "steps": steps,
        "estimated_time": "",
        "notes": [f"playbook {pb['id']}: {c['role']} -> {c['to']} ({c['kind']})"
                  for c in corrections],
    }
    if skipped_steps:
        plan["notes"].append(
            f"playbook {pb['id']}: {len(skipped_steps)} step(s) left out because the "
            "session has no matching column: "
            + "; ".join(f"{s['step']} needs {', '.join(s['missing_roles'])}"
                        for s in skipped_steps))
    return {"plan": plan, "resolved_roles": resolved, "corrections": corrections,
            "skipped_steps": skipped_steps,
            "playbook": {k: pb.get(k) for k in
                         ("id", "title", "title_en", "study_type", "expected_outputs",
                          "protocol", "protocol_steps")}}


class _Drop:
    def __repr__(self):  # pragma: no cover - debugging aid
        return "<DROP>"


_DROP = _Drop()
