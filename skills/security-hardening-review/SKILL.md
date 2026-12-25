---
name: security-hardening-review
description: Audits local services, web apps, MCP servers, plugins, and CLIs against a 5-layer defense-in-depth checklist covering network perimeters, OS isolation, agentic principal boundaries, SSRF/secret hygiene, and parser/supply-chain safety. Use when reviewing code for security, designing trust boundaries, or preparing a release.
---

# Security Hardening Review (5-Layer Audit)

Audit every trust boundary assuming adjacent layers can fail. Report findings with exact file/line references, exploit paths, and fail-closed fixes.

## Layer 1 — Network & HTTP Perimeter
- Default listeners to `127.0.0.1` / `[::1]`; fail closed on non-loopback binds without an explicit IP allowlist or constant-time auth token.
- Enforce `Host` allowlist (`403`) against DNS rebinding and same-origin `Origin` validation (`403`) on state-changing/loopback endpoints.
- Pre-body auth & role checks before allocating large bodies; cap headers (`431`), body sizes (`413`), timeouts, concurrency (`503`), and per-IP rate limits (`429` + `Retry-After`).
- Set `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, strict CSP, and `HttpOnly; SameSite=Strict` cookies; store only SHA-256 hashes of 256-bit CSPRNG tokens in `0600` files with lockout.
- Prefer VPN / Tailscale `serve` (never `funnel` for private services) and key-only SSH with pinned `known_hosts`.

## Layer 2 — OS & Process Isolation
- Run services as a dedicated unprivileged user with systemd hardening (`NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes`, `UMask=0077`) or rootless containers.
- Block symlink attacks: never root-write or `chown` inside user-writable dirs; use `fchown`, `0600` at create, `O_NOFOLLOW`, and `fstat`/`lstat` inode checks.
- Spawn subprocesses with `env_clear()` + minimal allowlist so parent secrets never leak; gate physical sensors behind root-owned (`0755`) fail-closed controls.

## Layer 3 — Agentic & Principal Boundaries
- Enforce tool/action authorization in a single deterministic code registry keyed by caller principal—never rely on prompts or hidden descriptions.
- Keep explicit `Never` vs `Confirm` tiers and default-deny allowlists; strip model-supplied bypass flags recursively after normalizing out Unicode format/zero-width/BiDi chars; sanitize untrusted metadata and disable QA/debug endpoints in release builds.

## Layer 4 — Outbound SSRF & Secret Hygiene
- Expand `${ENV_VAR}` secrets only in local trusted config; bind `Authorization` strictly to `(scheme, host, port)`.
- Block redirects or validate every hop (`<= 3`); check IPv6 `is_loopback()` / `is_unspecified()` **before** `to_ipv4*`, and block private, link-local, IMDS, and multicast ranges.
- Create secret files `0600`, compare tokens in constant time, enforce one-time reveal + verified rotation + unpair-all lock on backup keys, redact tokens/`?key=` from logs/errors, and strip EXIF/GPS from uploads.

## Layer 5 — Parsers, Filesystem & Supply Chain
- Under `panic = "abort"`, never byte-slice untrusted UTF-8 without `is_char_boundary`/`.get(..)`; avoid `O(N^2)` scans; check image dimensions and archive uncompressed sizes before decode/extract.
- Verify `canonicalize()` containment against `../` and escaping symlinks; spawn subprocesses via argv arrays only (reject `\r`, `\n`, `\0`).
- Build `--locked`, pin external binary SHA-256 hashes, audit third-party skills/MCP servers as code, and run automated leak scans before public pushes.
