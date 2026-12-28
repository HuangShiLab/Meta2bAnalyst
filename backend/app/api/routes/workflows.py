"""
Workflow Template Routes
========================
Named workflow persistence for the Workflow Builder: save the current DAG
under a name, list saved templates, load one back onto the canvas, delete
obsolete ones.

Templates are validated against MODULE_REGISTRY on save — a workflow that
references modules the platform cannot execute is rejected rather than
silently stored (the same honesty contract the planner enforces).

Each template belongs to the account that saved it: an account sees its own
templates plus the shared ones (saved before templates had owners), and only
their owner or an admin may change or delete one. A name is unique per owner.
"""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DBSession

from app.agent.module_registry import MODULE_REGISTRY
from app.database import get_db
from app.models import User, WorkflowTemplate
from app.services.auth import user_can_access_workflow

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workflows", tags=["workflows"])


def get_request_user(request: Request) -> Optional[User]:
    """The account behind the request, as the auth gate identified it: None for
    guests and when authentication is off."""
    return getattr(request.state, "user", None)


class WorkflowSaveRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    plan: Dict[str, Any]
    layout: Optional[List[Dict[str, Any]]] = None


class WorkflowSummary(BaseModel):
    id: str
    name: str
    description: Optional[str]
    n_steps: int
    shared: bool = False
    updated_at: Optional[str]


class WorkflowDetail(WorkflowSummary):
    plan: Dict[str, Any]
    layout: Optional[List[Dict[str, Any]]] = None


def _validate_plan(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the plan's steps, or raise 422 if the shape is unusable.

    A template that cannot be planned-and-executed later must not be saved:
    unknown module names, missing ids, or dangling dependencies are all
    rejected here.
    """
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        raise HTTPException(status_code=422, detail="plan.steps must be a non-empty list")

    ids = set()
    unknown = []
    for s in steps:
        if not isinstance(s, dict) or not s.get("id") or not s.get("module"):
            raise HTTPException(status_code=422, detail="each step needs 'id' and 'module'")
        ids.add(s["id"])
        if s["module"] not in MODULE_REGISTRY:
            unknown.append(s["module"])
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown modules not in registry: {sorted(set(unknown))}",
        )

    dangling = [
        (s["id"], dep)
        for s in steps
        for dep in (s.get("depends_on") or [])
        if dep not in ids
    ]
    if dangling:
        raise HTTPException(
            status_code=422,
            detail=f"dangling depends_on references: {dangling}",
        )
    return steps


def _to_summary(t: WorkflowTemplate) -> WorkflowSummary:
    return WorkflowSummary(
        id=t.id,
        name=t.name,
        description=t.description,
        n_steps=len((t.plan or {}).get("steps", [])),
        shared=t.user_id is None,
        updated_at=t.updated_at.isoformat() if t.updated_at else None,
    )


def _accessible(t: WorkflowTemplate, user: Optional[User]) -> bool:
    """Without accounts (auth off) everything is accessible, as before."""
    return user is None or user_can_access_workflow(user, t)


def _editable(t: WorkflowTemplate, user: Optional[User]) -> bool:
    return user is None or t.user_id == user.id or user.role == "admin"


@router.get("", response_model=List[WorkflowSummary])
def list_workflows(db: DBSession = Depends(get_db), user: Optional[User] = Depends(get_request_user)):
    """List the caller's saved workflow templates and the shared ones (without plan payloads)."""
    query = db.query(WorkflowTemplate)
    if user is not None and user.role != "admin":
        query = query.filter((WorkflowTemplate.user_id == user.id) | (WorkflowTemplate.user_id.is_(None)))
    rows = query.order_by(WorkflowTemplate.updated_at.desc()).all()
    return [_to_summary(t) for t in rows]


@router.post("", response_model=WorkflowDetail)
def save_workflow(
    request: WorkflowSaveRequest,
    db: DBSession = Depends(get_db),
    user: Optional[User] = Depends(get_request_user),
):
    """Save a new template, or overwrite the caller's own template of that name."""
    _validate_plan(request.plan)
    owner = user.id if user is not None else None

    query = db.query(WorkflowTemplate).filter(WorkflowTemplate.name == request.name)
    template = query.filter(
        WorkflowTemplate.user_id.is_(None) if owner is None else WorkflowTemplate.user_id == owner
    ).first()
    if template is None:
        template = WorkflowTemplate(name=request.name, user_id=owner)
        db.add(template)
    template.description = request.description
    template.plan = request.plan
    template.layout = request.layout
    db.commit()
    db.refresh(template)
    logger.info("Saved workflow template '%s' (%s)", template.name, template.id)
    return WorkflowDetail(**_to_summary(template).model_dump(), plan=template.plan, layout=template.layout)


@router.get("/{workflow_id}", response_model=WorkflowDetail)
def get_workflow(
    workflow_id: str,
    db: DBSession = Depends(get_db),
    user: Optional[User] = Depends(get_request_user),
):
    """Fetch one template including plan and layout; another account's template answers 404."""
    template = db.get(WorkflowTemplate, workflow_id)
    if template is None or not _accessible(template, user):
        raise HTTPException(status_code=404, detail="workflow template not found")
    return WorkflowDetail(**_to_summary(template).model_dump(), plan=template.plan, layout=template.layout)


@router.delete("/{workflow_id}")
def delete_workflow(
    workflow_id: str,
    db: DBSession = Depends(get_db),
    user: Optional[User] = Depends(get_request_user),
):
    """Delete a template. Missing and inaccessible ids are a 404, not a silent
    success; a shared template is removed only by an admin."""
    template = db.get(WorkflowTemplate, workflow_id)
    if template is None or not _accessible(template, user):
        raise HTTPException(status_code=404, detail="workflow template not found")
    if not _editable(template, user):
        raise HTTPException(status_code=403, detail="Only the owner or an admin can delete this workflow")
    db.delete(template)
    db.commit()
    return {"deleted": workflow_id}
