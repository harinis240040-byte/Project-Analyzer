"""
POST /analyze-submission

Runs stages 1-3 of the pipeline: safe extraction, skill suggestion,
question generation, and outcome evaluation. Returns everything needed
for the mentor plus an analysis_id used to start the live viva session.
"""
from __future__ import annotations

import shutil
import tempfile
import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.config import Settings, get_settings
from app.models.schemas import (
    CombinedEvaluation,
    EvaluationReport,
    SubmissionMetadata,
)
from app.services import skill_catalog as skill_catalog_service
from app.services.analysis_store import get_analysis_store
from app.services.codebase_analyzer import analyze_codebase
from app.services.llm_client import LLMClient, LLMError, LLMUsageTracker
from app.services.outcome_evaluator import evaluate_outcomes
from app.services.question_generator import generate_questions
from app.services.skill_suggester import suggest_skills
from app.utils.safe_zip import UnsafeZipError, safe_extract_zip

router = APIRouter()


@router.post("/analyze-submission", response_model=CombinedEvaluation)
async def analyze_submission(
    project_title: str = Form(...),
    project_description: str = Form(...),
    project_outcomes: str | None = Form(None),
    questions_per_skill: int = Form(2),
    zip_file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
):
    start_time = time.time()

    if not project_title.strip():
        raise HTTPException(status_code=400, detail="project_title must not be empty")
    if not project_description.strip():
        raise HTTPException(status_code=400, detail="project_description must not be empty")
    if questions_per_skill < 1 or questions_per_skill > 10:
        raise HTTPException(status_code=400, detail="questions_per_skill must be between 1 and 10")
    if not zip_file.filename or not zip_file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="zip_file must be a .zip archive")

    # Load skill catalog up front so a bad catalog fails fast with a clear error.
    try:
        catalog = skill_catalog_service.load_catalog(settings.skill_catalog_path)
    except skill_catalog_service.SkillCatalogError as e:
        raise HTTPException(status_code=500, detail=f"Skill catalog error: {e}") from e

    tmp_dir = tempfile.mkdtemp(prefix="submission_")
    zip_path = f"{tmp_dir}/upload.zip"
    extraction_start = time.time()

    try:
        contents = await zip_file.read()
        if not contents:
            raise HTTPException(status_code=400, detail="Uploaded zip_file is empty")
        with open(zip_path, "wb") as f:
            f.write(contents)

        try:
            extraction = safe_extract_zip(zip_path, f"{tmp_dir}/extracted", settings)
        except UnsafeZipError as e:
            raise HTTPException(status_code=400, detail=f"Invalid or unsafe ZIP: {e}") from e

        extraction_time_ms = int((time.time() - extraction_start) * 1000)

        analysis = analyze_codebase(extraction)

        usage = LLMUsageTracker()
        try:
            llm = LLMClient(settings, usage)
        except LLMError as e:
            raise HTTPException(status_code=502, detail=str(e)) from e

        try:
            suggested_skills = suggest_skills(llm, analysis, catalog)
            questions = generate_questions(llm, analysis, suggested_skills, questions_per_skill)
            summary = evaluate_outcomes(
                llm, project_title, project_description, project_outcomes, analysis
            )
        except LLMError as e:
            raise HTTPException(status_code=502, detail=f"LLM processing failed: {e}") from e

        evaluation_report = EvaluationReport(skills=questions, summary=summary)
        processing_time_ms = int((time.time() - start_time) * 1000)
        metadata = SubmissionMetadata(
            files_analyzed=extraction.total_files,
            extraction_time_ms=extraction_time_ms,
            model_tokens_used=usage.total_tokens,
        )

        record = get_analysis_store().save(
            project_title=project_title,
            suggested_skills=suggested_skills,
            evaluation_report=evaluation_report,
            metadata=metadata,
            analysis_processing_time_ms=processing_time_ms,
        )

        return CombinedEvaluation(
            project_title=project_title,
            suggested_skills=suggested_skills,
            evaluation_report=evaluation_report,
            proctoring_report=None,  # populated later via /viva-session/end
            metadata=metadata,
            processing_time_ms=processing_time_ms,
            analysis_id=record.analysis_id,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
