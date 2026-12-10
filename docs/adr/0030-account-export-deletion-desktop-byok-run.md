# ADR 0030: Account export/deletion, desktop keyring BYOK and the Run-code UI

Status: accepted (2026-12-09) · Milestone M11 (closes M9/M10 desktop carry-over)

## Decision

**Account export** — `GET /v1/me/export` returns one JSON file (`jugaad-account-export`,
version 1): profile and preferences, quota, every session with its retained content
(segments, questions, answers, review), every document with its extracted text,
code-run records (hash and result only; code is never stored), GitHub connection
status, and subscription status. It never includes tokens, keys or ciphertext.
`Cache-Control: no-store`; 5 exports per user per hour.

**Account deletion** — `DELETE /v1/me` with the typed body `{"confirm": "DELETE"}`:
1. Refused (409 `subscription_active`) while a paid subscription renews; the user
   cancels first, so deletion never orphans a live charge.
2. GitHub grant revoked on GitHub (best effort, result reported), tokens deleted.
3. Live runtimes, snapshots and practice state for the user's sessions are discarded
   (provider streams cancelled, BYOK keys dropped) before any row is removed.
4. One transaction: queue `deletion_jobs` for every stored upload, then delete the
   `users` row. Every user-owned table references `users.id ON DELETE CASCADE`.
5. Kept on purpose and listed in the response: provider event IDs in
   `billing_events` (no content, needed for reconciliation), invoices at the payment
   provider, content-free logs/metrics until they expire.

The next authenticated request creates a fresh, empty account for the same identity.
A repository test asserts, on Postgres, that no table with a `user_id` column (except
`billing_events` and `deletion_jobs`) still has rows for the deleted user.

**Desktop BYOK** — keys are stored only in the OS credential store through the
`keyring` crate 4.2 (`v1` feature: Keychain, Credential Manager, Secret Service via
zbus). Four Tauri commands, each with its own permission: status, save, read,
delete; only the fixed accounts `byok:openai` / `byok:anthropic` under service
`ai.jugaad.desktop` are reachable, and keys are shape-checked (20–300 printable
characters, the server's limit). The webview reads a key only when the user clicks
"Use my … key" in a session and sends it once to `PUT /v1/sessions/{id}/byok`.
Without a keyring the UI says so; there is no file fallback. The crate requires Rust
1.88, so the desktop `rust-version` moved from 1.85 to 1.88.

**Run code UI** — code blocks in *finished* answers inside a session show "Run…",
which opens a dialog with the code editable, optional stdin/expected output and the
runner's capability state. Nothing runs until the user presses Run; the run carries
the session ID so restricted sessions are refused server-side. Output is shown as
plain text, never rendered.

## Alternatives rejected
- Soft-delete with a tombstone row: keeps the identity-to-content link and makes
  "deleted" depend on every query filtering `deleted_at`.
- Reading the BYOK key in Rust and calling the API from Rust: avoids exposing the key
  to the webview but needs a second HTTP client and auth path in Rust; the webview
  already has a strict CSP and no remote content, and any script able to call the
  key-read command could equally call the attach command.
- A file-based key store when no keyring exists: contradicts PRD P17 ("OS keyring").

## Consequences
- Deleting and re-creating an account resets usage counters (abuse vector; mitigated
  only by the identity provider). Documented as a limitation.
- A request already in flight when the account is deleted can fail with a 5xx (its
  user row vanished); the next request starts clean.
