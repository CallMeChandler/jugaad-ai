"""Logs never carry content or secrets (QA_SECURITY observability policy, blocker 2)."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from app.observability import _redact
from tests.conftest import ALICE, create_session


def test_redaction_keeps_counts_and_ids_only() -> None:
    out = _redact(
        {
            "text": "my salary is 10",
            "api_key": "sk-x",
            "prompt": "p",
            "document": "d",
            "authorization": "Bearer t",
            "document_count": 3,
            "user_id": "u-1",
            "latency_ms": 12,
            "nested": {"text": "hidden"},
        }
    )
    assert out == {
        "text": "[redacted]",
        "api_key": "[redacted]",
        "prompt": "[redacted]",
        "document": "[redacted]",
        "authorization": "[redacted]",
        "document_count": 3,
        "user_id": "u-1",
        "latency_ms": 12,
        "nested": "dict",
    }


def test_content_never_reaches_logs_end_to_end(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    phrase = "zebra-quartz-canary-7731"
    caplog.set_level(logging.DEBUG, logger="jugaad")
    s = create_session(client, ALICE, save_content=True)
    client.post(
        "/v1/documents",
        files={"file": ("notes.md", f"# Notes\n\n{phrase} project\n".encode(), "text/markdown")},
        data={"doc_type": "notes"},
        headers=ALICE,
    )
    with client.websocket_connect(
        client.post(f"/v1/sessions/{s['id']}/connect", headers=ALICE).json()["ws_path"],
        headers={"origin": "http://127.0.0.1:1420"},
    ):
        pass
    client.get("/v1/me/export", headers=ALICE)
    client.request("DELETE", "/v1/me", json={"confirm": "DELETE"}, headers=ALICE)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "account_deleted" in logged and "document_ingested" in logged
    assert phrase not in logged
    assert "mock-local-dev" not in logged  # bearer tokens are never logged
