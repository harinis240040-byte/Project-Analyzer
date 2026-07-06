"""
In-memory store bridging /analyze-submission results to /viva-session/*.
Per the brief: no database — this is a lightweight local store scoped to
the process lifetime.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field

from app.models.schemas import EvaluationReport, SkillQuestions, SubmissionMetadata, SuggestedSkill


@dataclass
class StoredAnalysis:
    analysis_id: str
    project_title: str
    suggested_skills: list[SuggestedSkill]
    evaluation_report: EvaluationReport
    metadata: SubmissionMetadata
    analysis_processing_time_ms: int
    questions: list[SkillQuestions] = field(default_factory=list)


class AnalysisStore:
    def __init__(self):
        self._items: dict[str, StoredAnalysis] = {}
        self._lock = threading.Lock()

    def save(
        self,
        project_title: str,
        suggested_skills: list[SuggestedSkill],
        evaluation_report: EvaluationReport,
        metadata: SubmissionMetadata,
        analysis_processing_time_ms: int,
    ) -> StoredAnalysis:
        analysis_id = f"an-{uuid.uuid4().hex[:12]}"
        record = StoredAnalysis(
            analysis_id=analysis_id,
            project_title=project_title,
            suggested_skills=suggested_skills,
            evaluation_report=evaluation_report,
            metadata=metadata,
            analysis_processing_time_ms=analysis_processing_time_ms,
            questions=evaluation_report.skills,
        )
        with self._lock:
            self._items[analysis_id] = record
        return record

    def get(self, analysis_id: str) -> StoredAnalysis | None:
        with self._lock:
            return self._items.get(analysis_id)


_store = AnalysisStore()


def get_analysis_store() -> AnalysisStore:
    return _store
