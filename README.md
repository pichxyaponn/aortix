# aortix

**Declare one Blood struct and get automatic `422` validation, OpenAPI 3.1 (`/openapi.json`), and interactive Scalar docs (`/docs`).** `aortix` is a zero-dependency HTTP/1.1 web framework for [Blood](https://blood-lang.org) (`0.0.30`) — **1 dependency, 0 `Grant` blocks**, with zero-allocation hot paths, native SSE, and RFC 6455 WebSockets.

[Docs Site](https://pichxyaponn.github.io/aortix/) · [Getting Started](docs/getting-started.md) · [Starter Template](template/) · [Benchmarks](docs/benchmarks.md) · [`llms.txt`](llms.txt)

![aortix demo — one struct to automatic 422 validation, OpenAPI 3.1, and Scalar /docs](docs/assets/aortix-demo.gif)

## Quick start

```blood
namespace demo

@derive(std.Json, aortix.ToSchema)
@aortix.ToSchema(strict: true)
struct CreateTask {
    @aortix.ToSchema(min_len: 1, max_len: 120, example: "Ship v0.6")
    pub title: str
    @aortix.ToSchema(min: 1, max: 5)
    pub priority: i64 = 1i64
}

pub fn main() fails { std.sys.IoError, std.Malformed } {
    provide { std.sys.Host, aortix.HostHandler.None, aortix.AccessLogger.Stderr } {
        let app = aortix.App.new()
            .with_access_log()
            .with_openapi(aortix.OpenApiConfig { title: "Tasks API", version: "1.0.0", ..aortix.OpenApiConfig {} })
            .with_model(aortix.model<CreateTask>())
            .post("/tasks") { ctx =>
                match aortix.parse_json<CreateTask>(ctx.body_str()) {
                    .Ok(task) => aortix.json(task).with_status(201u16)
                    .Err(_) => aortix.bad_request("invalid json")
                }
            }
            .doc(
                aortix.RouteDoc.new("Create task")
                    .with_tag("tasks")
                    .with_body_ref<CreateTask>()
                    .with_response_ref<CreateTask>(201u16, "Created")
            )
        app.listen("127.0.0.1:8080")?
    }
}
```

Start the server, then open `http://127.0.0.1:8080/docs` for the interactive Scalar UI or test automatic `422` validation:

```sh
curl -i -X POST http://127.0.0.1:8080/tasks \
  -H 'Content-Type: application/json' \
  -d '{"title":"","priority":9,"extra":true}'
```

For a ready-to-run standalone app with REST, SSE, `Dockerfile`, and tests, copy [`template/`](template/) or read [Getting Started](docs/getting-started.md).

## Highlights

- **Single-source contracts (`@derive(aortix.ToSchema)`):** Derive JSON Schema Draft 2020-12 from Blood structs and unit enums to power automatic `422` validation (`path`, `query`, `header`, `cookie`, JSON `body`), AOT `/openapi.json`, and Scalar `/docs`.
- **Zero-dependency, 0 Grants:** Pure library package under `packages/aortix` — install with 1 `Dep` and zero transitive `Grant` blocks.
- **Zero-alloc hot paths:** `3.68M req/s` static (`pipe16_1w`), `184,757 req/s` real `/json`, `13.25 ms` cold start, `2.4 MB` RSS — enforced by `@budget(max_heap_allocs: 0)` and `spills=0` on arm64.
- **Native real-time & streaming:** RFC 9112 chunked pull streams, WHATWG SSE pub/sub (`SseHub` + `Last-Event-ID` replay), and pure-Blood RFC 6455 WebSockets (`WsHub` + rooms).
- **Production HTTP/1.1 defenses:** Anti-smuggling parser, scoped `.group(...)` hooks, AOT + dynamic gzip, GCRA `429` rate limiting, RFC 7578 multipart uploads, RFC 6265bis cookies, Range `206`/`416` static files, and graceful `SIGINT`/`SIGTERM`.
- **Microsecond in-memory tests:** Test routes, `422` schemas, CORS, gzip, and SSE replay inside `blood test` without opening sockets.

## Install

```sh
blood pkg add github:pichxyaponn/aortix@v0.6.0 --path packages/aortix --caps Clock,Fs,Net,Process,Scheduler,Stdio
```

Or inside a Blood workspace (`package.blood`):

```blood
Dep { name: "aortix", caps: [.Fs, .Net, .Clock, .Stdio, .Scheduler, .Process] }
```

**Using a coding agent (Claude Code / Codex / Antigravity)?** Install [`skills/aortix/SKILL.md`](skills/aortix/SKILL.md):

```sh
cp -R skills/aortix ~/.claude/skills/aortix
```

## Core API

Full guides live on the [Docs Site](https://pichxyaponn.github.io/aortix/): [Routing & Middleware](docs/routing-and-middleware.md) · [Validation & OpenAPI 3.1](docs/validation-and-openapi.md) · [Streaming, SSE & WebSockets](docs/streaming-and-sse.md) · [Host I/O & Testing](docs/host-io-and-testing.md) · [Deployment & Security](docs/deployment-and-security.md).

### Routing, plugins & static files

| Method | Purpose |
|---|---|
| `.static_text(path, body)` / `.static_json(path, body)` | Two-phase AOT pre-rendered `GET` route (zero heap allocs on hot path when no hooks/CORS are attached) |
| `.static_dir(prefix, root_dir)` | Serve a directory with `index.html`, MIME detection, `ETag`/`304`, Range `206`/`416`, and symlink/traversal blocking (`403`) |
| `.get` / `.post` / `.put` / `.patch` / `.delete` / `.options` | Register dynamic route handler `fn(Ctx<S>) -> Res` |
| `.route(method, path, handler)` | Register handler for an explicit `Method` |
| `.group(prefix) { move g => ... }` | Nest routes & scoped `.before`/`.after`/`.with_rate_limit` under a prefix (`:param` and `*` allowed) |
| `.plugin(setup_fn)` | Compose modular route/middleware groups (`(move App<S>) -> App<S>`) |
| `:param` and `*wildcard` | Dynamic path parameters (`ctx.param`, `param_or`, `param_u64`, `param_decoded`) |

Exact paths match in `O(1)` before dynamic segment patterns. `HEAD` automatically falls back to `GET` with a 0-byte body, and unmatched methods return `405 Method Not Allowed` with an `Allow` header.

### State, configuration, CORS & middleware

- **Typed state:** `App.with_state(move my_state)` exposes `ctx.state` inside every handler; pair `app.listen_mut(addr)?` with `app.into_state()` to reclaim owned state after shutdown.
- **Configuration (`AppConfig`):** Order-independent `.with_config(AppConfig { ... })` tunes `server_name`, `backlog`, `max_read_buf` (128 KiB), `max_write_buf` (256 KiB), `max_body_bytes` (64 KiB), `max_static_file_bytes` (16 MiB), `max_connections` (`4096`), `idle_timeout_sec` (`60`), `header_timeout_sec` (`10`, `408`), `shutdown_timeout_sec` (`5`), `sse_heartbeat_sec` (`15`), `max_sse_write_buf` (256 KiB), and `access_log` (`.with_access_log()`).
- **CORS, gzip & security headers:** `.with_cors(...)` (auto `OPTIONS` `204` + `Vary: Origin`), `.with_gzip()` / `.with_compression(...)` (AOT static/OpenAPI/Scalar + dynamic `CompressScratch`), `.with_security_headers()`, `.with_default_header(...)`, `.with_request_id(...)`, and `.on_error { ctx, err => ... }`.
- **Rate limiting & scoped hooks:** `.before`, `.after`, and `.with_rate_limit(RateLimitConfig { ... })` (GCRA `429` + `Retry-After` + `RateLimit-*`, shared across workers in `serve`) run globally at the root or scoped inside `.group(...)` without slowing static routes outside the group.
- **Request & response helpers:**
  - Request: `param`, `param_or`, `param_u64`, `param_decoded`, `query`, `query_or`, `query_u64`, `query_decoded`, `header`, `headers_all`, `cookie`, `bearer_token`, `basic_auth`, `client_ip(trusted_hops)`, `request_id`, `form`, `multipart(cfg)` (`safe_filename()`), `body_bytes`, `body_len`, `body_utf8`, `body_str`, `elapsed_ns`, `const_eq_str`, `parse_json<T>`, and `parse_json_validated<T>`.
  - Response: `text`, `html`, `json<T>`, `json_raw`, `raw_bytes`, `file`, `file_in`, `chunked`, `stream_with`, `sse_events`, `sse_stream_with`, `sse_subscribe`, `ws_upgrade`, `no_content` (`204`), `not_modified` (`304`), `redirect`, `bad_request`, `unauthorized`, `forbidden`, `not_found`, `too_many_requests`, `internal_error`; chain `.with_status`, `.with_header`, `.with_content_type`, `.with_set_cookie(Cookie)`, `.with_sse_publish`, `.with_max_chunks`.

### Validation, `@derive(aortix.ToSchema)` & OpenAPI 3.1

Derive schemas on structs and unit enums (`@derive(std.Json, aortix.ToSchema)`) or compose dynamically with `Schema.object()`. Register models with `.with_model(aortix.model<T>())` and attach `.doc(RouteDoc...)` using `.with_body_ref<T>()`, `.with_path_of<T>()`, `.with_query_of<T>()`, `.with_header_of<T>()`, `.with_cookie_of<T>()`, and `.with_response_ref<T>(...)`.

- Validates `path`, `query`, `header`, `cookie`, and JSON `body` (including chunked bodies) with deep `O(n log n)` duplicate-key rejection, Unicode code-point lengths, strict `email`/`uri`/`uuid` formats, and a 64-issue `422` cap.
- Compiles `/openapi.json` (`3.1.0`) and Scalar `/docs` once AOT in `App.compile()` as zero-alloc `StaticTemplate`s (opt out of runtime enforcement with `.with_params_doc_only()` / `.with_body_doc_only()`).

### Streaming, native SSE & RFC 6455 WebSockets

```blood
let hub = aortix.SseHub.default()
defer hub.release()

let app = aortix.App.new()
    .get("/rooms/:room/events") { ctx =>
        let room = ctx.param_decoded("room") ?? "lobby"
        aortix.sse_subscribe(room)
            .with_last_event_id(ctx.header("last-event-id") ?? "")
            .with_retry_ms(2000u64)
            .with_sse_event(aortix.SseEvent.named("connected", room))
    }
    .doc(aortix.RouteDoc.new("Room SSE feed").with_response_sse(200u16, "Live text/event-stream"))
    .post("/rooms/:room/events") { ctx =>
        let room = ctx.param_decoded("room") ?? "lobby"
        aortix.text("queued").with_status(202u16)
            .with_sse_publish(room, aortix.SseEvent.named("message", ctx.body_str()))
    }

app.listen_with_hub("127.0.0.1:8080", hub)?
```

- **Chunked & SSE:** HTTP/1.1 `Transfer-Encoding: chunked` with HTTP/1.0 raw fallback, `SseHub` multi-topic `Last-Event-ID` replay + `: keepalive\n\n` heartbeats + slow-consumer eviction, pull streams capped at `65536` chunks by default (`.with_max_chunks(n)`), and clean `0\r\n\r\n` on `SIGTERM`.
- **WebSockets (`WsHub` + `WsHandler`):** Zero-dep pure-Blood SHA-1/Base64 handshake, strict RFC 6455 framing/masking/UTF-8/close-code validation, periodic `Ping` heartbeats, `1001 Going Away` on `SIGTERM`, and cross-worker rooms via `listen_ws` / `serve_ws` / `listen_with_hubs` / `serve_with_hubs`. See [Streaming, SSE & WebSockets](docs/streaming-and-sse.md) and [`examples/live_chat/`](examples/live_chat/).

### Host I/O, multi-worker & in-memory testing

- **Host I/O:** Serve files via `aortix.file(...)` / `.static_dir(...)`, or wire `.host_get` / `.host_post` / `.host_put` / `.host_patch` / `.host_delete` to a `layer MyHost: aortix.HostHandler` for `std.sys.Fs`, `std.sys.Clock`, or database I/O. Read `std.sys.Env` at startup and pass config via `App.with_state(...)`.
- **Multi-worker:** Use `app.listen*` for 1-worker typed `App<S>`, or implement `layer MyFactory: aortix.AppFactory` and call `aortix.serve` / `serve_with_hub` / `serve_ws` / `serve_with_hubs` for N workers.
- **In-memory tests (`blood test`):**

```blood
provide { std.sys.MemFs, std.sys.Clock.Fixed, aortix.HostHandler.None, aortix.AccessLogger.None } {
    assert app.test_get("/users/42?page=3").status == 200u16
    assert app.test_post("/echo", "ping").status == 200u16
    assert app.handle_raw("GET /plaintext HTTP/1.1\r\nHost: localhost\r\n\r\n").body == "Hello, World!"
}
```

## Showcase examples

Run any example from the workspace root and open `/docs` for interactive Scalar documentation:

```sh
# 1) URL Shortener (Web UI + ETag/304 + thread-safe clicks + scoped admin auth + OpenAPI/Scalar)
blood run aortix_url_shortener.main -- 127.0.0.1:8080

# 2) Tasks REST CRUD API (@derive(ToSchema) CRUD + 422 validation + atomic JSON + Scalar /docs)
blood run aortix_tasks_api.main -- 127.0.0.1:8081 tasks_db.json

# 3) Live Events (Native SSE rooms + Last-Event-ID replay + background fork ticker + Scalar /docs)
blood run aortix_live_events.main -- 127.0.0.1:8082

# 4) Notes SQLite (Pure-Blood bsqlite + FTS5 full-text search + Schema 422 + SSE + Scalar /docs)
blood run aortix_notes_sqlite.main -- 127.0.0.1:8083 notes.db

# 5) Live Chat (Native RFC 6455 WebSocket rooms + browser WS UI + HTTP broadcast + Scalar /docs)
blood run aortix_live_chat.main -- 8084 2
```

## Build, run & verify

```sh
# Unit tests (51/51 across aortix + all examples), type check, and linter (0 lint findings)
blood test
blood check && blood lint

# Native optimized build of the workspace CLI example
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./aortix --self-check

# Live HTTP/1.1 compliance, hardening, SSE, WebSockets, 422, gzip, Range, GCRA 429 & showcase suite (20 suites)
python3 verify_aortix.py

# Release hygiene, hot-path register spill gate, and external `blood pkg` consumer checks
./scripts/check_release_hygiene.sh
./scripts/check_hotpath_spills.sh
./scripts/check_pkg_consumer.sh
```

## Measured performance (Blood `0.0.30`, Rust & Bun)

Measured on Apple M2 (macOS arm64), **1 worker / 1 CPU core saturated**, **5 interleaved rounds across 4 scenarios** (`170` timed runs + `70` cold-start runs, 2s/run + 1s warmup, 120s scenario cooldown + 35s round cooldown, `thermal_drift.detected: false`, **0 errors across all 170 timed runs**; raw data in [`bench_results.json`](bench_results.json)).

### Plaintext: Blood `0.0.30` frameworks

| Blood `0.0.30` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.6.0`) | **3,677,617** | **188,413** | **0.282 / 0.593 ms** | **2.4 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **2,930,023** | **185,165** | **0.287 / 0.609 ms** | **2.4 MB** |
| Blood `pkg/http` (`0.0.30`, first-party) | 2,419,006 | 172,675 | 0.313 / 0.669 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,652,430 | 169,649 | 0.320 / 0.682 ms | 2.0 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,813,600 req/s` (`pipe16_1w`), `189,496 req/s` (`oha_ka_1w`), `0.282 / 0.570 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (same interleaved run, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.30`) | 126B | **3,677,617** | **188,413** | **0.282 / 0.593 ms** | **2.4 MB** |
| **`aortix` dynamic** (Blood `0.0.30`, 0 allocs) | 126B | **2,930,023** | **185,165** | **0.287 / 0.609 ms** | **2.4 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,678,723 | 169,876 | 0.320 / 0.687 ms | 41.2 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,584,516 | 174,261 | 0.361 / 0.512 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 522,807 | 156,768 | 0.403 / 0.486 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 237,636 | 152,278 | 0.368 / 0.796 ms | 56.6 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 216,832 | 146,154 | 0.387 / 0.822 ms | 52.4 MB |

### JSON, Dynamic `:id` + Query & Cold Start (exact `146B` / `140B` wire parity)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.30`) | **184,757** | **0.289 / 0.611 ms** | **180,157** | **0.297 / 0.633 ms** | **13.25 ms** |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 172,829 | 0.364 / 0.518 ms | 170,484 | 0.370 / 0.507 ms | 48.77 ms |
| Blood `pkg/http` (`0.0.30`, first-party) | 172,705 | 0.315 / 0.675 ms | 168,193 | 0.325 / 0.701 ms | 13.44 ms |
| `Blust` `v0.6.0` (Blood `0.0.30`) | 169,232 | 0.322 / 0.685 ms | 163,550 | 0.334 / 0.717 ms | 13.88 ms |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 155,724 | 0.406 / **0.497 ms** | 149,582 | 0.421 / **0.497 ms** | 13.38 ms |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 150,422 | 0.374 / 0.802 ms | 138,906 | 0.410 / 0.873 ms | 35.25 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 146,268 | 0.389 / 0.831 ms | 137,290 | 0.415 / 0.881 ms | 29.12 ms |

- **Blood `0.0.30`:** `aortix` static is **1.52x** faster than `pkg/http` and **2.23x** faster than `Blust v0.6.0` on `pipe16_1w` (**96.4%** of raw TCP at **2.4 MB RSS**).
- **Cross-language:** `aortix` dynamic leads all 7 frameworks on real `/json`, `/users/42?lang=en`, `p50`, and cold start (**`13.25 ms`**), while Rust `axum`/`ntex` hold tighter `p99` (`0.497–0.518 ms` vs `0.611–0.633 ms`). Full methodology in [`docs/benchmarks.md`](docs/benchmarks.md).

## Workspace structure

| Path | Responsibility |
|---|---|
| `packages/aortix/` | Pure library package (`aortix` v0.6.0, no `entry`): `wire`, `router`, `auth`, `ratelimit`, `multipart`, `stream`, `ws`, `response`, `context`, `pipeline`, `schema`, `schema_derive`, `openapi`, `app`, `server`, `test_client` |
| `examples/` | Runnable showcase apps: `cli`, `url_shortener`, `tasks_api`, `live_events`, `notes_sqlite`, `live_chat` |
| `template/` | Standalone starter app (**1 Dep, 0 Grants**) with `@derive(ToSchema)`, Scalar `/docs`, SSE, `Dockerfile`, and tests |
| `docs/` & `website/` | Modular guides, demo/social assets, zero-dep GitHub Pages builder (`build.py`), link checker (`check_links.py`), and `llms.txt` |
| `skills/aortix/SKILL.md` | Drop-in coding-agent skill (Claude Code, Codex, Antigravity) |
| `verify_aortix.py` & `bench_aortix.py` | Live 20-suite TCP compliance suite and 5-round interleaved benchmark harness (`bench_results.json`) |
| `scripts/` & `.github/workflows/` | Release hygiene, arm64/x86_64 register-spill gate, `blood pkg` consumer & template smoke checks, CI (`macos-15`, `ubuntu-latest`, `docker-template`), and Pages |

## Known limitations

- **Multi-worker `AppFactory`** returns `App<()>`; use `App.listen*` for typed `App<S>`, or share cross-worker state via a `shareable service` (or `SseHub` / `WsHub`).
- **No built-in TLS / HTTP/2:** Blood's `pkg/tls` and `std.crypto` are unaudited pre-alpha; run behind Caddy, Nginx, Envoy, or Cloudflare for HTTPS and `wss://` termination.
