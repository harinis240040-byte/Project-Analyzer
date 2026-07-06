"""
Live viva proctoring: in-memory session store, event ingestion, severity
classification, and final integrity report computation.

Design principle carried over from the brief: signals, not surveillance.
This module never receives or stores raw video/audio — only small,
timestamped event objects (see ProctorEventIn). All thresholds are read
from Settings, not hard-coded, so a mentor/admin can retune sensitivity
via .env without touching code.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.config import Settings
from app.models.schemas import (
    IntegrityFlag,
    ProctorEventIn,
    ProctorEventType,
    ProctoringReport,
    RiskLevel,
    Severity,
    SkillQuestions,
)


class ProctoringError(ValueError):
    """Raised for invalid session operations (unknown session, wrong lifecycle order, etc.)."""


@dataclass
class VivaSession:
    session_id: str
    analysis_id: str
    questions: list[SkillQuestions]
    created_at: float = field(default_factory=time.time)
    last_event_at: float = field(default_factory=time.time)
    started: bool = False
    id_check_result: ProctorEventType | None = None
    events: list[ProctorEventIn] = field(default_factory=list)
    ended: bool = False


class SessionStore:
    """Thread-safe in-memory store. Sessions live only for the process lifetime,
    consistent with the brief's 'no database' / lightweight local store requirement."""

    def __init__(self):
        self._sessions: dict[str, VivaSession] = {}
        self._lock = threading.Lock()

    def create(self, analysis_id: str, questions: list[SkillQuestions]) -> VivaSession:
        session_id = f"sess-{uuid.uuid4().hex[:12]}"
        session = VivaSession(session_id=session_id, analysis_id=analysis_id, questions=questions)
        with self._lock:
            self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> VivaSession:
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise ProctoringError(f"Unknown session_id: {session_id!r}")
        return session

    def touch(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session:
                session.last_event_at = time.time()


# Module-level singleton store (in-memory, per the brief's "no database" requirement).
_store = SessionStore()


def get_store() -> SessionStore:
    return _store


CONSENT_NOTICE = (
    "This viva session is monitored for academic integrity purposes. Your camera feed is processed "
    "locally in your browser only — no raw video or audio is ever sent to or stored on our servers. "
    "The browser sends only lightweight signals (e.g. whether your face is visible, gaze direction, "
    "tab/fullscreen changes) with timestamps. These signals are used solely to compute an integrity "
    "score for your mentor's review. By continuing, you consent to this monitoring for the duration "
    "of the session."
)


def start_session(analysis_id: str, questions: list[SkillQuestions]) -> VivaSession:
    return _store.create(analysis_id, questions)


def record_lifecycle_start(session_id: str) -> VivaSession:
    session = _store.get(session_id)
    if session.ended:
        raise ProctoringError("Session already ended")
    session.started = True
    session.last_event_at = time.time()
    return session


def _severity_for_duration(duration_ms: int | None, low_ms: int, medium_ms: int, high_ms: int) -> Severity:
    d = duration_ms or 0
    if d >= high_ms:
        return Severity.HIGH
    if d >= medium_ms:
        return Severity.MEDIUM
    if d >= low_ms:
        return Severity.LOW
    return Severity.LOW  # any recorded occurrence is at minimum "low"


def classify_event(event: ProctorEventIn, settings: Settings) -> IntegrityFlag | None:
    """
    Turn a raw event into an IntegrityFlag if it represents an integrity concern.
    Lifecycle/bookkeeping events (interview_started, id_verified, snapshot_captured)
    are not flags themselves; id_failed IS a flag.
    """
    et = event.event_type

    if et in (
        ProctorEventType.INTERVIEW_STARTED,
        ProctorEventType.ID_VERIFIED,
        ProctorEventType.SNAPSHOT_CAPTURED,
    ):
        return None

    if et == ProctorEventType.ID_FAILED:
        return IntegrityFlag(type=et, timestamp=event.timestamp, severity=Severity.HIGH,
                              duration_ms=event.duration_ms, detail="Identity verification failed")

    if et == ProctorEventType.GAZE_OFF_SCREEN:
        sev = _severity_for_duration(
            event.duration_ms, settings.gaze_off_screen_low_ms,
            settings.gaze_off_screen_medium_ms, settings.gaze_off_screen_high_ms,
        )
        return IntegrityFlag(type=et, timestamp=event.timestamp, severity=sev, duration_ms=event.duration_ms)

    if et == ProctorEventType.FACE_NOT_DETECTED:
        sev = _severity_for_duration(
            event.duration_ms, settings.face_not_detected_low_ms,
            settings.face_not_detected_medium_ms, settings.face_not_detected_high_ms,
        )
        return IntegrityFlag(type=et, timestamp=event.timestamp, severity=sev, duration_ms=event.duration_ms)

    flat_severity_map = {
        ProctorEventType.MULTIPLE_FACES_DETECTED: settings.multiple_faces_severity,
        ProctorEventType.TAB_SWITCHED: settings.tab_switched_severity,
        ProctorEventType.FULLSCREEN_EXITED: settings.fullscreen_exited_severity,
        ProctorEventType.PASTE_ATTEMPTED: settings.paste_attempted_severity,
        ProctorEventType.SCREENSHOT_DETECTED: settings.screenshot_detected_severity,
    }
    if et in flat_severity_map:
        sev = Severity(flat_severity_map[et])
        return IntegrityFlag(type=et, timestamp=event.timestamp, severity=sev, duration_ms=event.duration_ms)

    return None


def record_event(event: ProctorEventIn, settings: Settings) -> VivaSession:
    session = _store.get(event.session_id)
    if session.ended:
        raise ProctoringError("Cannot record events on an ended session")
    if not session.started and event.event_type != ProctorEventType.INTERVIEW_STARTED:
        raise ProctoringError(
            "Session must open with 'interview_started' before other events are accepted"
        )
    if event.event_type == ProctorEventType.INTERVIEW_STARTED:
        session.started = True
    if event.event_type in (ProctorEventType.ID_VERIFIED, ProctorEventType.ID_FAILED):
        session.id_check_result = event.event_type

    session.events.append(event)
    session.last_event_at = time.time()
    return session


def _connection_dropped(session: VivaSession, settings: Settings) -> bool:
    if session.ended:
        return False
    idle_seconds = time.time() - session.last_event_at
    return idle_seconds > settings.event_heartbeat_timeout_seconds


def compute_integrity_report(session_id: str, settings: Settings) -> ProctoringReport:
    session = _store.get(session_id)

    dropped = _connection_dropped(session, settings)
    session.ended = True

    flags: list[IntegrityFlag] = []
    for event in session.events:
        flag = classify_event(event, settings)
        if flag:
            flags.append(flag)

    # A dropped connection is itself a flag, per the brief — never treated as clean.
    if dropped:
        flags.append(
            IntegrityFlag(
                type=ProctorEventType.FACE_NOT_DETECTED,
                timestamp=datetime.now(timezone.utc),
                severity=Severity.HIGH,
                detail="Client stopped sending events (connection lost or camera denied)",
            )
        )

    id_check = session.id_check_result or ProctorEventType.ID_FAILED
    if session.id_check_result is None:
        # No identity check ever resolved — treat as a failed/never-verified check, not "clean".
        flags.append(
            IntegrityFlag(
                type=ProctorEventType.ID_FAILED,
                timestamp=datetime.now(timezone.utc),
                severity=Severity.HIGH,
                detail="Session ended without a resolved identity check",
            )
        )

    weight_map = {
        Severity.LOW: settings.severity_weight_low,
        Severity.MEDIUM: settings.severity_weight_medium,
        Severity.HIGH: settings.severity_weight_high,
    }
    penalty = sum(weight_map[f.severity] for f in flags)
    integrity_score = max(0.0, min(1.0, 1.0 - penalty))

    if integrity_score >= settings.risk_low_min_score:
        risk_level = RiskLevel.LOW
    elif integrity_score >= settings.risk_medium_min_score:
        risk_level = RiskLevel.MEDIUM
    else:
        risk_level = RiskLevel.HIGH

    # A dropped connection or an identity check that never resolved must never present
    # as "low risk" no matter how the numeric score works out -- these are exactly the
    # cases the brief says can't be treated as a clean session.
    if dropped or id_check != ProctorEventType.ID_VERIFIED:
        if risk_level == RiskLevel.LOW:
            risk_level = RiskLevel.MEDIUM

    flag_summary: dict[str, int] = {}
    for f in flags:
        flag_summary[f.type.value] = flag_summary.get(f.type.value, 0) + 1

    narrative = _build_narrative(flags, risk_level, dropped, id_check)

    return ProctoringReport(
        session_id=session_id,
        id_check=id_check,
        integrity_score=round(integrity_score, 3),
        risk_level=risk_level,
        flag_summary=flag_summary,
        flags=flags,
        narrative=narrative,
        connection_dropped=dropped,
    )


def _build_narrative(
    flags: list[IntegrityFlag], risk_level: RiskLevel, dropped: bool, id_check: ProctorEventType
) -> str:
    if dropped:
        return (
            "The proctoring connection was lost partway through the session (no further signals were "
            "received), which cannot be treated as a clean run and has been flagged accordingly. "
            "The mentor should review this session manually."
        )
    if id_check == ProctorEventType.ID_FAILED:
        return (
            "Identity verification did not succeed for this session. The mentor should confirm the "
            "student's identity manually before accepting these results."
        )
    if not flags:
        return "No integrity concerns were detected. The student remained on-screen and attentive throughout."

    high = sum(1 for f in flags if f.severity == Severity.HIGH)
    medium = sum(1 for f in flags if f.severity == Severity.MEDIUM)
    low = sum(1 for f in flags if f.severity == Severity.LOW)

    if risk_level == RiskLevel.HIGH:
        return (
            f"Multiple integrity concerns were recorded ({high} high, {medium} medium, {low} low severity), "
            "indicating a meaningful risk that the student was distracted or received outside assistance. "
            "Manual review of this session is strongly recommended."
        )
    if risk_level == RiskLevel.MEDIUM:
        return (
            f"Some integrity signals were recorded ({high} high, {medium} medium, {low} low severity). "
            "These are not conclusive but warrant a brief mentor review alongside the technical evaluation."
        )
    return (
        f"The student remained on-screen for the large majority of the session; a small number of minor "
        f"signals were recorded ({low} low severity) with no clear evidence of external assistance."
    )