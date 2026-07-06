"""
Thin wrapper around the Google Gemini API. Centralizes:
  - JSON-only prompting convention (uses Gemini's native JSON response mode)
  - token usage accumulation (for the metadata.model_tokens_used field)
  - error handling -> raises LLMError, which routers map to HTTP 502
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from google import genai
from google.genai import types
from google.genai.errors import APIError

from app.config import Settings


class LLMError(RuntimeError):
    """Raised on any LLM call failure (network, auth, malformed response)."""


@dataclass
class LLMUsageTracker:
    total_tokens: int = 0

    def add(self, input_tokens: int, output_tokens: int) -> None:
        self.total_tokens += input_tokens + output_tokens


class LLMClient:
    def __init__(self, settings: Settings, usage: LLMUsageTracker):
        if not settings.gemini_api_key:
            raise LLMError(
                "GEMINI_API_KEY is not configured. Set it in your .env file (see .env.example)."
            )
        self._client = genai.Client(api_key=settings.gemini_api_key)
        self._model = settings.gemini_model
        self._usage = usage

    def complete_json(self, system: str, user: str, max_tokens: int = 8000) -> dict:
        """Call the model and parse a strict JSON object out of the response."""
        resp = self._generate(system, user, max_tokens)

        usage_meta = getattr(resp, "usage_metadata", None)
        if usage_meta is not None:
            self._usage.add(
                getattr(usage_meta, "prompt_token_count", 0) or 0,
                getattr(usage_meta, "candidates_token_count", 0) or 0,
            )

        finish_reason = None
        candidates = getattr(resp, "candidates", None) or []
        if candidates:
            finish_reason = getattr(candidates[0], "finish_reason", None)

        raw_text = (getattr(resp, "text", None) or "").strip()
        if not raw_text:
            raise LLMError(
                f"LLM returned an empty response (finish_reason={finish_reason}). "
                f"This can happen if the response was truncated or blocked by safety filters."
            )

        parsed = self._extract_json(raw_text)
        if parsed is None:
            snippet = raw_text[:300].replace("\n", " ")
            raise LLMError(
                f"LLM response did not contain valid JSON (finish_reason={finish_reason}). "
                f"Raw response started with: {snippet!r}"
            )
        return parsed

    def _generate(self, system: str, user: str, max_tokens: int):
        """Call generate_content, disabling 'thinking' tokens where supported so the
        full token budget goes toward visible JSON output. Falls back to a plain call
        if the installed SDK/model rejects the thinking_config field in any way
        (pydantic validation error, TypeError, or an API-side rejection)."""
        try:
            return self._client.models.generate_content(
                model=self._model,
                contents=user,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    max_output_tokens=max_tokens,
                    response_mime_type="application/json",
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                ),
            )
        except Exception:
            # thinking_config isn't supported by this SDK version/model (could be a
            # pydantic validation error, TypeError, or an API-side rejection) --
            # fall through and retry without it rather than failing the request.
            pass

        try:
            return self._client.models.generate_content(
                model=self._model,
                contents=user,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    max_output_tokens=max_tokens,
                    response_mime_type="application/json",
                ),
            )
        except APIError as e:
            raise LLMError(f"LLM call failed: {e}") from e
        except Exception as e:
            raise LLMError(f"LLM call failed: {e}") from e

    @staticmethod
    def _extract_json(text: str) -> dict | None:
        # Gemini's response_mime_type="application/json" should return raw JSON, but
        # strip markdown code fences defensively in case the model adds them anyway.
        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        candidate = fenced.group(1).strip() if fenced else text.strip()
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            # Last resort: find the outermost { ... } span.
            start = candidate.find("{")
            end = candidate.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(candidate[start:end + 1])
                except json.JSONDecodeError:
                    return None
            return None