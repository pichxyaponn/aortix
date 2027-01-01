# Deployment & Security

Run `aortix` behind a TLS-terminating reverse proxy (Caddy, Nginx, Envoy, or Cloudflare).

```text
Internet (HTTPS / HTTP/2 / HTTP/3)
  -> Reverse Proxy (TLS termination, edge rate limits)
     -> aortix (127.0.0.1:8080 — HTTP/1.1, keep-alive, SSE, graceful SIGTERM)
```

> **Why external TLS:** Blood's `pkg/tls` and `std.crypto` are unaudited pre-alpha. Offloading TLS keeps `aortix` zero-dep and production-safe.

## Docker (multi-stage, non-root, graceful `SIGTERM`)

[`template/Dockerfile`](https://github.com/pichxyaponn/aortix/blob/main/template/Dockerfile) builds a portable `--opt 3 --lto thin` binary on `debian:trixie-slim` (SHA-256 verified Blood `0.0.30`, `clang-19`/`lld-19`, `--frozen` tests) and ships a non-root `debian:trixie-slim` runtime with `STOPSIGNAL SIGTERM`:

```sh
cd template
docker build -t my-aortix-app .
docker run --rm -p 8080:8080 my-aortix-app
```

- Always use exec-form `ENTRYPOINT` (`["/usr/local/bin/my_app"]`) so PID 1 receives `SIGTERM` directly and drains in-flight requests + SSE streams cleanly within `shutdown_timeout_sec`.
- Set `AppConfig.shutdown_timeout_sec` slightly below your orchestrator's `stop_grace_period` / Kubernetes `terminationGracePeriodSeconds`.

## Nginx config for SSE & WebSockets

`aortix` sends `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no` automatically for SSE, and proxies cleanly behind TLS-terminating `wss://` upstreams:

```nginx
location /events {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_read_timeout 3600s;
}

location /ws/ {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "Upgrade";
    proxy_read_timeout 3600s;
}
```

## `AppConfig` limits

| Field | Default | Guards against |
|---|---|---|
| `max_body_bytes` | `65536` (64 KiB) | Large request bodies (`413`) |
| `max_read_buf` | `131072` (128 KiB) | Oversized headers (`431`) / payloads |
| `max_write_buf` | `262144` (256 KiB) | Pipelined write backpressure |
| `max_sse_write_buf` | `262144` (256 KiB) | Slow SSE consumers (evicted) |
| `max_static_file_bytes` | `16777216` (16 MiB) | Oversized static files (`413`) |
| `max_connections` | `4096` | FD exhaustion |
| `idle_timeout_sec` | `60` | Idle keep-alive sockets |
| `header_timeout_sec` | `10` | Slowloris partial requests (`408`) |
| `shutdown_timeout_sec` | `5` | `SIGINT`/`SIGTERM` drain budget |
| `sse_heartbeat_sec` | `15` | `: keepalive\n\n` interval |

## Security posture

- **HTTP/1.1 anti-smuggling:** Strict `tchar` + single `Host`, blocks `TE+CL`, duplicate `TE`, bare LF, and bad `chunk-ext`.
- **WebSocket hardening (`WsConfig`):** Bounded `max_frame_bytes` (64 KiB), `max_message_bytes` (256 KiB), `max_write_buf` (256 KiB), `max_rooms` (1024), `max_conns` (4096), `ping_interval_sec` (30s); enforces RFC 6455 masking, RSV=0, minimal length encoding, UTF-8, valid close codes, and `1001 Going Away` on `SIGTERM`.
- **Header, cookie & upload safety:** CRLF/NUL guards everywhere; RFC 6265bis case-insensitive `__Host-`/`__Secure-` checks; duplicate `Content-Type`/boundary/header rejection and `/` + `\` filename sanitization in `multipart/form-data`.
- **Static & DoS guards:** Single-open `ReadNonBlockNoFollow` symlink/FIFO containment, multi-range `200` fallback, raw-byte rightmost `X-Forwarded-For` IP extraction, bounded GCRA rate limiting (`429`), `O(n log n)` deep duplicate-key checks, and 64-issue `422` cap.
- **Supply chain:** Zero external deps, 40-char SHA-pinned CI actions, **Blood Scan Grade A** (`Gate: Clear`).

Vulnerability reporting: [`SECURITY.md`](https://github.com/pichxyaponn/aortix/blob/main/SECURITY.md).
