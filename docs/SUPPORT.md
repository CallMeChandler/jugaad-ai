# Support procedure

Covers the alpha and any later hosted release. A support address, an owner and response times must be set before launch. These are open items in `docs/RELEASE_READINESS.md`. The public page is `apps/web/src/app/support/page.tsx`.

## Principles

- **Never ask for secrets.** Never ask a user for passwords, API keys, tokens or card details, and if one arrives, don't repeat it back. If a user sends a key anyway, tell them to revoke it, then delete the message.
- **No content access.** Support cannot see transcripts, documents or answers. Logs don't contain them. Ask the user to export the session and share only what they choose.
- **Identify problems by request ID.** Clients show a request ID with server errors, and logs carry it (`docs/OBSERVABILITY.md`).

## Self-service (point users here first)

| Need | Where |
|---|---|
| Download all data | Web: Account & privacy → Download all my data. Desktop: Settings → Your data |
| Delete account | Same places. The user types `DELETE` to confirm. A paid plan must be cancelled first. |
| Delete one session or document | History / Knowledge |
| Disconnect GitHub | Web: Integrations. Desktop: Settings → GitHub |
| Cancel or change plan | Web: Plan & usage, through the payment provider's portal |
| Remove a saved personal API key | Desktop: Settings → AI providers. The key lives only in the OS keyring. |

## Common issues

| Symptom | Check |
|---|---|
| "Microphone permission denied" | OS privacy settings (Windows/macOS). The app never bypasses a denied permission. |
| No system-audio sources | Supported only on Linux (PulseAudio/PipeWire monitors). Windows/macOS are untested. |
| "Code runs are unavailable" | The runner is disabled on hosted servers until its security review completes. This is expected. |
| "Not signed in" on web | Hosted sign-in (OIDC) isn't configured in alpha builds. |
| `subscription_active` when deleting an account | Cancel in Plan & usage, then retry. |
| Quota warnings at 80% / 100% | Shown in Plan & usage and Settings. Counters reset each period. |
| GitHub "access was revoked" | The user or an organisation revoked the grant on GitHub. Reconnect. |

## Escalation

Escalate any report that suggests a SEV1 under `docs/INCIDENT_RESPONSE.md`:
- seeing another user's data;
- capture that won't stop;
- unexpected charges;
- an exposed key.

Escalate it immediately. Don't troubleshoot it first.

## Data requests

- **Access:** the user downloads their export themselves.
- **Deletion:** the user deletes the account themselves. If they can't sign in, verify identity through the identity provider, never through information sent by email. Then an operator runs the same deletion path, which audits as `account_deleted` in the logs.
- Record the date of each request and of its completion. Deadlines per market need counsel's confirmation.
