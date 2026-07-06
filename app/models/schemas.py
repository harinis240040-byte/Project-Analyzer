"""
Pydantic schemas shared across the analysis pipeline and the proctoring pipeline.
These are the single source of truth for request/response shapes.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


# ───────────────────────────── Codebase analysis ─────────────────────────────

class DependencyInfo(BaseModel):
    source_file: str
    manager: str  # e.g. "pip", "npm", "poetry"
    packages: list[str] = Field(default_factory=list)


class CodeSnippet(BaseModel):
    file_path: str
    symbol: Optional[str] = None  # function/class name if applicable
    snippet: str


class CodebaseAnalysis(BaseModel):
    file_tree: list[str]
    total_files: int
    languages: dict[str, int]  # extension -> count
    dependencies: list[DependencyInfo]
    key_snippets: list[CodeSnippet]
    readme_excerpt: Optional[str] = None


# ───────────────────────────── Skill suggestion ─────────────────────────────

class SkillCatalogEntry(BaseModel):
    skill_id: str
    skill_name: str


class SuggestedSkill(BaseModel):
    skill_id: str
    skill_name: str
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str


# ───────────────────────────── Interview questions ─────────────────────────────

class QuestionType(str, Enum):
    CONCEPTUAL = "conceptual"
    CODEBASE_SPECIFIC = "codebase_specific"


class InterviewQuestion(BaseModel):
    question: str
    type: QuestionType
    reference: Optional[str] = None  # file path / symbol cited, required for codebase_specific


class SkillQuestions(BaseModel):
    skill_name: str
    questions: list[InterviewQuestion]


# ───────────────────────────── Outcome evaluation / summary ─────────────────────────────

class OutcomeStatus(str, Enum):
    MET = "met"
    PARTIAL = "partial"
    NOT_MET = "not_met"
    NOT_VERIFIABLE = "not_verifiable"


class OutcomeEvaluation(BaseModel):
    outcome: str
    status: OutcomeStatus
    evidence: str
    gap: Optional[str] = None


class AlignmentLevel(str, Enum):
    STRONG = "strong"
    PARTIAL = "partial"
    WEAK = "weak"


class EvaluationSummary(BaseModel):
    overall_alignment: AlignmentLevel
    alignment_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    narrative: str
    outcome_evaluation: list[OutcomeEvaluation]
    strengths: list[str]
    gaps: list[str]


class EvaluationReport(BaseModel):
    skills: list[SkillQuestions]
    summary: EvaluationSummary


# ───────────────────────────── Proctoring ─────────────────────────────

class ProctorEventType(str, Enum):
    INTERVIEW_STARTED = "interview_started"
    ID_VERIFIED = "id_verified"
    ID_FAILED = "id_failed"
    SNAPSHOT_CAPTURED = "snapshot_captured"
    GAZE_OFF_SCREEN = "gaze_off_screen"
    MULTIPLE_FACES_DETECTED = "multiple_faces_detected"
    FACE_NOT_DETECTED = "face_not_detected"
    TAB_SWITCHED = "tab_switched"
    FULLSCREEN_EXITED = "fullscreen_exited"
    PASTE_ATTEMPTED = "paste_attempted"
    SCREENSHOT_DETECTED = "screenshot_detected"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ProctorEventIn(BaseModel):
    """Schema for events posted by the client. Raw video/audio is never accepted here."""
    session_id: str
    event_type: ProctorEventType
    timestamp: datetime
    duration_ms: Optional[int] = Field(default=None, ge=0)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)

    @field_validator("duration_ms")
    @classmethod
    def sane_duration(cls, v):
        if v is not None and v > 24 * 60 * 60 * 1000:
            raise ValueError("duration_ms exceeds plausible session length")
        return v


class IntegrityFlag(BaseModel):
    type: ProctorEventType
    timestamp: datetime
    severity: Severity
    duration_ms: Optional[int] = None
    detail: Optional[str] = None


class ProctoringReport(BaseModel):
    session_id: str
    id_check: ProctorEventType
    integrity_score: float = Field(ge=0.0, le=1.0)
    risk_level: RiskLevel
    flag_summary: dict[str, int]
    flags: list[IntegrityFlag]
    narrative: str
    connection_dropped: bool = False


# ───────────────────────────── Session start/end ─────────────────────────────

class VivaSessionStartRequest(BaseModel):
    analysis_id: str


class VivaSessionStartResponse(BaseModel):
    session_id: str
    consent_notice: str
    questions: list[SkillQuestions]


class VivaSessionEndRequest(BaseModel):
    session_id: str


# ───────────────────────────── Combined output ─────────────────────────────

class SubmissionMetadata(BaseModel):
    files_analyzed: int
    extraction_time_ms: int
    model_tokens_used: int


class CombinedEvaluation(BaseModel):
    project_title: str
    suggested_skills: list[SuggestedSkill]
    evaluation_report: EvaluationReport
    proctoring_report: Optional[ProctoringReport] = None
    metadata: SubmissionMetadata
    processing_time_ms: int
    analysis_id: str
