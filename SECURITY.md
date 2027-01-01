# Security Policy

## Supported Versions

| Version | Blood Toolchain | Supported |
|---|---|---|
| `0.6.x` | `0.0.30` | Yes |
| `0.5.3` | `0.0.30` | Yes |
| `0.5.2` | `0.0.29` | Yes |
| `0.5.0–0.5.1` | `0.0.28` | Yes |
| `0.4.x` | `0.0.28` | Yes |
| `0.3.x` | `0.0.26` | Yes |
| `< 0.3.0` | `<= 0.0.26` | No |

## Reporting a Vulnerability

Please report security issues privately through GitHub Security Advisories instead of opening a public issue:

- **Private report:** https://github.com/pichxyaponn/aortix/security/advisories/new

Include a minimal reproducer (raw HTTP/1.1 bytes, request payload, or `blood test` snippet), the commit/tag tested, and the expected vs. observed behavior. Reports are acknowledged within 72 hours.

## Scope & Caveats

- `aortix` targets **pre-alpha Blood (`0.0.30`)** and is an HTTP/1.1 server framework without built-in TLS termination. Run behind a hardened TLS/reverse proxy for internet-facing deployments.
- In-scope security areas include HTTP/1.1 request/response smuggling & framing (`Content-Length`, `Transfer-Encoding: chunked`, header parsing), SSE field/CRLF/NUL injection & replay/backpressure exhaustion, RFC 6455 WebSocket handshake/frame validation & room/buffer exhaustion (`ws.blood`), path traversal & Range (`206`/`416`) handling in `.static_dir`, RFC 7578 multipart parsing & filename sanitization, RFC 6265bis cookie invariants, GCRA rate limiting & `X-Forwarded-For` IP extraction, `@derive(ToSchema)` & schema `422` validation bypasses, Scalar `/docs` XSS / header injection, and resource exhaustion / denial-of-service paths.
