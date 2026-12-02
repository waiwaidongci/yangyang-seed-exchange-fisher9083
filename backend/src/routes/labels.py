from uuid import UUID

from fastapi import APIRouter, Depends

from src.enums import Role
from src.schemas.labels import (
    ApprovalInput,
    CheckoutInput,
    CorrectionInput,
    EventItem,
    HandoffInput,
    ReleaseInput,
    RevisionState,
)
from src.security import current_user, require, require_any
from src.services import labels


router = APIRouter(prefix="/runs/{run_id}/labels", tags=["Label revisions"])


@router.get("", response_model=RevisionState)
def read(run_id: UUID, _user=Depends(current_user)):
    result = labels.read(run_id)
    return {**result["state"], "run_id": run_id}


@router.get("/events", response_model=list[EventItem])
def events(run_id: UUID, _user=Depends(current_user)):
    return labels.read(run_id)["events"]


@router.post("/corrections", response_model=RevisionState, status_code=201)
def correct(run_id: UUID, data: CorrectionInput, user=Depends(require_any(Role.ANALYST, Role.REVIEWER))):
    result = labels.correct(run_id, user["id"], data)
    return {**result["state"], "run_id": run_id}


@router.post("/checkout", response_model=RevisionState, status_code=201)
def checkout(run_id: UUID, data: CheckoutInput, user=Depends(require_any(Role.ANALYST, Role.REVIEWER))):
    result = labels.checkout(run_id, user["id"], data)
    return {**result["state"], "run_id": run_id}


@router.post("/releases", response_model=RevisionState, status_code=201)
def release(run_id: UUID, data: ReleaseInput, user=Depends(require_any(Role.ANALYST, Role.REVIEWER))):
    result = labels.release(run_id, user["id"], data)
    return {**result["state"], "run_id": run_id}


@router.post("/approval", response_model=RevisionState, status_code=201)
def approve(run_id: UUID, data: ApprovalInput, user=Depends(require(Role.REVIEWER))):
    result = labels.approve(run_id, user["id"], data)
    return {**result["state"], "run_id": run_id}


@router.post("/handoff", response_model=RevisionState, status_code=201)
def handoff(run_id: UUID, data: HandoffInput, user=Depends(require(Role.REVIEWER))):
    result = labels.handoff(run_id, user["id"], data)
    return {**result["state"], "run_id": run_id}
