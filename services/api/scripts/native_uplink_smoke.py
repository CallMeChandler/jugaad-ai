"""Hardware smoke: real microphone → Rust capture engine → realtime uplink → backend.

  uv run python scripts/native_uplink_smoke.py PROBE_BINARY [DEVICE_ID|default] [SECONDS]

Requires the API running locally in mock mode and the probe built with
`cargo build --example capture_probe` in apps/desktop/src-tauri. Mock STT never
transcribes: it reports duration and peak level, which proves real audio arrived.
Nothing is stored (memory storage, save_content off). The probe pauses midway, so
the device is released and reopened, and the server must report a
client_discontinuity gap.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from typing import Any

import httpx
import websockets

BASE = "http://127.0.0.1:8000"
AUTH = {"Authorization": "Bearer mock-local-dev"}
ORIGIN = "http://127.0.0.1:1420"
CONSENT_VERSION = "2026-12-08.1"


def envelope(session_id: str, seq: int, type_: str, payload: dict[str, Any]) -> str:
    return json.dumps(
        {
            "v": 1,
            "type": type_,
            "event_id": str(uuid.uuid4()),
            "session_id": session_id,
            "seq": seq,
            "payload": payload,
        }
    )


async def main(probe: str, device: str, seconds: int) -> int:
    async with httpx.AsyncClient(base_url=BASE, headers=AUTH, timeout=10) as http:
        s = (await http.post("/v1/sessions", json={"mode": "practice", "role": "Probe"})).json()
        sid = s["id"]
        r = await http.post(
            f"/v1/sessions/{sid}/consent",
            json={"consent_version": CONSENT_VERSION, "sources": ["mic"]},
        )
        r.raise_for_status()
        control = (await http.post(f"/v1/sessions/{sid}/connect")).json()
        ws_url = BASE.replace("http", "ws", 1) + control["ws_path"]
        events: list[dict[str, Any]] = []
        async with websockets.connect(ws_url, origin=ORIGIN) as ws:  # type: ignore[arg-type]
            await ws.send(envelope(sid, 1, "session.auth", {"ticket": control["ticket"]}))
            await ws.send(envelope(sid, 2, "session.start", {"sources": ["mic"]}))
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                if m["type"] == "session.state" and m["payload"]["status"] == "running":
                    break
            uplink = (await http.post(f"/v1/sessions/{sid}/connect")).json()
            env = {**os.environ, "JUGAAD_PROBE_TICKET": uplink["ticket"]}
            proc = await asyncio.create_subprocess_exec(
                probe,
                "uplink",
                ws_url,
                sid,
                device,
                str(seconds),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            async def collect() -> None:
                while True:
                    m = json.loads(await ws.recv())
                    events.append(m)

            reader = asyncio.create_task(collect())
            out, err = await asyncio.wait_for(proc.communicate(), timeout=seconds + 20)
            # Let the server flush the last STT final.
            await ws.send(envelope(sid, 3, "session.stop", {}))
            await asyncio.sleep(1.5)
            reader.cancel()
        print(out.decode().strip())
        if proc.returncode != 0:
            print("probe failed:", err.decode()[-2000:], file=sys.stderr)
            return 1
        finals = [
            e["payload"]
            for e in events
            if e["type"] == "transcript.final" and e["payload"]["source"] == "mic"
        ]
        gaps = [e["payload"] for e in events if e["type"] == "audio.gap"]
        usage = (await http.get("/v1/usage")).json()["quota"]
        print(
            json.dumps(
                {
                    "mic_finals": [f["text"] for f in finals],
                    "gaps": gaps,
                    "practice_seconds_used_total": usage["practice_seconds_used"],
                },
                indent=2,
            )
        )
        ok = bool(finals) and all(
            f["text"].startswith("[mock STT — no transcription]") for f in finals
        )
        ok = ok and any(g["reason"] == "client_discontinuity" for g in gaps)
        print("NATIVE UPLINK SMOKE:", "PASSED" if ok else "FAILED")
        return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(
        asyncio.run(
            main(
                sys.argv[1],
                sys.argv[2] if len(sys.argv) > 2 else "default",
                int(sys.argv[3]) if len(sys.argv) > 3 else 6,
            )
        )
    )
