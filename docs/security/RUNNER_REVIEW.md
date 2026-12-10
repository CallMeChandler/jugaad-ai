# Code runner isolation review (self-review, NOT an independent review)

Date: 2026-12-09 · Reviewer: the implementing agent · Status: **local/test only**

This is the author's own threat review of `services/runner`. QA_SECURITY requires a
review before untrusted execution; an author review does not satisfy that for
production. Production stays refused by configuration until an independent reviewer
signs off on a production-grade boundary.

## Threat model
Attacker: a signed-in user submitting arbitrary Python/JS/C++/Java. Goals: read other
users' data or host files, reach the network/metadata endpoints, escalate, persist,
exhaust host resources, or attack the API through crafted results.

## Controls and evidence (all verified by the self-test on this host, 16/16 pass)
| Risk | Control | Test |
|---|---|---|
| Network / DNS | `--unshare-all` (new netns, no interfaces) | `network_denied`, `dns_denied` |
| Host files | only `/usr` (ro), selected `/etc` files, tmpfs `/tmp`, `/job` | `host_home_hidden`, `host_accounts_hidden` |
| Privilege | uid 65534, `--disable-userns`, `--new-session`, seccomp denies ptrace/mount/bpf/unshare/setns/io_uring/keyctl/… | `unprivileged_uid`, `ptrace_denied`, `namespaces_denied`, `pid_namespace` |
| Persistence / tampering | `/usr` and `/job` read-only for runs; per-job dir deleted | `usr_read_only`, `job_read_only` |
| Secrets in env | `--clearenv` | `environment_cleared` |
| Resource exhaustion | systemd scope MemoryMax/MemorySwapMax=0/TasksMax/CPUQuota, rlimits, wall timeout, 64 KB output cap (drained) | `memory_limited`, `tasks_limited`, `wall_time_limited`, `output_limited`, regression test for output floods |
| API attack via results | results size-capped, schema-validated by Pydantic, rendered as text | API tests |
| Socket access | socket dir 0700, socket 0600, one JSON line ≤ 256 KB, 10 s read timeout | runner socket test |

## Residual risks (why this is not production-ready)
- Shared host kernel: a kernel exploit escapes bubblewrap. Needs a microVM (e.g.
  Firecracker/gVisor-class) or a managed sandbox service for hostile multi-tenancy.
- Seccomp is a deny-list (x86_64 only), not an allow-list.
- Runs as the API host's user account; systemd user scopes depend on a user session bus.
- Timing side channels and CPU contention between concurrent jobs are not addressed.
- Toolchains (`g++`, `node`, `java`) are the host's; their CVEs are in scope.

## Decision
Allowed only with `JUGAAD_ENVIRONMENT=local|test`. Revisit with an independent review
and a microVM boundary before any staging/production use.
