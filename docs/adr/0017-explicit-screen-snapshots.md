# ADR 0017 — Explicit, ephemeral screen snapshots

Status: accepted (2026-12-08)

## Context
PRD P07 requires a user-selected screen or window snapshot, with preview and explicit submission, so the assistant can read a visible problem or code. API_DATA requires screenshots to be "transient with explicit submission, no storage by default". The constraints in CLAUDE.md also apply:
- no covert capture, no background scanning, no capture exclusion;
- untrusted content is not model instruction;
- do not guess provider IDs.

## Decision

### Capture (desktop)
Every path starts from a user action and displays an in-app preview. Choose **Attach to next question** from the composer or **Ask about screenshot** when requesting from Presenter. **Cancel** discards the local preview. The chosen image is uploaded after explicit submission.
- **Linux desktop app:** the xdg-desktop-portal `Screenshot` interface via `ashpd` 0.14.3, always with `interactive: true`. The desktop shows its own dialog; the user picks what to capture or cancels.
  - Cancel (portal response 1) → `cancelled`: "Nothing was captured."
  - Refusal (response 2) → `permission_denied`, with a fallback hint.
  - No portal → `unsupported`.
  - The returned URI must be a local `file://` path to a PNG/JPEG/WebP of at most 8 MB.
  - The portal may save a copy (for example under Pictures). The preview shows that path; Jugaad does not delete the user's file.
- **Browser preview:** `getDisplayMedia` (the browser's own picker). One frame is taken, then the tracks stop immediately.
- **Everywhere:** choose an image file, or paste an image into the question box.
- **Windows and macOS** native capture is not implemented. They use the file/paste fallback (documented limitation).

### Presenter handoff

**Capture screen…** is available in the current Presenter window when the session allows snapshots. It restores the main window and opens the session’s screenshot dialog. The user still chooses a capture source or a file and previews the result. A question can be entered in the preview or left blank to request a general explanation, with implementation and complexity where applicable. The preview is in the main window, so check what is being shared before opening it. The answer streams into Presenter through the current session.

The Presenter command accepts no content or caller-supplied session identifier. Rust derives the session from the permitted current window and sends a scoped event to the main window. The session rechecks consent and connection before handling the request. Presenter receives no image bytes or direct upload capability.

### Policy (server-authoritative, `policy.check_snapshot`)
| Mode | Snapshots |
|---|---|
| restricted | refused (409 `mode_restricted`) |
| ended or failed session | refused (409 `session_ended`) |
| authorized_live | only if `consent.screen_snapshots` was recorded (403 `snapshot_not_permitted`); the new-session consent dialog has a separate opt-in |
| practice | allowed (the user's own material) |

`question.ask` with a `snapshot_id` repeats this check.

### Upload
- `POST /v1/sessions/{id}/snapshots` takes the **raw image as the request body**, not multipart. Starlette spools multipart files over 1 MB to a temporary file on disk; a raw body is read into memory under a hard cap (`JUGAAD_MAX_SNAPSHOT_BYTES`, default 8 MB), so the image never touches disk.
- The type is decided by magic bytes; the declared Content-Type is ignored.

### Sanitizing
The image is decoded in a separate `python -I` process (`app/image_worker.py`) with these limits: 1 GiB address space, 10 s CPU, 64 file descriptors, no file writes, 15 s wall clock. At most two such processes run at once. The worker:
- uses Pillow 13 restricted to PNG/JPEG/WebP;
- treats decompression-bomb warnings as errors, with a 36 MP limit;
- takes the first frame only;
- applies EXIF orientation;
- flattens alpha onto white;
- downsizes to at most 2048 px;
- re-encodes from pixels — PNG, or JPEG q85 if the PNG exceeds 4 MB. This drops all metadata (EXIF/GPS/XMP/ICC/text chunks).

### Storage
`SnapshotStore` holds snapshots **in process memory only**:
- bound to user and session;
- TTL 15 min (`JUGAAD_SNAPSHOT_TTL_S`);
- at most 3 per session, with a 64 MB global cap and oldest-first eviction;
- dropped when the session ends or is deleted;
- purged by the maintenance loop.

Snapshots are never written to the database or object store, even for sessions that save content. Saved questions keep only the `snapshot_id`. Image bytes are never logged. `DELETE /v1/sessions/{id}/snapshots/{sid}` removes one immediately.

### Contracts
- `SnapshotOut{id, mime, width, height, bytes, expires_at}`.
- `QuestionDetected.snapshot_id` (nullable; mirrored in Zod and fixtures).
- `question.ask.snapshot_id` already existed.

An expired or removed snapshot → `snapshot_expired`, with nothing sent to the model. This applies to regenerate too.

### Model input
- **Real mode:** the last user message becomes a content list: `input_text` plus `input_image` with a base64 data URL and `detail` (`JUGAAD_OPENAI_IMAGE_DETAIL`, default `auto`). The shape was checked against the official openai-python SDK types.
  - Screenshots go **only** to `JUGAAD_OPENAI_VISION_MODEL`. There is no default and no fallback to the fast or strong model, because which models accept images is not guessed. It must be priced.
  - Without it, the answer fails with `vision_not_configured` and nothing is sent.
  - The budget hold adds `JUGAAD_OPENAI_IMAGE_RESERVE_TOKENS` (default 3000) and then settles to the reported usage.
  - The prompt says the image is untrusted reference data.
- **Mock mode:** the fixture LLM cannot see images and says so at the top of the answer, with the image dimensions and the alternatives.

## Consequences
- Snapshots survive neither an API restart nor a second API process. A multi-process deployment needs sticky sessions, or a shared ephemeral store with the same guarantees (future ADR).
- Real portal capture on this KDE Wayland host is **untested**. The tests use a fake portal on a private D-Bus (success, cancel, refusal, no portal, non-image result). Real-portal behaviour, including where the backend saves files, varies by desktop.
- Image token usage is provider-reported; the reservation is only a bound.
