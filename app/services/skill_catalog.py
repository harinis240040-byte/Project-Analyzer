"""
Loads and, if needed, extends the skill catalog stored as a JSON file
(no database, per the brief).
"""
from __future__ import annotations

import json
import os
import threading

from app.models.schemas import SkillCatalogEntry


class SkillCatalogError(ValueError):
    pass


_lock = threading.Lock()


def load_catalog(path: str) -> list[SkillCatalogEntry]:
    if not os.path.exists(path):
        raise SkillCatalogError(f"Skill catalog file not found at {path!r}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except json.JSONDecodeError as e:
        raise SkillCatalogError(f"Skill catalog file is not valid JSON: {e}") from e

    if not isinstance(raw, list):
        raise SkillCatalogError("Skill catalog JSON must be a list of {skill_id, skill_name} objects")

    catalog: list[SkillCatalogEntry] = []
    seen_ids = set()
    for item in raw:
        try:
            entry = SkillCatalogEntry(**item)
        except Exception as e:
            raise SkillCatalogError(f"Invalid skill catalog entry {item!r}: {e}") from e
        if entry.skill_id in seen_ids:
            raise SkillCatalogError(f"Duplicate skill_id in catalog: {entry.skill_id!r}")
        seen_ids.add(entry.skill_id)
        catalog.append(entry)

    if not catalog:
        raise SkillCatalogError("Skill catalog is empty")

    return catalog


def add_skill_if_missing(path: str, skill_name: str) -> SkillCatalogEntry:
    """Append a new skill to the catalog file if it doesn't already exist (by name, case-insensitive)."""
    import uuid

    with _lock:
        catalog = load_catalog(path)
        for entry in catalog:
            if entry.skill_name.strip().lower() == skill_name.strip().lower():
                return entry

        new_entry = SkillCatalogEntry(skill_id=str(uuid.uuid4()), skill_name=skill_name)
        catalog.append(new_entry)
        with open(path, "w", encoding="utf-8") as f:
            json.dump([c.model_dump() for c in catalog], f, indent=2)
        return new_entry
