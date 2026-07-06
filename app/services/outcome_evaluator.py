"""
Stage 3b: compare ZIP evidence against each stated project outcome and
produce the mentor-facing summary (alignment, narrative, strengths, gaps).
"""
from __future__ import annotations

import json
import re

from app.models.schemas import (
    AlignmentLevel,
    CodebaseAnalysis,
    EvaluationSummary,
    OutcomeEvaluation,
    OutcomeStatus,
)
from app.services.llm_client import LLMClient, LLMError

_SYSTEM_PROMPT = """You are an expert technical mentor writing an evaluation summary for a student's project.

STRICT RULES:
- For EACH stated outcome, decide a status: "met", "partial", "not_met", or "not_verifiable".
- Evidence MUST cite real files, modules, dependencies, or code patterns found in the codebase summary —
  never a generic or vague claim like "the code looks good". If there is no real evidence, use
  "not_verifiable" and say so honestly.
- overall_alignment must be "strong", "partial", or "weak", with an optional alignment_score (0-1).
- narrative must be 2-4 plain-English sentences for a human mentor to read — not just a bullet list.
- Respond with ONLY a single JSON object, no markdown fences, no preamble.

Output JSON schema:
{
  "overall_alignment": "strong|partial|weak",
  "alignment_score": 0.0-1.0,
  "narrative": "...",
  "outcome_evaluation": [
    {"outcome": "...", "status": "met|partial|not_met|not_verifiable", "evidence": "...", "gap": "..."}
  ],
  "strengths": ["..."],
  "gaps": ["..."]
}
"""


def split_outcomes(project_outcomes: str | None) -> list[str]:
    if not project_outcomes or not project_outcomes.strip():
        return []
    text = project_outcomes.strip()
    # Split on newlines first
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    outcomes: list[str] = []
    numbered_pattern = re.compile(r"^\s*(?:\d+[\.\)]|[-*•])\s*(.+)$")
    for line in lines:
        m = numbered_pattern.match(line)
        outcomes.append(m.group(1).strip() if m else line)
    return outcomes


def _build_user_prompt(
    project_title: str, project_description: str, outcomes: list[str], analysis: CodebaseAnalysis
) -> str:
    deps_summary = "\n".join(
        f"- {d.source_file} ({d.manager}): {', '.join(d.packages[:25])}"
        for d in analysis.dependencies
    ) or "(no dependency manifests found)"
    langs_summary = ", ".join(f"{ext}: {count}" for ext, count in analysis.languages.items()) or "none detected"
    snippets_summary = "\n\n".join(
        f"### {s.file_path}\n```\n{s.snippet}\n```" for s in analysis.key_snippets[:12]
    ) or "(no representative snippets extracted)"
    outcomes_block = "\n".join(f"{i+1}. {o}" for i, o in enumerate(outcomes)) or "(no outcomes stated)"

    return f"""PROJECT TITLE: {project_title}

PROJECT DESCRIPTION:
{project_description}

STATED OUTCOMES:
{outcomes_block}

CODEBASE SUMMARY
Total files: {analysis.total_files}
Language histogram: {langs_summary}

Dependencies:
{deps_summary}

Representative code snippets:
{snippets_summary}

Evaluate how well the codebase supports each stated outcome. Respond with ONLY the JSON object described
in your instructions."""


def evaluate_outcomes(
    llm: LLMClient,
    project_title: str,
    project_description: str,
    project_outcomes: str | None,
    analysis: CodebaseAnalysis,
) -> EvaluationSummary:
    outcomes = split_outcomes(project_outcomes)
    user_prompt = _build_user_prompt(project_title, project_description, outcomes, analysis)
    result = llm.complete_json(_SYSTEM_PROMPT, user_prompt, max_tokens=5000)

    try:
        overall_alignment = AlignmentLevel(result.get("overall_alignment"))
    except ValueError:
        raise LLMError("LLM response malformed: invalid 'overall_alignment'")

    raw_outcome_evals = result.get("outcome_evaluation", [])
    outcome_evals: list[OutcomeEvaluation] = []
    for item in raw_outcome_evals:
        try:
            status = OutcomeStatus(item.get("status"))
        except ValueError:
            continue
        outcome_evals.append(
            OutcomeEvaluation(
                outcome=str(item.get("outcome", "")).strip(),
                status=status,
                evidence=str(item.get("evidence", "")).strip() or "No evidence found.",
                gap=item.get("gap"),
            )
        )

    alignment_score = result.get("alignment_score")
    try:
        alignment_score = float(alignment_score) if alignment_score is not None else None
    except (TypeError, ValueError):
        alignment_score = None

    return EvaluationSummary(
        overall_alignment=overall_alignment,
        alignment_score=alignment_score,
        narrative=str(result.get("narrative", "")).strip() or "No narrative provided.",
        outcome_evaluation=outcome_evals,
        strengths=[str(s) for s in result.get("strengths", [])],
        gaps=[str(g) for g in result.get("gaps", [])],
    )
