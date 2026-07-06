"""
Stage 2: suggest skills from the provided catalog only, each with a
confidence score and a rationale grounded in the codebase analysis.
"""
from __future__ import annotations

import json

from app.models.schemas import CodebaseAnalysis, SkillCatalogEntry, SuggestedSkill
from app.services.llm_client import LLMClient, LLMError

_SYSTEM_PROMPT = """You are an expert technical mentor evaluating a student's project submission.
You must suggest which skills from a FIXED catalog are demonstrated by the codebase.

STRICT RULES:
- You may ONLY suggest skills whose skill_id and skill_name appear in the provided catalog. Never invent skills.
- Every suggestion must include a confidence score between 0 and 1, and a rationale that cites concrete
  evidence from the codebase (specific files, frameworks, patterns, dependencies) — never a generic claim.
- Do not suggest a skill unless there is real evidence for it in the codebase summary provided.
- Respond with ONLY a single JSON object, no markdown fences, no preamble, no explanation text.

Output JSON schema:
{
  "suggested_skills": [
    {"skill_id": "...", "skill_name": "...", "confidence": 0.0-1.0, "rationale": "..."}
  ]
}
"""


def _build_user_prompt(analysis: CodebaseAnalysis, catalog: list[SkillCatalogEntry]) -> str:
    catalog_json = json.dumps([c.model_dump() for c in catalog], indent=2)

    deps_summary = "\n".join(
        f"- {d.source_file} ({d.manager}): {', '.join(d.packages[:25])}"
        for d in analysis.dependencies
    ) or "(no dependency manifests found)"

    langs_summary = ", ".join(f"{ext}: {count}" for ext, count in analysis.languages.items()) or "none detected"

    snippets_summary = "\n\n".join(
        f"### {s.file_path}\n```\n{s.snippet}\n```" for s in analysis.key_snippets[:12]
    ) or "(no representative code snippets extracted)"

    readme_block = f"\nREADME excerpt:\n{analysis.readme_excerpt}\n" if analysis.readme_excerpt else ""

    return f"""SKILL CATALOG (you may only choose from these):
{catalog_json}

CODEBASE SUMMARY
Total files: {analysis.total_files}
Language histogram: {langs_summary}

Dependencies:
{deps_summary}
{readme_block}
Representative code snippets:
{snippets_summary}

Suggest the skills from the catalog above that this codebase demonstrates, each with confidence and rationale
citing real evidence (file names, dependency names, code patterns). Respond with ONLY the JSON object described
in your instructions."""


def suggest_skills(
    llm: LLMClient, analysis: CodebaseAnalysis, catalog: list[SkillCatalogEntry]
) -> list[SuggestedSkill]:
    if not catalog:
        raise LLMError("Skill catalog is empty — cannot suggest skills")

    catalog_ids = {c.skill_id for c in catalog}
    catalog_by_id = {c.skill_id: c for c in catalog}

    user_prompt = _build_user_prompt(analysis, catalog)
    result = llm.complete_json(_SYSTEM_PROMPT, user_prompt, max_tokens=4000)

    raw_suggestions = result.get("suggested_skills", [])
    if not isinstance(raw_suggestions, list):
        raise LLMError("LLM response malformed: 'suggested_skills' is not a list")

    suggestions: list[SuggestedSkill] = []
    for item in raw_suggestions:
        skill_id = item.get("skill_id")
        # Enforce catalog-only constraint server-side — never trust the LLM alone.
        if skill_id not in catalog_ids:
            continue
        try:
            suggestions.append(
                SuggestedSkill(
                    skill_id=skill_id,
                    skill_name=catalog_by_id[skill_id].skill_name,  # always use catalog's canonical name
                    confidence=float(item.get("confidence", 0)),
                    rationale=str(item.get("rationale", "")).strip() or "No rationale provided.",
                )
            )
        except (TypeError, ValueError):
            continue

    suggestions.sort(key=lambda s: s.confidence, reverse=True)
    return suggestions
