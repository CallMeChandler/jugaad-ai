# ADR 0006 — Direct multipart upload in local mode (presigned object storage later)

Status: accepted (2026-12-08)

## Context
API_DATA.md describes presigned uploads to object storage. Local mode has no object store.

## Decision
- `POST /v1/documents` accepts multipart, capped at 20 MB. The type is sniffed by magic bytes plus extension; archives, macros, executables and encrypted PDFs are rejected.
- Bytes go to a `MemoryObjectStore` behind an interface.
- Parsing runs in a separate `python -I` subprocess with rlimits (512 MB address space, 15 s CPU, 64 fds, no file writes) and a 20 s wall-clock kill.
- Presigned S3/MinIO uploads replace this path when an object store is configured (M5/M10).

## Consequences
The API process handles upload bytes in local mode. The size cap limits the cost.
