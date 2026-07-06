"""
Centralized, environment-driven configuration.
Nothing that should be tunable (thresholds, limits, model name) is hard-coded
anywhere else in the app -- it all flows through this Settings object.
"""
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"

    # ZIP / extraction limits
    max_zip_size_mb: int = 50
    max_extracted_size_mb: int = 200
    max_files_in_zip: int = 2000
    max_file_read_kb: int = 64

    # Skill catalog
    skill_catalog_path: str = "data/skill_catalog.json"

    # Proctoring thresholds
    gaze_off_screen_low_ms: int = 3000
    gaze_off_screen_medium_ms: int = 8000
    gaze_off_screen_high_ms: int = 15000

    face_not_detected_low_ms: int = 3000
    face_not_detected_medium_ms: int = 8000
    face_not_detected_high_ms: int = 15000

    multiple_faces_severity: str = "high"
    tab_switched_severity: str = "medium"
    fullscreen_exited_severity: str = "medium"
    paste_attempted_severity: str = "high"
    screenshot_detected_severity: str = "high"

    event_heartbeat_timeout_seconds: int = 20

    severity_weight_low: float = 0.03
    severity_weight_medium: float = 0.08
    severity_weight_high: float = 0.18

    risk_low_min_score: float = 0.75
    risk_medium_min_score: float = 0.45

    session_ttl_seconds: int = 3600


@lru_cache
def get_settings() -> Settings:
    return Settings()
