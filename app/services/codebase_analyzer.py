"""
Stage 1: turn a validated extraction into a CodebaseAnalysis object
(file tree, dependencies, language histogram, key snippets, README excerpt).

This stage is pure Python (no LLM) — it just extracts structured facts.
The LLM stages downstream reason over this structured summary rather than
raw ZIP bytes, which keeps prompts small and grounded in real evidence.
"""
from __future__ import annotations

import os

from app.models.schemas import CodebaseAnalysis, CodeSnippet
from app.utils.safe_zip import ExtractionResult, detect_dependencies, language_histogram

_SNIPPET_MAX_CHARS = 1200
_MAX_SNIPPETS = 20


def _find_readme(extraction: ExtractionResult) -> str | None:
    for f in extraction.files:
        if os.path.basename(f.rel_path).lower().startswith("readme"):
            return f.content[:2000]
    return None


def _pick_key_snippets(extraction: ExtractionResult) -> list[CodeSnippet]:
    """
    Heuristic: prefer files that look like entrypoints, routers, models, or
    otherwise structurally significant, so the LLM sees representative code
    rather than the first N files alphabetically.
    """
    priority_hints = (
        "main", "app", "server", "route", "router", "view", "controller",
        "model", "schema", "service", "index", "api",
    )

    def score(rel_path: str) -> int:
        lower = rel_path.lower()
        s = 0
        for hint in priority_hints:
            if hint in lower:
                s += 2
        depth = rel_path.count(os.sep)
        s -= depth  # prefer shallower files slightly
        return s

    code_files = [
        f for f in extraction.files
        if os.path.splitext(f.rel_path)[1] in (
            ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rb", ".php"
        )
    ]
    code_files.sort(key=lambda f: score(f.rel_path), reverse=True)

    snippets: list[CodeSnippet] = []
    for f in code_files[:_MAX_SNIPPETS]:
        snippets.append(
            CodeSnippet(
                file_path=f.rel_path,
                symbol=None,
                snippet=f.content[:_SNIPPET_MAX_CHARS],
            )
        )
    return snippets


def analyze_codebase(extraction: ExtractionResult) -> CodebaseAnalysis:
    deps = detect_dependencies(extraction)
    langs = language_histogram(extraction)
    snippets = _pick_key_snippets(extraction)
    readme = _find_readme(extraction)

    return CodebaseAnalysis(
        file_tree=extraction.file_tree,
        total_files=extraction.total_files,
        languages=langs,
        dependencies=deps,
        key_snippets=snippets,
        readme_excerpt=readme,
    )
