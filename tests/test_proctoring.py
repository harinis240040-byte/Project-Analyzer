"""
Unit tests for the proctoring module: event schema validation, severity
classification, lifecycle enforcement, and integrity score computation.
"""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.models.schemas import ProctorEventIn, ProctorEventType, RiskLevel, Severity
from app.services import proctoring


@pytest.fixture
def settings():
    return Settings(
        gemini_api_key="test-key",
        gaze_off_screen_low_ms=3000,
        gaze_off_screen_medium_ms=8000,
        gaze_off_screen_high_ms=15000,
        severity_weight_low=0.03,
        severity_weight_medium=0.08,
        severity_weight_high=0.18,
        risk_low_min_score=0.75,
        risk_medium_min_score=0.45,
        event_heartbeat_timeout_seconds=20,
    )


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    """Ensure each test gets an isolated session store."""
    monkeypatch.setattr(proctoring, "_store", proctoring.SessionStore())


def test_event_schema_rejects_invalid_event_type():
    with pytest.raises(ValidationError):
        ProctorEventIn(
            session_id="sess-1",
            event_type="not_a_real_event",
            timestamp=datetime.now(timezone.utc),
        )


def test_event_schema_valid():
    event = ProctorEventIn(
        session_id="sess-1",
        event_type="gaze_off_screen",
        timestamp=datetime.now(timezone.utc),
        duration_ms=4200,
        confidence=0.81,
    )
    assert event.event_type == ProctorEventType.GAZE_OFF_SCREEN
    assert event.duration_ms == 4200


def test_session_must_start_with_interview_started(settings):
    session = proctoring.start_session(analysis_id="an-1", questions=[])
    bad_event = ProctorEventIn(
        session_id=session.session_id,
        event_type="gaze_off_screen",
        timestamp=datetime.now(timezone.utc),
        duration_ms=1000,
    )
    with pytest.raises(proctoring.ProctoringError, match="interview_started"):
        proctoring.record_event(bad_event, settings)


def test_clean_session_has_high_integrity_score(settings):
    session = proctoring.start_session(analysis_id="an-1", questions=[])
    start_event = ProctorEventIn(
        session_id=session.session_id,
        event_type="interview_started",
        timestamp=datetime.now(timezone.utc),
    )
    proctoring.record_event(start_event, settings)

    id_event = ProctorEventIn(
        session_id=session.session_id,
        event_type="id_verified",
        timestamp=datetime.now(timezone.utc),
    )
    proctoring.record_event(id_event, settings)

    report = proctoring.compute_integrity_report(session.session_id, settings)
    assert report.integrity_score == 1.0
    assert report.risk_level == RiskLevel.LOW
    assert report.id_check == ProctorEventType.ID_VERIFIED
    assert len(report.flags) == 0


def test_gaze_off_screen_severity_scales_with_duration(settings):
    session = proctoring.start_session(analysis_id="an-1", questions=[])
    proctoring.record_event(
        ProctorEventIn(session_id=session.session_id, event_type="interview_started",
                       timestamp=datetime.now(timezone.utc)),
        settings,
    )
    proctoring.record_event(
        ProctorEventIn(session_id=session.session_id, event_type="id_verified",
                       timestamp=datetime.now(timezone.utc)),
        settings,
    )
    # 10s gaze-off should classify as medium (>= 8000ms, < 15000ms)
    proctoring.record_event(
        ProctorEventIn(session_id=session.session_id, event_type="gaze_off_screen",
                       timestamp=datetime.now(timezone.utc), duration_ms=10000),
        settings,
    )
    report = proctoring.compute_integrity_report(session.session_id, settings)
    assert len(report.flags) == 1
    assert report.flags[0].severity == Severity.MEDIUM
    assert report.integrity_score == pytest.approx(1.0 - 0.08, abs=1e-6)


def test_dropped_connection_is_flagged_not_treated_as_clean(settings, monkeypatch):
    session = proctoring.start_session(analysis_id="an-1", questions=[])
    proctoring.record_event(
        ProctorEventIn(session_id=session.session_id, event_type="interview_started",
                       timestamp=datetime.now(timezone.utc)),
        settings,
    )
    proctoring.record_event(
        ProctorEventIn(session_id=session.session_id, event_type="id_verified",
                       timestamp=datetime.now(timezone.utc)),
        settings,
    )
    # Simulate the client having gone silent well beyond the heartbeat timeout.
    session.last_event_at -= (settings.event_heartbeat_timeout_seconds + 100)

    report = proctoring.compute_integrity_report(session.session_id, settings)
    assert report.connection_dropped is True
    assert any(f.detail and "connection" in f.detail.lower() for f in report.flags)
    assert report.risk_level != RiskLevel.LOW


def test_unresolved_identity_check_is_flagged(settings):
    session = proctoring.start_session(analysis_id="an-1", questions=[])
    proctoring.record_event(
        ProctorEventIn(session_id=session.session_id, event_type="interview_started",
                       timestamp=datetime.now(timezone.utc)),
        settings,
    )
    # No id_verified / id_failed event posted at all.
    report = proctoring.compute_integrity_report(session.session_id, settings)
    assert report.id_check == ProctorEventType.ID_FAILED
    assert any(f.type == ProctorEventType.ID_FAILED for f in report.flags)


def test_unknown_session_raises(settings):
    with pytest.raises(proctoring.ProctoringError):
        proctoring.compute_integrity_report("sess-does-not-exist", settings)
