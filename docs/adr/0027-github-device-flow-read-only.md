# ADR 0027: Read-only GitHub via the GitHub App device flow

Status: accepted (2026-12-09) · Milestone M9

## Decision
- Device flow (user types a code on github.com) instead of a web redirect, so a forged
  callback can never link a victim's GitHub account to another Jugaad user.
- Tokens (8 h access, rotating refresh) are encrypted with AES-256-GCM
  (`JUGAAD_SECRETS_KEY`), with owner/purpose bound as associated data. Expired tokens
  are refreshed; `bad_refresh_token`, 401s (revoked on github.com / App uninstalled)
  or unreadable ciphertext mark the connection `revoked` and delete the tokens.
  Disconnect calls `DELETE /applications/{client_id}/grant` and deletes local tokens,
  telling the user if GitHub did not confirm.
- Only GET requests to repository data the user granted the App. Imports skip
  secret-named files, secret-like content, binaries, vendored/generated paths and large
  files, cap at 300 files / 3 MB, and index 60-line windows (`path:Lx-Ly`) as one
  `repository` document with commit provenance. Evidence links point to
  `https://github.com/{repo}/blob/{commit}/{path}#L…`. Imported content is untrusted
  prompt data and is never executed.
- Mock mode serves a synthetic repo from `fixtures/github/` with no network.

## Not verified
The App's permission UI page was unreachable (404) when checked; operators must
configure read-only Contents + Metadata themselves. Real GitHub was never called.
