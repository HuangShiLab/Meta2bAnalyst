"""
Agent API Routes
================
Provides endpoints for the Agent orchestration layer:
- POST /agent/plan: Generate analysis plan from natural language
- POST /agent/execute: Execute plan with SSE streaming
- POST /agent/analyze: One-shot plan + execute
- GET  /agent/modules: List available analysis modules
- POST /agent/recommend: L3 method recommendation
- POST /agent/interpret: L4 result interpretation
- POST /agent/write-paper: L5 paper section generation
- POST /agent/write-paper/full: L5 full manuscript draft
- GET  /agent/playbooks: Study-type plan templates (+ instantiate)
- GET  /agent/protocols: Literature-grounded analysis orders (+ method selector)
"""
import json
import logging
from typing import Optional, Dict, Any, List

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File, Form
from sqlalchemy.orm import Session as DBSession
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app.agent import (
    get_planner,
    WorkflowExecutor,
    ResultIntegrator,
    get_module_spec,
    MODULE_REGISTRY,
)
from app.api.routes.analysis import (
    _jsonify,
    get_db,
    get_dataframe,
    get_dataframe_by_name,
    get_metabolome_df,
    get_metadata_df,
    get_microbiome_df,
)
from app.services.agent_engine import AgentEngine
from app.services.multiomics_common import sanitize_json
from app.services.auth import guard_session_access, require_admin
from app.models import Session as SessionModel


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent", tags=["agent"])


# ───────────────────────────────────────────────────────────────
# LLM usage attribution + admin billing view (round 12)
# ───────────────────────────────────────────────────────────────

async def llm_user_context(request: Request, db: DBSession = Depends(get_db)):
    """Best-effort username attribution around any handler that can trigger
    LLM calls. Not an auth gate (agent routes stay open to signed-in
    students via token when present); anonymous calls are logged without a
    user_id instead of being blocked.
    """
    from app.services.auth import _extract_token, verify_token
    from app.services.llm_client import set_llm_user, reset_llm_user

    username = None
    token = _extract_token(request)
    if token:
        payload = verify_token(token)
        if payload:
            from app.models import User
            user = db.query(User).filter(User.id == payload["sub"]).first()
            username = user.username if user else None
    ctx_token = set_llm_user(username)
    try:
        yield
    finally:
        reset_llm_user(ctx_token)


#: attached to every route that can trigger LLM calls, so usage records
#: carry the requesting username for per-user billing
depends_llm_user = [Depends(llm_user_context)]


@router.get("/llm-usage")
async def llm_usage(months: int = 3,
                    _admin=Depends(require_admin)):
    """Admin billing view: LLM calls aggregated by month x tag x user from
    the platform's own metering log (llm_usage.jsonl).
    """
    from app.services.llm_client import get_usage_records
    records = get_usage_records(months=max(1, min(months, 24)))

    months_out: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        month = str(rec.get("ts", ""))[:7] or "unknown"
        agg = months_out.setdefault(month, {
            "calls": 0, "total_tokens": 0, "prompt_tokens": 0,
            "completion_tokens": 0, "by_tag": {}, "by_user": {},
        })
        agg["calls"] += 1
        agg["total_tokens"] += rec.get("total_tokens") or 0
        agg["prompt_tokens"] += rec.get("prompt_tokens") or 0
        agg["completion_tokens"] += rec.get("completion_tokens") or 0
        for field, key in (("by_tag", rec.get("tag") or "(untagged)"),
                           ("by_user", rec.get("user_id") or "(anonymous)")):
            sub = agg[field].setdefault(key, {"calls": 0, "total_tokens": 0})
            sub["calls"] += 1
            sub["total_tokens"] += rec.get("total_tokens") or 0

    return {
        "months": {m: months_out[m] for m in sorted(months_out, reverse=True)},
        "n_records": len(records),
        "note": ("per-user attribution began 2026-12-03; earlier records "
                 "carry no user_id"),
    }


# ───────────────────────────────────────────────────────────────
# SCHEMAS
# ───────────────────────────────────────────────────────────────

class PlanRequest(BaseModel):
    """Request to generate an analysis plan."""
    query: str = Field(..., description="Natural language description of desired analysis")
    session_id: Optional[str] = Field(None, description="Session ID for data context")
    use_llm: bool = Field(True, description="Allow the LLM planner as fallback when the rule engine cannot map the query (requires API key; degrades gracefully to rule-only)")
    explain: bool = Field(False, description="Include a natural-language explanation of the planned workflow")
    context: Optional[Dict[str, Any]] = Field(None, description="Additional context")


class PlanResponse(BaseModel):
    """Response containing the execution plan."""
    query: str
    n_steps: int
    steps: list
    estimated_time: str
    notes: list
    clarification_needed: bool = False
    explanation: Optional[Dict[str, Any]] = None
    # Named methods the request mentioned but the agent cannot run (the plan
    # must never substitute one silently -- the UI shows this list).
    unavailable_methods: list = []
    # Clickable candidate intents when clarification_needed is set.
    suggestions: list = []


class ExecuteRequest(BaseModel):
    """Request to execute a plan."""
    session_id: str = Field(..., description="Session ID with uploaded data")
    plan: Optional[Dict[str, Any]] = Field(None, description="Pre-generated plan (if None, will be generated from query)")
    query: Optional[str] = Field(None, description="Query to generate plan (used if plan is None)")


class AnalyzeRequest(BaseModel):
    """One-shot analyze request (plan + execute, non-streaming)."""
    query: str = Field(..., description="Natural language analysis request")
    session_id: str = Field(..., description="Session ID with uploaded data")
    use_llm: bool = Field(True, description="Allow LLM planner fallback when the rule engine cannot map the query")
    generate_report: bool = Field(True, description="Generate integrated report")


class AnalyzeResponse(BaseModel):
    """Response from one-shot analysis."""
    query: str
    plan: Dict[str, Any]
    results: Dict[str, Any]
    report: Optional[Dict[str, Any]] = None
    execution_time: float
    data_warnings: List[str] = Field(
        default_factory=list,
        description="Uploaded tables that could not be aligned (e.g. sample IDs with no overlap); the corresponding analysis steps were skipped",
    )
    failed_steps: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Steps that did not complete, with the module and the error message",
    )


# ── L3 / L4 / L5 Schemas ───────────────────────────────────────

class RecommendRequest(BaseModel):
    """L3 – Request method recommendations.

    Every key of ``data_summary`` is optional as far as the recommender is
    concerned, and the server can read all of them off an uploaded session, so
    the caller may describe the study either way: pass ``session_id`` and let
    the summary be derived, pass ``data_summary`` explicitly, or pass both (in
    which case explicit keys win over the derived ones).
    """
    research_question: str = Field(..., description="Natural-language research goal")
    session_id: Optional[str] = Field(
        default=None,
        description="Session whose uploaded data describes the study; used to fill in data_summary",
    )
    data_summary: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Data characteristics: data_type, sample_size, has_metadata, study_design, n_groups, feature_count, sequencing_platform. Overrides anything derived from session_id.",
    )
    top_k: int = Field(default=5, ge=1, le=20, description="Maximum number of recommendations to return")

    @model_validator(mode="after")
    def _require_a_data_source(self):
        if not self.session_id and not self.data_summary:
            raise ValueError(
                "provide 'session_id' (to derive the data summary from uploaded data) "
                "or 'data_summary' (to describe the study explicitly)"
            )
        return self


class RecommendResponse(BaseModel):
    """L3 – Ranked method recommendations."""
    recommendations: List[Dict[str, Any]]
    query: str
    data_type: Optional[str]
    sample_size: Optional[int]
    study_design: Optional[str]


class InterpretRequest(BaseModel):
    """L4 – Request result interpretation."""
    analysis_type: str = Field(
        ...,
        description="Analysis type: alpha, beta, differential, pcoa, nmds, lefse, ancom, deseq2, aldex2, maaslin2, correlation, network, functional, metabolome_pca, metabolome_plsda",
    )
    statistics: Dict[str, Any] = Field(..., description="Analysis-specific summary statistics")
    plot_data: Optional[Dict[str, Any]] = Field(default=None, description="Optional visualisation metadata")


class InterpretResponse(BaseModel):
    """L4 – Natural-language interpretation."""
    analysis_type: str
    summary: str
    detailed: str
    clinical_relevance: Optional[str]
    caveats: List[str]
    follow_up_suggestions: List[str]


class WritePaperRequest(BaseModel):
    """L5 – Request manuscript section generation."""
    section_type: str = Field(
        ...,
        description="Section to generate: abstract, introduction, methods, results, discussion, conclusions, keywords",
    )
    results_summary: Dict[str, Any] = Field(..., description="Study descriptors and key findings")
    context: Optional[Dict[str, Any]] = Field(default=None, description="Additional narrative context")
    use_llm: bool = Field(default=False, description="Rewrite the rule-based draft into publication prose with the LLM (preserves all facts and [placeholders])")


class WritePaperResponse(BaseModel):
    """L5 – Generated manuscript section."""
    section_type: str
    title: str
    content: str
    word_count: int
    keywords: List[str]


class FullPaperRequest(BaseModel):
    """L5 – Request full manuscript draft."""
    results_summary: Dict[str, Any] = Field(..., description="Study metadata and findings")
    context: Optional[Dict[str, Any]] = Field(default=None, description="Additional context")
    use_llm: bool = Field(default=False, description="LLM-polish every section (slower; one call per section)")


class FullPaperResponse(BaseModel):
    """L5 – Complete manuscript with all sections."""
    title: str
    sections: Dict[str, Dict[str, Any]]


# ───────────────────────────────────────────────────────────────
# MODULE DISCOVERY
# ───────────────────────────────────────────────────────────────

@router.get("/modules", response_model=Dict[str, Any])
async def list_modules():
    """List all available analysis modules with their metadata."""
    modules = {}
    for name, spec in MODULE_REGISTRY.items():
        modules[name] = {
            "name": spec.name,
            "description": spec.description,
            "category": spec.category,
            "input_requirements": spec.input_requirements,
            "parameters": spec.parameters,
            "output_spec": spec.output_spec,
            "constraints": spec.constraints,
            "depends_on": spec.depends_on,
        }
    return {
        "modules": modules,
        "categories": list(set(spec.category for spec in MODULE_REGISTRY.values())),
        "total": len(modules),
    }


@router.get("/modules/{module_name}", response_model=Dict[str, Any])
async def get_module_detail(module_name: str):
    """Get detailed information about a specific module."""
    spec = get_module_spec(module_name)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Module '{module_name}' not found")
    return {
        "name": spec.name,
        "description": spec.description,
        "category": spec.category,
        "input_requirements": spec.input_requirements,
        "parameters": spec.parameters,
        "output_spec": spec.output_spec,
        "constraints": spec.constraints,
        "depends_on": spec.depends_on,
    }


@router.get("/knowledge/search", response_model=Dict[str, Any])
async def search_knowledge_base(q: str, limit: int = 20):
    """Keyword search across the taxon and disease knowledge bases.

    Matches against taxon names, known functions, products, health markers,
    notes, and disease names/descriptions. Returns up to ``limit`` taxa and
    ``limit`` diseases.
    """
    if not q or not q.strip():
        raise HTTPException(status_code=422, detail="Query parameter 'q' must be non-empty")
    limit = max(1, min(limit, 100))
    from app.knowledge.loader import search_knowledge
    results = search_knowledge(q.strip(), limit=limit)
    return {
        "query": q.strip(),
        "taxa": results["taxa"],
        "diseases": results["diseases"],
        "n_taxa": len(results["taxa"]),
        "n_diseases": len(results["diseases"]),
    }


@router.get("/knowledge/paper-cards", response_model=Dict[str, Any])
async def list_paper_cards_endpoint():
    """List paper knowledge cards (one per PMID cited in the KB), most
    associations first. Each card summarises what that paper contributes:
    diseases covered, enriched/depleted taxa, study types."""
    from app.services.paper_cards import list_paper_cards

    cards = list_paper_cards()
    return {"n_papers": len(cards), "papers": cards}


@router.get("/knowledge/paper-cards/{pmid}", response_model=Dict[str, Any])
async def get_paper_card_endpoint(pmid: str):
    """Get the full knowledge card for one PMID, including every
    taxon-disease association the KB drew from it."""
    from app.services.paper_cards import get_paper_card

    card = get_paper_card(pmid)
    if card is None:
        raise HTTPException(status_code=404, detail=f"No paper card for PMID {pmid}")
    return card


# ───────────────────────────────────────────────────────────────
# PLANNING
# ───────────────────────────────────────────────────────────────

@router.post("/plan", response_model=PlanResponse, dependencies=depends_llm_user)
async def create_plan(request: PlanRequest, http_request: Request, db: DBSession = Depends(get_db)):
    """
    Generate an execution plan from a natural language query.

    Example:
        {
            "query": "Find differential markers between Day 0 and Day 21",
            "session_id": "abc123",
            "use_llm": false
        }
    """
    guard_session_access(http_request, db, request.session_id)
    try:
        planner = get_planner(use_llm=request.use_llm)

        # Build context from session if available
        context = request.context or {}
        if request.session_id:
            context["session_id"] = request.session_id
            
            # Get session files for data-aware planning
            try:
                from app.models import DataFile
                files = (
                    db.query(DataFile)
                    .filter(DataFile.session_id == request.session_id)
                    .all()
                )
                if files:
                    context["session_files"] = [f.original_name or f.file_path for f in files]
                    context["file_types"] = [f.file_type for f in files if f.file_type]
                # Give the planner the actual metadata table: the
                # experimental-design adjustments and the ordination
                # size-column default (e.g. Bleeding) both key off it, and
                # without it they never fire for API-driven plans.
                from app.api.routes.analysis import get_metadata_df
                metadata_df = get_metadata_df(request.session_id, db)
                if metadata_df is not None:
                    context["metadata"] = metadata_df
            except Exception:
                pass

        plan = await planner.plan(request.query, context)

        explanation = None
        if request.explain:
            from app.services.workflow_explainer import explain_plan
            explanation = explain_plan(plan)

        return PlanResponse(
            query=plan.query,
            n_steps=len(plan.steps),
            unavailable_methods=plan.unavailable_methods,
            steps=[
                {
                    "id": s.id,
                    "module": s.module,
                    "params": s.params,
                    "depends_on": s.depends_on,
                    "description": s.description,
                }
                for s in plan.steps
            ],
            estimated_time=plan.estimated_time,
            notes=plan.notes,
            clarification_needed=plan.clarification_needed,
            explanation=explanation,
            suggestions=getattr(plan, "suggestions", []) or [],
        )

    except Exception as e:
        logger.error(f"Planning failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Planning failed: {str(e)}")


def _known_papers_hint() -> str:
    """Papers plan-from-paper can plan without the LLM (saved plans)."""
    from app.services.known_papers import list_known_papers

    papers = list_known_papers()
    if not papers:
        return ""
    names = "; ".join(f"{p.get('authors_short') or 'et al.'} {p.get('year')} ({p.get('journal')})"
                      for p in papers[:6])
    return (f" Papers with a saved plan are planned without the LLM: {names} "
            f"(upload the PDF, or paste text that starts with its title or DOI).")


def _refused_provider_detail(exc: Any) -> Any:
    """``HTTPException`` for a provider that refused every retry: 503 (the
    platform is up, the LLM behind it is not), ``Retry-After`` in seconds,
    and an explanation that names the provider's own error and what to do."""
    import math

    from app.services.llm_client import rate_limit_status

    retry_in = max(1.0, min(float(exc.retry_after or rate_limit_status().get("retry_in") or 60.0), 900.0))
    waited = (f" after {exc.attempts} backoff retries ({exc.waited:.0f} s of waiting)"
              if exc.attempts else "")
    what = ("rate-limited the request (HTTP 429)" if (exc.status or 429) == 429
            else f"kept failing (HTTP {exc.status})")
    detail = (
        f"The LLM provider {what}{waited}"
        + (f" -- provider said: {exc.detail}." if exc.detail else ".")
        + f" Options: (1) wait about {math.ceil(retry_in)} s and submit the paper again;"
        " (2) describe your goal in plain language instead - planning then falls back to the"
        " rule-based planner;"
        f" (3){_known_papers_hint()}"
        " (4) if this keeps happening, the LLM account's balance, quota or concurrency"
        " limit needs checking by whoever owns the API key."
    )
    return HTTPException(status_code=503, detail=detail,
                         headers={"Retry-After": str(int(math.ceil(retry_in)))})


@router.post("/plan-from-paper", response_model=Dict[str, Any], dependencies=depends_llm_user)
async def plan_from_paper(
    file: Optional[UploadFile] = File(None),
    paper_text: Optional[str] = Form(None),
):
    """Reproduce a paper's analysis workflow as a confirmed-before-execute plan.

    Accepts a PDF upload (methods text is extracted) or pasted text. Returns
    the proposed plan plus a natural-language explanation; the client must
    show it and only call /agent/execute after the user confirms.

    When the LLM is unavailable and the platform keeps a plan for the paper,
    that saved plan is returned (``plan_provenance="saved_plan"``, with its
    provenance) -- still a proposal the user confirms. Without a saved plan:
    503 + Retry-After while the provider refuses requests, 429 when the
    daily LLM quota is used up, 422 for input/deployment problems, 502
    otherwise.
    """
    from app.services.paper_to_plan import PaperPlanError, extract_pdf_text, plan_from_text
    from app.services.llm_client import LLMRateLimited
    from app.services.workflow_explainer import explain_plan

    source = None
    if file is not None:
        raw = await file.read()
        if not file.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Only PDF uploads are supported")
        if raw[:4] != b"%PDF":
            raise HTTPException(status_code=422,
                                detail="Uploaded file is not a valid PDF (HTML error page?)")
        try:
            text = extract_pdf_text(raw)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"Could not extract PDF text: {e}")
        source = {"type": "pdf", "filename": file.filename, "chars": len(text)}
    elif paper_text and paper_text.strip():
        text = paper_text.strip()
        source = {"type": "text", "chars": len(text)}
    else:
        raise HTTPException(status_code=422,
                            detail="Provide either a PDF file or paper_text")

    try:
        result = plan_from_text(text)
    except PaperPlanError as e:
        detail = str(e)
        if e.kind == "unconfigured":
            detail += "." + _known_papers_hint()
        raise HTTPException(status_code=429 if e.kind == "quota" else 422, detail=detail)
    except LLMRateLimited as e:
        logger.warning(f"plan-from-paper: provider refused ({e})")
        raise _refused_provider_detail(e)
    except Exception as e:
        logger.error(f"plan-from-paper failed: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"LLM analysis failed: {e}")

    plan = result["plan"]
    saved = result.get("saved_plan")
    if saved:
        logger.info("plan-from-paper served the saved plan for %s (matched by %s): %s",
                    saved.get("id"), saved.get("matched_by"), saved.get("reason"))
    return {
        "plan": {
            "query": plan.query,
            "n_steps": len(plan.steps),
            "steps": [
                {"id": s.id, "module": s.module, "params": s.params,
                 "depends_on": s.depends_on, "description": s.description}
                for s in plan.steps
            ],
            "estimated_time": plan.estimated_time,
            "notes": plan.notes,
        },
        "explanation": explain_plan(plan),
        "analyses_found": result["analyses_found"],
        "unmatched_analyses": result["unmatched_analyses"],
        "source": source,
        "plan_provenance": result.get("plan_provenance") or "llm",
        "saved_plan": saved,
        "built_with": result.get("built_with"),      # the model and the registry the plan was read with
        "confirmed": False,
        "llm_cost_estimate": _llm_cost_estimate(),
        "next_step": "Review the plan; POST /agent/execute with this plan to run it.",
    }


def _llm_cost_estimate() -> Dict[str, Any]:
    """Measured-average cost of the OPTIONAL LLM stages that may follow plan
    confirmation (round 11, MetaboT borrow #4). Execution itself is
    deterministic and costs zero LLM calls; the numbers come from the
    platform's own metering log so users decide with real data.
    """
    from app.services.llm_client import get_usage_summary
    usage = get_usage_summary()
    by_tag = usage.get("by_tag") or {}

    def _avg(tag: str) -> Optional[int]:
        agg = by_tag.get(tag)
        if not agg or not agg.get("calls"):
            return None
        return int(agg["avg_tokens"])

    estimate: Dict[str, Any] = {
        "execute": 0,
        "report_polish_per_call": _avg("write_paper_polish"),
        "interpretation_per_call": _avg("interpret_narrative"),
        "note": ("Plan execution itself uses zero LLM calls; report polishing "
                 "and narrative interpretation are optional stages priced "
                 "from measured averages in llm_usage.jsonl"),
        "measured_from_n_calls": usage.get("total_calls", 0),
    }
    return estimate


# ───────────────────────────────────────────────────────────────
# EXECUTION (SSE STREAMING)
# ───────────────────────────────────────────────────────────────

def _first_table(session_id: str, db: DBSession, loaders, exclude=None):
    """Return the first loader that yields a usable feature table.

    ``exclude`` is a frame already claimed by another omics layer; filename
    patterns overlap (``%mb%`` also matches ``Huang_mBio_metabolome.tsv``), so a
    candidate identical to it is skipped rather than handed to two layers.

    Note the explicit ``is None`` / ``.empty`` tests. These loaders return
    DataFrames, and chaining them with ``or`` is what produced
    "The truth value of a DataFrame is ambiguous" on every /agent/analyze call.
    """
    for describe, load in loaders:
        try:
            df = load()
        except HTTPException:
            continue  # 404 "no feature table" / 400 orientation failure
        except Exception as e:
            logger.warning("Session %s: loading %s failed: %s", session_id, describe, e)
            continue
        if df is None or df.empty:
            continue
        if exclude is not None and df.shape == exclude.shape and df.equals(exclude):
            continue
        return df
    return None


def _load_session_data(session_id: str, db: DBSession):
    """Load microbiome, metabolome, and metadata dataframes for a session.

    Feature tables come back in the project's canonical features x samples
    orientation: every loader used here routes through the orientation resolver
    in app/api/routes/analysis.py, so the agent modules must not re-guess.
    """
    from app.api.routes.analysis import get_dataframe_by_type

    # Metabolome first: its patterns are the more specific of the two.
    metabolome_df = _first_table(session_id, db, [
        ("file_type=metabolome", lambda: get_dataframe_by_type(session_id, db, "metabolome")),
        ("file_type=humann3", lambda: get_dataframe_by_type(session_id, db, "humann3")),
        ("name~metabolome", lambda: get_dataframe_by_name(session_id, db, "metabolome")),
        ("name~met", lambda: get_dataframe_by_name(session_id, db, "met")),
        # a functional table (KO gene families / pathway abundance) is the
        # upload page's "function" type; it is the session's second layer so
        # pathway_kegg (and the two-layer modules) can see it
        ("file_type=function", lambda: get_dataframe_by_type(session_id, db, "function")),
    ])

    microbiome_df = _first_table(session_id, db, [
        ("file_type=microbiome", lambda: get_dataframe_by_type(session_id, db, "microbiome")),
        ("file_type=metaphlan", lambda: get_dataframe_by_type(session_id, db, "metaphlan")),
        ("name~microbiome", lambda: get_dataframe_by_name(session_id, db, "microbiome")),
        ("file_type=feature_table", lambda: get_dataframe_by_type(session_id, db, "feature_table")),
        ("name~mb", lambda: get_dataframe_by_name(session_id, db, "mb")),
    ], exclude=metabolome_df)

    metadata_df = get_metadata_df(session_id, db)

    # Final fallback: if only one feature table exists, use it as microbiome
    if microbiome_df is None and metabolome_df is None:
        microbiome_df = _first_table(session_id, db, [
            ("session feature table", lambda: get_dataframe(session_id, db)),
        ])

    return microbiome_df, metabolome_df, metadata_df


async def _execute_workflow_stream(
    session_id: str,
    plan_dict: Optional[Dict[str, Any]],
    query: Optional[str],
    db: DBSession,
):
    """
    Internal generator for workflow execution with SSE.
    Yields SSE-formatted strings.
    """
    from app.agent.planner import ExecutionPlan, PlanStep

    # Get plan
    if plan_dict:
        steps = [PlanStep(**s) for s in plan_dict.get("steps", [])]
        plan = ExecutionPlan(
            query=plan_dict.get("query", "custom plan"),
            steps=steps,
            estimated_time=plan_dict.get("estimated_time", ""),
        )
    elif query:
        planner = get_planner()
        # Build session context so the planner can drop steps whose data the
        # session does not hold (mirrors the /plan endpoint).
        context: Dict[str, Any] = {"session_id": session_id}
        try:
            from app.models import DataFile
            files = (
                db.query(DataFile)
                .filter(DataFile.session_id == session_id)
                .all()
            )
            if files:
                context["session_files"] = [f.original_name or f.file_path for f in files]
                context["file_types"] = [f.file_type for f in files if f.file_type]
        except Exception:
            pass
        plan = await planner.plan(query, context)
    else:
        yield _sse_line({"event_type": "error", "payload": {"error": "No plan or query provided"}})
        return

    # Load data
    microbiome_df, metabolome_df, metadata_df = _load_session_data(session_id, db)

    # Execute
    executor = WorkflowExecutor(session_id=session_id)
    executor.set_session_data(microbiome_df, metabolome_df, metadata_df)

    async for event in executor.execute(plan):
        yield _sse_line({
            "event_type": event.event_type,
            "step_id": event.step_id,
            "timestamp": event.timestamp,
            "payload": event.payload,
        })


class FeatureRequestBody(BaseModel):
    """User-submitted feature request for unsupported analyses."""
    analyses: List[Dict[str, Any]] = Field(
        ..., description='[{"name": str, "omics_type": str?}, ...]'
    )
    source: str = Field("paper2agent", description="UI surface that collected the request")
    session_id: Optional[str] = None
    context: Optional[str] = Field(None, description="Free-text context, e.g. the paper title")


@router.post("/feature-requests", response_model=Dict[str, Any])
async def submit_feature_request(
    body: FeatureRequestBody,
    request: Request,
    db: DBSession = Depends(get_db),
):
    """Record analyses a user wants but the platform does not support.

    paper2agent lists `unmatched_analyses` (found in the paper, no registered
    module); the confirm UI offers to file them here. Entries go to a JSONL
    log aggregated into docs/requirement_pool.md ranked by frequency, so the
    module roadmap follows real user demand.
    """
    from app.models import User
    from app.services.auth import verify_token
    from app.services.feature_requests import record_feature_request

    user_id, username = None, None
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else request.cookies.get("m2b_token")
    payload = verify_token(token) if token else None
    if payload:
        user = db.query(User).filter(User.id == payload["sub"]).first()
        if user and user.is_active:
            user_id, username = user.id, user.username

    try:
        entry = record_feature_request(
            analyses=body.analyses,
            user_id=user_id,
            username=username,
            source=body.source,
            session_id=body.session_id,
            context=body.context,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"recorded": len(entry["analyses"]), "ts": entry["ts"]}


def _sse_line(data: Dict[str, Any]) -> str:
    """One SSE frame carrying strict JSON.

    A step's statistics can hold NaN (an ANOVA table leaves F and p empty on
    its residual rows). ``json.dumps`` would write ``NaN``, which the browser's
    JSON.parse rejects, and the page drops that event silently: the step never
    completes on screen. Non-finite numbers go out as null.
    """
    return "data: " + json.dumps(sanitize_json(data), default=str) + "\n\n"


@router.post("/execute", dependencies=depends_llm_user)
async def execute_plan_stream(
    request: ExecuteRequest, http_request: Request, db: DBSession = Depends(get_db)
):
    """
    Execute an analysis plan with Server-Sent Events (SSE) streaming.

    Returns a stream of events:
    - plan_accepted: Plan received and validated
    - step_start: A step begins execution
    - step_complete: A step finishes successfully
    - step_error: A step failed
    - review_request: Human review needed (e.g., borderline p-value)
    - complete: All steps finished

    Example request:
        {
            "session_id": "abc123",
            "query": "Run full multi-omics pipeline"
        }
    """
    guard_session_access(http_request, db, request.session_id)
    return StreamingResponse(
        _execute_workflow_stream(
            request.session_id,
            request.plan,
            request.query,
            db,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class PreviewRequest(BaseModel):
    """Request to see what the executor will change in a plan before anything runs."""
    session_id: str = Field(..., description="Session ID with uploaded data")
    plan: Dict[str, Any] = Field(..., description="The proposed plan, as the plan endpoints return it")


@router.post("/preview", response_model=Dict[str, Any])
async def preview_plan(request: PreviewRequest, http_request: Request, db: DBSession = Depends(get_db)):
    """What the executor will do to a plan before any module runs.

    Every step goes through the data wiring and the parameter normalisation of
    /agent/execute and no further: no module runs and nothing is written. Per
    step the response holds the corrections the executor will make (parameter,
    from, to, kind) and, where the step cannot run as written on this session,
    the refusal it will raise: a table the session lacks, or a metadata column
    that names no column of the session after normalisation. The repair of a
    step that fails inside its module cannot be foreseen; it is recorded in the
    run's events when it happens. The interface shows this beside the plan
    before the user confirms it.
    """
    guard_session_access(http_request, db, request.session_id)
    from app.agent.planner import ExecutionPlan, PlanStep

    steps = [PlanStep(**s) for s in (request.plan or {}).get("steps", [])]
    plan = ExecutionPlan(query=request.plan.get("query", "proposed plan"), steps=steps,
                         estimated_time=request.plan.get("estimated_time", ""))
    microbiome_df, metabolome_df, metadata_df = _load_session_data(request.session_id, db)
    executor = WorkflowExecutor(session_id=request.session_id)
    executor.set_session_data(microbiome_df, metabolome_df, metadata_df)
    return _jsonify(await executor.preview_corrections(plan))


# ───────────────────────────────────────────────────────────────
# ONE-SHOT ANALYZE
# ───────────────────────────────────────────────────────────────

@router.post("/analyze", response_model=AnalyzeResponse, dependencies=depends_llm_user)
async def analyze_one_shot(
    request: AnalyzeRequest, http_request: Request, db: DBSession = Depends(get_db)
):
    """
    One-shot analysis: plan + execute + integrate (non-streaming).

    Best for simple requests that complete quickly.
    For long workflows, use /execute with SSE streaming.
    """
    import time
    start_time = time.time()

    guard_session_access(http_request, db, request.session_id)
    try:
        # Plan
        planner = get_planner(use_llm=request.use_llm)
        plan_context: Dict[str, Any] = {"session_id": request.session_id}
        try:
            from app.models import DataFile
            files = (
                db.query(DataFile)
                .filter(DataFile.session_id == request.session_id)
                .all()
            )
            if files:
                plan_context["session_files"] = [f.original_name or f.file_path for f in files]
                plan_context["file_types"] = [f.file_type for f in files if f.file_type]
                # The planner needs the session's metadata table, as on the plan endpoint: without it the
                # design-aware adjustments never fire and the grouping default is the demo dataset's
                # ('Visit'), which the executor then refuses on a session that holds no such column.
                from app.api.routes.analysis import get_metadata_df
                metadata_for_planning = get_metadata_df(request.session_id, db)
                if metadata_for_planning is not None:
                    plan_context["metadata"] = metadata_for_planning
        except Exception:
            pass
        plan = await planner.plan(request.query, plan_context)

        # Load data
        microbiome_df, metabolome_df, metadata_df = _load_session_data(request.session_id, db)

        # Honesty layer: a table that was uploaded but could not be aligned
        # (sample IDs with no overlap vs the metadata) otherwise vanishes
        # silently and cross-omics steps fail with a misleading "needs a
        # metabolome table".
        data_warnings = []
        for ftype, loaded in (("metabolome", metabolome_df), ("microbiome", microbiome_df)):
            uploaded = (
                db.query(DataFile)
                .filter(DataFile.session_id == request.session_id)
                .filter(DataFile.file_type == ftype)
                .count()
            )
            if uploaded and (loaded is None or loaded.empty):
                data_warnings.append(
                    f"A {ftype} table was uploaded but could not be loaded -- "
                    "most likely its sample IDs do not overlap with the "
                    "metadata; analyses needing this layer were skipped."
                )

        # Prune steps whose layer could not be loaded (misaligned uploaded
        # table): run the usable part instead of failing mid-plan.
        if data_warnings:
            from app.agent.planner import _prune_dangling_dependencies

            def _needs_unloaded_layer(step) -> bool:
                from app.agent.module_registry import get_module_spec
                spec = get_module_spec(step.module)
                reqs = spec.input_requirements if spec else {}
                if metabolome_df is None and (
                        reqs.get("metabolome") == "required"
                        or step.params.get("data_type") == "metabolome"):
                    return True
                if microbiome_df is None and reqs.get("microbiome") == "required":
                    return True
                return False

            before = len(plan.steps)
            plan.steps = [st for st in plan.steps if not _needs_unloaded_layer(st)]
            _prune_dangling_dependencies(plan.steps)
            if len(plan.steps) < before:
                data_warnings.append(
                    f"{before - len(plan.steps)} step(s) needing the unloaded "
                    "layer were removed from the plan."
                )
            if not [st for st in plan.steps if st.module != "data_validator"]:
                return AnalyzeResponse(
                    query=request.query,
                    plan={"n_steps": 0, "steps": []},
                    data_warnings=data_warnings,
                    results={},
                    execution_time=time.time() - start_time,
                )

        # Execute (collect all events)
        executor = WorkflowExecutor(session_id=request.session_id)
        executor.set_session_data(microbiome_df, metabolome_df, metadata_df)

        events = []
        async for event in executor.execute(plan):
            events.append(event)
            if event.event_type == "complete":
                break

        # Build results. Analysis modules hand back numpy arrays and numpy
        # scalars (ordination coordinates, eigenvalues, CCA loadings); pydantic
        # refuses to serialise those, so the whole response 500s unless they are
        # converted first.
        all_results = _jsonify(executor.get_all_results())

        # Generate report
        report = None
        if request.generate_report:
            integrator = ResultIntegrator()
            report = _jsonify(integrator.integrate(all_results, plan))

        elapsed = time.time() - start_time

        # Surface step failures instead of silently returning a short results
        # dict -- a rejected data_validator aborts the rest of the plan.
        failed_steps = [
            {
                "step_id": e.step_id,
                "module": e.payload.get("module") or executor.step_modules.get(e.step_id),
                "error": e.payload.get("error"),
            }
            for e in events
            if e.event_type == "step_error"
        ]

        return AnalyzeResponse(
            query=request.query,
            plan={
                "n_steps": len(plan.steps),
                "steps": [{"id": s.id, "module": s.module} for s in plan.steps],
                "notes": list(getattr(plan, "notes", [])),
                "clarification_needed": bool(getattr(plan, "clarification_needed", False)),
            },
            data_warnings=data_warnings,
            results=all_results,
            report=report,
            execution_time=elapsed,
            failed_steps=failed_steps,
        )

    except HTTPException:
        # Already carries a meaningful status/detail (e.g. 404 no data,
        # 400 unresolvable orientation); do not relabel it as a 500.
        raise
    except Exception as e:
        logger.error(f"Analysis failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")


# ───────────────────────────────────────────────────────────────
# TEMPLATES
# ───────────────────────────────────────────────────────────────

@router.get("/templates", response_model=Dict[str, Any])
async def list_templates():
    """List available analysis templates."""
    from app.agent.planner import ANALYSIS_TEMPLATES

    templates = {}
    for t in ANALYSIS_TEMPLATES:
        templates[t["name"]] = {
            "name": t["name"],
            "description": t["description"],
            "n_steps": len(t["steps"]),
            "modules": [s["module"] for s in t["steps"]],
        }

    return {
        "templates": templates,
        "total": len(templates),
    }


# ───────────────────────────────────────────────────────────────
# PLAYBOOKS (study-type-keyed plan templates)
# ───────────────────────────────────────────────────────────────


class PlaybookInstantiateRequest(BaseModel):
    session_id: str
    column_mapping: Optional[Dict[str, str]] = None


@router.get("/playbooks", response_model=Dict[str, Any])
async def list_playbooks_endpoint():
    """List analysis playbooks (article-archetype plan templates).

    A playbook is the class-level counterpart of plan-from-paper: it encodes
    the common analysis practice for a *type* of study, so the user picks a
    card instead of writing a prompt.
    """
    from app.agent.playbooks import list_playbooks

    playbooks = list_playbooks()
    return {"playbooks": playbooks, "total": len(playbooks)}


@router.get("/playbooks/{playbook_id}", response_model=Dict[str, Any])
async def get_playbook_endpoint(playbook_id: str):
    """Full playbook detail, including the step DAG with {role} placeholders."""
    from app.agent.playbooks import PlaybookError, get_playbook

    try:
        return get_playbook(playbook_id)
    except PlaybookError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/playbooks/{playbook_id}/instantiate", response_model=Dict[str, Any])
async def instantiate_playbook_endpoint(
    playbook_id: str,
    request: PlaybookInstantiateRequest,
    http_request: Request,
    db: DBSession = Depends(get_db),
):
    """Resolve a playbook against a session's metadata into an executable plan.

    Column placeholders snap to the session's actual metadata columns (user
    ``column_mapping`` wins; otherwise synonym-based snapping), reference
    levels default to the first sorted level of the resolved group column,
    and every resolution is disclosed in ``corrections``. A required column
    that cannot be resolved is a 422 naming the missing role — never a
    silently wrong analysis.

    Protocol playbooks add two conveniences, both disclosed: ``link_by`` (the
    subject [+ timepoint] [+ site] design key used to pair two omics layers
    whose sample IDs differ) and ``covariate_columns`` (metadata columns that
    look like covariates - age, sex, BMI, batch, drugs, diet ... - passed to
    the association modules; override with a comma-separated
    ``column_mapping['covariate_columns']``). Steps whose ``requires_roles``
    is unmet (e.g. a group comparison in a session without a grouping) are
    left out and listed in ``skipped_steps``.

    Like plan-from-paper, the returned plan is NOT executed; the client must
    show it and only call /agent/execute after user confirmation.
    """
    from app.agent.playbooks import PlaybookError, instantiate_playbook
    from app.services.workflow_explainer import explain_plan
    from app.agent.planner import ExecutionPlan, PlanStep

    guard_session_access(http_request, db, request.session_id)
    session = db.query(SessionModel).filter(SessionModel.id == request.session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {request.session_id} not found")

    metadata_df = get_metadata_df(request.session_id, db)
    if metadata_df is None or metadata_df.empty:
        raise HTTPException(
            status_code=422,
            detail="该会话还没有元数据。请先上传 metadata，再实例化分析剧本。")

    try:
        result = instantiate_playbook(playbook_id, metadata_df, request.column_mapping)
    except PlaybookError as e:
        raise HTTPException(status_code=422, detail=str(e))

    plan_dict = result["plan"]
    explanation = explain_plan(ExecutionPlan(
        query=plan_dict["query"],
        steps=[PlanStep(id=s["id"], module=s["module"], params=s["params"],
                        depends_on=s["depends_on"], description=s["description"])
               for s in plan_dict["steps"]],
        estimated_time="",
    ))
    return {
        "plan": plan_dict,
        "resolved_roles": result["resolved_roles"],
        "corrections": result["corrections"],
        "skipped_steps": result.get("skipped_steps", []),
        "playbook": result["playbook"],
        "explanation": explanation,
        "confirmed": False,
        "next_step": "Review the plan; POST /agent/execute with this plan to run it.",
    }


# ───────────────────────────────────────────────────────────────
# PROTOCOLS (literature-grounded analysis orders + method selector)
# ───────────────────────────────────────────────────────────────


@router.get("/protocols", response_model=Dict[str, Any])
async def list_protocols_endpoint():
    """List analysis protocols: literature-grounded analysis orders.

    A protocol records an analysis order proposed in the literature (steps,
    goals, decision points, pitfalls), the methods the source names, and -
    joined from the module registry - which registered module answers each
    method here, at what fidelity, and what is not provided.
    """
    from app.agent.protocols import list_protocols

    protocols = list_protocols()
    return {"protocols": protocols, "total": len(protocols)}


@router.get("/protocols/{protocol_id}", response_model=Dict[str, Any])
async def get_protocol_endpoint(protocol_id: str, runtime: bool = False):
    """Full protocol: eight steps, five pitfalls, the quick-reference table
    with platform modules + fidelity, the not-provided list and playbooks.

    ``runtime=true`` additionally reports which optional engines this
    deployment can reach (R, mixOmics, WGCNA, mofapy2); it is opt-in because
    the first probe starts R.
    """
    from app.agent.protocols import ProtocolError, get_protocol

    try:
        return get_protocol(protocol_id, runtime=runtime)
    except ProtocolError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/method-selector", response_model=Dict[str, Any])
async def method_selector_endpoint(q: str = Query("", max_length=1000)):
    """Method selector: match a free-text question to the protocol's
    quick-reference table and return the rows with their platform mapping.

    This is a recommendation, never a plan. Each row lists the registered
    modules that answer it here (with fidelity and resources) and the
    methods from the source that are not provided. An empty ``q`` returns
    the whole table.
    """
    from app.agent.protocols import DEFAULT_PROTOCOL, ProtocolError, select_methods

    try:
        return select_methods(q, DEFAULT_PROTOCOL)
    except ProtocolError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ════════════════════════════════════════════════════════════════
# L3 / L4 / L5 – Intelligent Analysis Engine Routes
# ════════════════════════════════════════════════════════════════

# Lazy singleton for the rule-based engine
_agent_engine: Optional[AgentEngine] = None


def _get_agent_engine() -> AgentEngine:
    global _agent_engine
    if _agent_engine is None:
        _agent_engine = AgentEngine()
    return _agent_engine


# ── L3: Method Recommendation ────────────────────────────────────

# File types that identify each omics layer of a session.
_MICROBIOME_FILE_TYPES = {
    "feature_table", "biom", "shared", "filtered_feature_table",
    "normalized_relative", "normalized_tss", "normalized_rarefaction",
    "normalized_clr", "normalized_css", "microbiome", "metaphlan",
}
_METABOLOME_FILE_TYPES = {"metabolome", "humann3", "function"}


def _derive_data_summary(session_id: str, db: DBSession) -> Dict[str, Any]:
    """Describe a session's uploaded data the way MethodRecommender expects.

    Only facts that can actually be read off the session are filled in; keys
    the server cannot observe (study_design, n_groups, sequencing_platform)
    are left out so the recommender applies its own defaults, and the caller
    can still supply them through ``data_summary``.
    """
    from app.models import DataFile

    file_types = {
        ft for (ft,) in db.query(DataFile.file_type)
        .filter(DataFile.session_id == session_id)
        .all()
        if ft
    }
    has_microbiome = bool(file_types & _MICROBIOME_FILE_TYPES)
    has_metabolome = bool(file_types & _METABOLOME_FILE_TYPES)

    summary: Dict[str, Any] = {}
    if has_microbiome and has_metabolome:
        summary["data_type"] = "multi-omics"
    elif has_metabolome:
        summary["data_type"] = "metabolome"
    elif has_microbiome:
        # A bare feature table does not say amplicon vs shotgun; "amplicon"
        # is what the recommender assumes by default anyway.
        summary["data_type"] = "amplicon"

    table = None
    if has_microbiome:
        try:
            table = get_microbiome_df(session_id, db)
        except Exception:
            table = None
    if table is None and has_metabolome:
        try:
            table = get_metabolome_df(session_id, db)
        except Exception:
            table = None
    if table is not None and getattr(table, "ndim", 0) == 2:
        # Feature tables are canonically features x samples (see orientation.py).
        summary["feature_count"] = int(table.shape[0])
        summary["sample_size"] = int(table.shape[1])

    try:
        metadata_df = get_metadata_df(session_id, db)
    except Exception:
        metadata_df = None
    summary["has_metadata"] = metadata_df is not None and not metadata_df.empty

    return summary


@router.post("/recommend", response_model=RecommendResponse)
async def recommend_methods(
    request: RecommendRequest, http_request: Request, db: DBSession = Depends(get_db)
):
    """
    L3 – Recommend optimal analysis methods given data characteristics
    and a research question.

    Describe the data either by pointing at a session (the server reads
    data_type / sample_size / feature_count / has_metadata off the uploads)
    or by spelling out ``data_summary`` — or both, in which case explicit
    ``data_summary`` keys override the derived ones.

    Example (session-backed):
        {
            "session_id": "abc123",
            "research_question": "Which taxa differ by visit?"
        }

    Example (explicit):
        {
            "data_summary": {
                "data_type": "amplicon",
                "sample_size": 48,
                "has_metadata": true,
                "study_design": "cross-sectional",
                "n_groups": 2
            },
            "research_question": "Find differential markers between treatment and control",
            "top_k": 5
        }
    """
    guard_session_access(http_request, db, request.session_id)
    data_summary: Dict[str, Any] = {}
    if request.session_id:
        derived = _derive_data_summary(request.session_id, db)
        if "sample_size" not in derived and not request.data_summary:
            raise HTTPException(
                status_code=404,
                detail=(
                    f"No uploaded data found for session {request.session_id}; "
                    "upload a feature table or pass 'data_summary' explicitly"
                ),
            )
        data_summary.update(derived)
    data_summary.update(request.data_summary or {})

    try:
        engine = _get_agent_engine()
        result = engine.recommend_methods(
            data_summary=data_summary,
            research_question=request.research_question,
            top_k=request.top_k,
        )
        return RecommendResponse(**result)
    except Exception as e:
        logger.error(f"Method recommendation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Recommendation failed: {str(e)}")


# ── L4: Result Interpretation ────────────────────────────────────

@router.post("/interpret", response_model=InterpretResponse, dependencies=depends_llm_user)
async def interpret_results(request: InterpretRequest):
    """
    L4 – Generate natural-language interpretation of analysis results.

    Example:
        {
            "analysis_type": "alpha",
            "statistics": {
                "metric": "Shannon",
                "pvalue": 0.003,
                "direction": "lower",
                "group_name": "treatment",
                "reference_group": "control",
                "cohen_d": -0.85,
                "sample_size": 24
            }
        }
    """
    try:
        engine = _get_agent_engine()
        result = engine.interpret_results(
            analysis_type=request.analysis_type,
            statistics=request.statistics,
            plot_data=request.plot_data,
        )
        return InterpretResponse(**result)
    except Exception as e:
        logger.error(f"Result interpretation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Interpretation failed: {str(e)}")


# ── L5: Paper Writing ────────────────────────────────────────────

@router.post("/write-paper", response_model=WritePaperResponse, dependencies=depends_llm_user)
async def write_paper_section(request: WritePaperRequest):
    """
    L5 – Generate a publication-ready manuscript section.

    Example:
        {
            "section_type": "results",
            "results_summary": {
                "title": "Gut microbiome shifts in antibiotic-treated mice",
                "n_samples": 48,
                "data_type": "16S rRNA amplicon",
                "key_findings": [
                    "Alpha diversity (Shannon) was significantly reduced in the treatment group (p = 0.003).",
                    "Beta-diversity analysis showed clear separation between groups (PERMANOVA, p = 0.001, R² = 0.12)."
                ],
                "alpha_result": {"pvalue": 0.003, "metric": "Shannon", "direction": "lower", "group_name": "treatment"},
                "beta_result": {"pvalue": 0.001, "r2": 0.12, "distance_metric": "Bray-Curtis"}
            },
            "context": {"study_name": "Abx-Gut-2024", "journal_target": "Microbiome"}
        }
    """
    try:
        engine = _get_agent_engine()
        result = engine.write_paper_section(
            section_type=request.section_type,
            results_summary=request.results_summary,
            context=request.context,
            use_llm=request.use_llm,
        )
        return WritePaperResponse(**result)
    except Exception as e:
        logger.error(f"Paper writing failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Paper writing failed: {str(e)}")


@router.post("/write-paper/full", response_model=FullPaperResponse)
async def write_full_paper(request: FullPaperRequest):
    """
    L5 – Generate a complete manuscript draft with all standard sections.

    Example:
        {
            "results_summary": {
                "title": "Gut microbiome shifts in antibiotic-treated mice",
                "n_samples": 48,
                "data_type": "16S rRNA amplicon",
                "study_design": "cross-sectional",
                "key_findings": [
                    "Shannon diversity was significantly reduced in the treatment group.",
                    "PERMANOVA revealed significant beta-diversity separation."
                ],
                "alpha_result": {"pvalue": 0.003, "metric": "Shannon", "direction": "lower", "group_name": "treatment"},
                "beta_result": {"pvalue": 0.001, "r2": 0.12, "distance_metric": "Bray-Curtis"},
                "differential_result": {"n_significant": 15, "top_feature": "Lactobacillus", "top_log2fc": -2.3, "top_adj_p": 0.001}
            },
            "context": {"study_name": "Abx-Gut-2024"}
        }
    """
    try:
        engine = _get_agent_engine()
        result = engine.write_full_paper(
            results_summary=request.results_summary,
            context=request.context,
            use_llm=request.use_llm,
        )
        return FullPaperResponse(**result)
    except Exception as e:
        logger.error(f"Full paper generation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Full paper generation failed: {str(e)}")



# ── L4+ : Integrated Cross-Analysis Interpretation ─────────────────

class InterpretFullRequest(BaseModel):
    """L4+ – Request integrated interpretation across all analyses."""
    results: Dict[str, Any] = Field(..., description="Dictionary of all analysis results keyed by analysis name")
    metadata_summary: Optional[Dict[str, Any]] = Field(default=None, description="Optional session metadata (n_samples, groups, etc.)")
    question: Optional[str] = Field(default=None, description="User specific question for targeted interpretation")
    use_llm: bool = Field(default=True, description="Allow the LLM narrative rewrite when an API key is configured; false returns the deterministic KB-only interpretation")


class InterpretFullResponse(BaseModel):
    """L4+ – Integrated interpretation with knowledge base annotations."""
    integrated_narrative: str
    biological_context: List[str]
    caveats: List[str]
    follow_up_suggestions: List[str]
    contradictions: List[str]
    disease_relevance: List[Dict[str, Any]]
    llm_enhanced: bool = False
    llm_model: Optional[str] = None


@router.post("/interpret-full", response_model=InterpretFullResponse,
             dependencies=depends_llm_user)
async def interpret_full(request: InterpretFullRequest):
    """
    L4+ – Generate a cross-analysis integrated interpretation.

    Unlike /interpret which handles one analysis at a time, this endpoint
    consumes ALL analysis results and produces a coherent narrative that:
    - Detects contradictions across analyses
    - Annotates significant taxa with biological context
    - Maps findings to known disease signatures
    - Suggests concrete follow-up analyses

    Example:
        {
            "results": {
                "alpha-diversity": {"result_data": {"group_statistics": {...}}},
                "permanova": {"result_data": {"pvalue": 0.02, "significant": true}},
                "lefse": {"result_data": {"n_significant": 12, "top_taxa": [...]}}
            },
            "metadata_summary": {"n_samples": 48, "n_groups": 2}
        }
    """
    try:
        engine = _get_agent_engine()
        result = engine.interpret_full_results(
            all_results=request.results,
            metadata_summary=request.metadata_summary,
            question=request.question,
            use_llm=request.use_llm,
        )
        return InterpretFullResponse(**result)
    except Exception as e:
        logger.error(f"Integrated interpretation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Integrated interpretation failed: {str(e)}")
