"""
POST /viva-session/start
POST /viva-session/event
POST /viva-session/end

Stages 4-5 of the pipeline: run and monitor the live proctored viva,
then compute the final integrity report and merge it with the earlier
analysis into the single combined evaluation package (per the brief's
"Combined Output" section).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.config import Settings, get_settings
from app.models.schemas import (
    CombinedEvaluation,
    ProctorEventIn,
    VivaSessionEndRequest,
    VivaSessionStartRequest,
    VivaSessionStartResponse,
)
from app.services import proctoring
from app.services.analysis_store import get_analysis_store

router = APIRouter()


@router.post("/viva-session/start", response_model=VivaSessionStartResponse)
async def start_viva_session(payload: VivaSessionStartRequest):
    record = get_analysis_store().get(payload.analysis_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail=f"No analysis found for analysis_id={payload.analysis_id!r}. "
            f"Call /analyze-submission first.",
        )

    session = proctoring.start_session(analysis_id=payload.analysis_id, questions=record.questions)

    return VivaSessionStartResponse(
        session_id=session.session_id,
        consent_notice=proctoring.CONSENT_NOTICE,
        questions=record.questions,
    )


@router.post("/viva-session/event")
async def post_viva_event(
    event: ProctorEventIn,
    settings: Settings = Depends(get_settings),
):
    try:
        proctoring.record_event(event, settings)
    except proctoring.ProctoringError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"status": "ok", "session_id": event.session_id, "event_type": event.event_type.value}


@router.post("/viva-session/end", response_model=CombinedEvaluation)
async def end_viva_session(
    payload: VivaSessionEndRequest,
    settings: Settings = Depends(get_settings),
):
    # Look up which analysis this session belongs to *before* computing the report,
    # since compute_integrity_report marks the session as ended.
    try:
        session = proctoring.get_store().get(payload.session_id)
    except proctoring.ProctoringError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    record = get_analysis_store().get(session.analysis_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail=f"No analysis found for the session's analysis_id={session.analysis_id!r}.",
        )

    try:
        proctoring_report = proctoring.compute_integrity_report(payload.session_id, settings)
    except proctoring.ProctoringError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    return CombinedEvaluation(
        project_title=record.project_title,
        suggested_skills=record.suggested_skills,
        evaluation_report=record.evaluation_report,
        proctoring_report=proctoring_report,
        metadata=record.metadata,
        processing_time_ms=record.analysis_processing_time_ms,
        analysis_id=record.analysis_id,
    )
