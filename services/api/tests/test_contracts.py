from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.contracts.audio_frame import (
    HEADER_SIZE,
    AudioFrame,
    FrameError,
    decode_frame,
    encode_frame,
)
from app.contracts.common import AudioSource
from app.contracts.events import CLIENT_PAYLOADS, ClientEventAdapter, ServerEventAdapter

CONTRACTS = Path(__file__).resolve().parents[3] / "packages" / "contracts"
EVENTS = json.loads((CONTRACTS / "fixtures" / "events.v1.json").read_text())
VECTORS = json.loads((CONTRACTS / "fixtures" / "audio-frame-vectors.json").read_text())


def _strip_name(case: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in case.items() if k != "name"}


@pytest.mark.parametrize("case", EVENTS["client_valid"], ids=lambda c: c["type"])
def test_client_valid(case: dict[str, Any]) -> None:
    ClientEventAdapter.validate_python(case)


@pytest.mark.parametrize("case", EVENTS["client_invalid"], ids=lambda c: c["name"])
def test_client_invalid(case: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ClientEventAdapter.validate_python(_strip_name(case))


@pytest.mark.parametrize("case", EVENTS["server_valid"], ids=lambda c: c["type"])
def test_server_valid(case: dict[str, Any]) -> None:
    ServerEventAdapter.validate_python(case)


@pytest.mark.parametrize("case", EVENTS["server_invalid"], ids=lambda c: c["name"])
def test_server_invalid(case: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ServerEventAdapter.validate_python(_strip_name(case))


def test_every_client_type_has_a_valid_fixture() -> None:
    assert {c["type"] for c in EVENTS["client_valid"]} == set(CLIENT_PAYLOADS)


def test_audio_vectors_roundtrip() -> None:
    assert VECTORS["header_size"] == HEADER_SIZE == 24
    for case in VECTORS["valid"]:
        frame = decode_frame(bytes.fromhex(case["frame_hex"]))
        assert frame.source.value == case["source"]
        assert frame.sequence == case["sequence"]
        assert frame.timestamp_us == case["timestamp_us"]
        assert frame.flags == case["flags"]
        assert frame.payload.hex() == case["payload_hex"]
        assert encode_frame(frame).hex() == case["frame_hex"]
    for case in VECTORS["invalid"]:
        with pytest.raises(FrameError):
            decode_frame(bytes.fromhex(case["frame_hex"]))


def test_frame_rejects_oversize_and_simulated() -> None:
    with pytest.raises(FrameError):
        encode_frame(AudioFrame(AudioSource.MIC, 0, 0, b"\0" * 8194))
    with pytest.raises(FrameError):
        encode_frame(AudioFrame(AudioSource.SIMULATED, 0, 0, b""))


def test_exported_contracts_are_current() -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "export_contracts.py"
    result = subprocess.run(  # noqa: S603 — fixed local script
        [sys.executable, str(script), "--check"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
