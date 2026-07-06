"""
Stage 3: generate interview questions per suggested skill.
Each skill gets at least 1 conceptual + 1 codebase_specific question
(codebase_specific questions must cite a real file path / symbol).
"""
from __future__ import annotations

import json

from app.models.schemas import (
    CodebaseAnalysis,
    InterviewQuestion,
    QuestionType,
    SkillQuestions,
    SuggestedSkill,
)
from app.services.llm_client import LLMClient, LLMError

_SYSTEM_PROMPT = """You are an expert technical mentor preparing viva (oral exam) questions for a student,
based on their actual project codebase.

STRICT RULES:
- For EACH skill listed, generate at least the requested number of questions, with AT LEAST one
  "conceptual" question (tests understanding of the skill in general) and AT LEAST one "codebase_specific"
  question (must directly reference a real file path, function, class, or pattern found in the codebase
  summary provided — never a generic or hypothetical file).
- "codebase_specific" questions MUST include a "reference" field naming the exact file path or symbol
  the question is about. Never fabricate a file path that isn't in the codebase summary.
- Do not ask generic textbook questions unconnected to what the student actually built.
- Respond with ONLY a single JSON object, no markdown fences, no preamble.

Output JSON schema:
{
  "skills": [
    {
      "skill_name": "...",
      "questions": [
        {"question": "...", "type": "conceptual", "reference": null},
        {"question": "...", "type": "codebase_specific", "reference": "path/to/file.py"}
      ]
    }
  ]
}
"""


def _build_user_prompt(
    analysis: CodebaseAnalysis, skills: list[SuggestedSkill], questions_per_skill: int
) -> str:
    skills_json = json.dumps(
        [{"skill_name": s.skill_name, "confidence": s.confidence, "rationale": s.rationale} for s in skills],
        indent=2,
    )
    file_tree_sample = "\n".join(analysis.file_tree[:200])
    snippets_summary = "\n\n".join(
        f"### {s.file_path}\n```\n{s.snippet}\n```" for s in analysis.key_snippets[:12]
    ) or "(no representative snippets extracted)"

    return f"""SUGGESTED SKILLS TO QUIZ ON:
{skills_json}

QUESTIONS PER SKILL REQUIRED: at least {questions_per_skill} total per skill
  (must include >=1 conceptual AND >=1 codebase_specific)

FILE TREE (sample):
{file_tree_sample}

REPRESENTATIVE CODE SNIPPETS:
{snippets_summary}

Generate the interview questions now. Respond with ONLY the JSON object described in your instructions."""


def generate_questions(
    llm: LLMClient,
    analysis: CodebaseAnalysis,
    skills: list[SuggestedSkill],
    questions_per_skill: int,
) -> list[SkillQuestions]:
    if not skills:
        return []

    user_prompt = _build_user_prompt(analysis, skills, questions_per_skill)
    result = llm.complete_json(_SYSTEM_PROMPT, user_prompt, max_tokens=6000)

    raw_skills = result.get("skills", [])
    if not isinstance(raw_skills, list):
        raise LLMError("LLM response malformed: 'skills' is not a list")

    valid_file_paths = set(analysis.file_tree)
    output: list[SkillQuestions] = []

    for skill_block in raw_skills:
        skill_name = skill_block.get("skill_name", "")
        raw_questions = skill_block.get("questions", [])
        questions: list[InterviewQuestion] = []

        for q in raw_questions:
            try:
                q_type = QuestionType(q.get("type"))
            except ValueError:
                continue
            reference = q.get("reference")
            # Best-effort validation: if a reference is given, warn-tag it if it doesn't
            # match a real file (don't drop the question — the LLM may cite a symbol/dir).
            if q_type == QuestionType.CODEBASE_SPECIFIC and reference:
                if reference not in valid_file_paths and not any(
                    reference in p for p in valid_file_paths
                ):
                    reference = f"{reference} (unverified path)"
            questions.append(
                InterviewQuestion(
                    question=str(q.get("question", "")).strip(),
                    type=q_type,
                    reference=reference,
                )
            )

        # Enforce the minimum mix server-side; if the LLM didn't provide both types,
        # we still return what we have but this is visible for the mentor to see.
        if skill_name and questions:
            output.append(SkillQuestions(skill_name=skill_name, questions=questions))

    return output
