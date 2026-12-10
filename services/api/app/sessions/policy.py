"""Server-side mode and consent policy (the client mirrors it, but this is authoritative).

* practice: AI interviewer/coach; mic capture after explicit capture consent.
* authorized_live: requires attestation that the organizer permits AI AND that
  participants consent to capture; mic and system audio only as consented.
  Presenter privacy requires a separate attestation.
* restricted: preparation-only — no capture, no realtime connection, no answers.
* practice + flow "mock_interview": the realtime connection is only for dictating the
  candidate's own answers (mic); no simulated script, no suggested answers, no snapshots.

A user attestation is not independent verification; the UI says so.
"""

from __future__ import annotations

from app.contracts.api import ConsentRequest
from app.contracts.common import (
    CONSENT_VERSION,
    AudioSource,
    ProviderMode,
    SessionMode,
    SessionStatus,
)
from app.errors import ApiError
from app.storage.models import SessionRecord

CAPTURE_SOURCES = frozenset({AudioSource.MIC, AudioSource.SYSTEM})
ACTIVE_STATUSES = frozenset(
    {SessionStatus.RUNNING, SessionStatus.PAUSED, SessionStatus.RECONNECTING}
)
ASK_STATUSES = frozenset(
    {SessionStatus.READY, SessionStatus.RUNNING, SessionStatus.PAUSED, SessionStatus.RECONNECTING}
)


def mode_sources(mode: SessionMode, provider_mode: ProviderMode) -> set[AudioSource]:
    if mode == SessionMode.RESTRICTED:
        return set()
    sources = {AudioSource.MIC}
    if mode == SessionMode.AUTHORIZED_LIVE:
        sources.add(AudioSource.SYSTEM)
    if provider_mode == ProviderMode.MOCK:
        sources.add(AudioSource.SIMULATED)
    return sources


def validate_consent(record: SessionRecord, req: ConsentRequest) -> None:
    if record.mode == SessionMode.RESTRICTED:
        raise ApiError(
            409,
            "mode_restricted",
            "Restricted assessments are preparation-only: no capture or live assistance.",
        )
    if record.status in (SessionStatus.ENDED, SessionStatus.FAILED):
        raise ApiError(409, "session_ended", "This session has ended.")
    if req.consent_version != CONSENT_VERSION:
        raise ApiError(409, "consent_outdated", "Consent text changed; please review it again.")
    if record.mode == SessionMode.AUTHORIZED_LIVE and not (
        req.organizer_permits_ai and req.participants_consent
    ):
        raise ApiError(
            403,
            "consent_required",
            "Live assistance needs confirmation that the organizer permits AI and that all "
            "participants consent to capture.",
        )
    if req.presenter_privacy and record.mode != SessionMode.AUTHORIZED_LIVE:
        raise ApiError(
            403,
            "presenter_privacy_not_allowed",
            "Presenter privacy is available only for authorized live sessions.",
        )
    bad = [s for s in req.sources if s not in CAPTURE_SOURCES]
    if bad:
        raise ApiError(422, "invalid_source", "Only mic and system audio need capture consent.")
    if AudioSource.SYSTEM in req.sources and record.mode != SessionMode.AUTHORIZED_LIVE:
        raise ApiError(
            403, "source_not_allowed", "System audio is only for authorized live sessions."
        )


def check_start(
    record: SessionRecord, sources: list[AudioSource], provider_mode: ProviderMode
) -> None:
    if record.mode == SessionMode.RESTRICTED:
        raise ApiError(409, "mode_restricted", "Restricted sessions are preparation-only.")
    if record.status not in (SessionStatus.READY, SessionStatus.CREATED):
        raise ApiError(409, "invalid_state", f"Cannot start from state {record.status.value}.")
    if record.status == SessionStatus.CREATED:
        raise ApiError(403, "consent_required", "Record consent before starting this session.")
    allowed = mode_sources(record.mode, provider_mode)
    if record.flow == "mock_interview":
        allowed = {AudioSource.MIC}
    for s in sources:
        if s not in allowed:
            raise ApiError(403, "source_not_allowed", f"Source {s.value} is not allowed here.")
        if s in CAPTURE_SOURCES and (record.consent is None or s not in record.consent.sources):
            raise ApiError(403, "consent_required", f"No capture consent for {s.value}.")


def _no_coaching_in_mock_interview(record: SessionRecord) -> None:
    if record.flow == "mock_interview":
        raise ApiError(
            409,
            "mock_interview_no_coaching",
            "Mock interviews review your own answers; suggested answers are turned off.",
        )


def check_ask(record: SessionRecord) -> None:
    if record.mode == SessionMode.RESTRICTED:
        raise ApiError(409, "mode_restricted", "Restricted sessions are preparation-only.")
    _no_coaching_in_mock_interview(record)
    if record.status not in ASK_STATUSES:
        raise ApiError(409, "invalid_state", f"Cannot ask in state {record.status.value}.")


def check_snapshot(record: SessionRecord) -> None:
    """Explicit screen snapshots: never in restricted mode; in authorized live only when
    the consent record allows them. Practice sessions are the user's own material."""
    if record.mode == SessionMode.RESTRICTED:
        raise ApiError(409, "mode_restricted", "Restricted sessions are preparation-only.")
    _no_coaching_in_mock_interview(record)
    if record.status in (SessionStatus.ENDED, SessionStatus.FAILED):
        raise ApiError(409, "session_ended", "This session has ended.")
    if record.mode == SessionMode.AUTHORIZED_LIVE and (
        record.consent is None or not record.consent.screen_snapshots
    ):
        raise ApiError(
            403,
            "snapshot_not_permitted",
            "Screen snapshots were not included in this session's consent.",
        )
