# ADR 0012 — rustls with the aws-lc-rs provider for the native uplink

Status: accepted (2026-12-08)

## Context
tokio-tungstenite 0.30 enables rustls without a crypto provider. rustls 0.23.48 deprecated `crypto::ring::default_provider` ("no support for post-quantum algorithms"). Its default is aws-lc-rs with `prefer-post-quantum`.

## Decision
Depend on `rustls 0.23.48` with `aws_lc_rs`, `prefer-post-quantum`, `std` and `tls12`, and install it as the process default at start-up. It builds with cmake and nasm, both present on the dev host. CI runners provide them or use prebuilt nasm.

## Consequences
Longer first build. `wss://` uplinks get hybrid post-quantum key exchange where the server supports it.
