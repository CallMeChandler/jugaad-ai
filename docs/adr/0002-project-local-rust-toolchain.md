# ADR 0002 — Project-local Rust toolchain for development on this machine

Status: accepted (2026-12-08)

## Context
The development host had no Rust toolchain. The project rules forbid sudo and unexpected global changes.

## Decision
Install rustup into `.toolchain/` (gitignored) with `--no-modify-path`, and use it through `source scripts/toolchain-env.sh`. Nothing is written to shell rc files or `~/.cargo`. Removing `.toolchain/` undoes the install. CI and other developers use their normal rustup install. The repository does not depend on this location.

## Consequences
About 650 MB in the working tree (ignored). Commands must source the env script first.
