---
name: aortix
description: Build, test, and harden HTTP/1.1 APIs, real-time SSE, and native RFC 6455 WebSockets in Blood (0.0.30) using the aortix web framework (1 Dep, 0 Grants). Use when creating routes, Schema 422 validation, OpenAPI 3.1/Scalar docs, chunked streaming, SSE pub/sub, WebSocket rooms, multipart uploads, rate limiting, cookies/auth, or in-memory tests with aortix.
---

# aortix (Blood `0.0.30`)

Fast, zero-dependency, contract-first HTTP/1.1 web framework for Blood (`0.0.30`) — **1 dependency, 0 `Grant` blocks**.

## Install

```sh
blood pkg add github:pichxyaponn/aortix@v0.6.0 --path packages/aortix --caps Clock,Fs,Net,Process,Scheduler,Stdio
```

Or in `package.blood` (no `grants:` block needed):

```blood
Package {
    name: "my_app"
    version: "0.1.0"
    entry: "my_app.main"
    toolchain: "0.0.30"
    deps: [
        Dep {
            name: "aortix"
            source: .Git { url: "https://github.com/pichxyaponn/aortix.git", tag: "v0.6.0", path: "packages/aortix" }
            caps: [.Clock, .Fs, .Net, .Process, .Scheduler, .Stdio]
        }
    ]
}
```

## Five rules that prevent compiler dead-ends

1. **Handlers (`fn(Ctx<S>) -> Res`) cannot capture outer locals and cannot declare `needs`/`fails`.**
   - Pass request-independent config/state via `App.with_state(move st)` and read `ctx.state`.
   - Do `std.sys.Fs` / `std.sys.Clock` / DB I/O inside a `shareable service HostHandler` layer wired with `.host_get` / `.host_post` / `.host_put` / `.host_patch` / `.host_delete`.
   - Serve files declaratively with `aortix.file(path, content_type)` or `.static_dir(prefix, root)` (blocks `..` and symlink escapes automatically).
2. **`App<S>` is not `Portable`.**
   - Use `app.listen("127.0.0.1:8080")?` (or `app.listen_mut` + `app.into_state()`) for 1-worker typed `App<S>`.
   - Use `layer MyFactory: aortix.AppFactory { fn build() -> aortix.App<()> { ... } }` + `aortix.serve(addr, workers)?` for N workers. Share mutable cross-worker state through `Shared<Mutex<T>>` inside a `shareable service` or `SseHub`.
3. **Read `std.sys.Env` at startup.** `std.sys.Env` and `std.sys.Signals` are non-shareable in Blood `0.0.30`; pass env values in via state/config.
4. **Open `std.sys.Signals.open([.Int, .Term])` before `scope { fork { ... } }`.** When spawning background tasks alongside `listen_with_hub`/`serve_with_hub`, open the signal watcher on the main thread before `fork` so Linux worker threads inherit masked signals.
5. **Keep `build_app()` `priv fn` in binaries.** Sibling `*_tests.blood` can call `build_app()` directly without `unwired_export` lint warnings.

## Core recipes

### Minimal server + REST + Schema `422` + Scalar `/docs`

```blood
namespace my_app

@derive(std.Json, aortix.ToSchema)
@aortix.ToSchema(strict: true)
struct CreateItem {
    @aortix.ToSchema(min_len: 1, max_len: 200)
    pub title: str
}

priv fn build_app() -> aortix.App<()> {
    aortix.App.new()
        .with_access_log()
        .with_security_headers()
        .with_request_id(aortix.RequestIdConfig {})
        .with_openapi(aortix.OpenApiConfig { title: "My API", version: "0.1.0", ..aortix.OpenApiConfig {} })
        .with_model(aortix.model<CreateItem>())
        .static_text("/health", "ok")
        .group("/api/v1") { move g =>
            g.with_rate_limit(aortix.RateLimitConfig { requests: 120u64, window_sec: 60u64, burst: 30u64, ..aortix.RateLimitConfig {} })
                .post("/items") { ctx =>
                    match aortix.parse_json<CreateItem>(ctx.body_str()) {
                        .Ok(item) => aortix.json(item).with_status(201u16)
                        .Err(_) => aortix.bad_request("invalid json")
                    }
                }
                .doc(
                    aortix.RouteDoc.new("Create item")
                        .with_body_ref<CreateItem>()
                        .with_response_ref<CreateItem>(201u16, "Created")
                )
        }
}
```

- Attach `.doc(RouteDoc...)` immediately after a route to enable automatic `422` validation across `path`, `query`, `header`, `cookie`, and JSON `body` plus AOT `/openapi.json` and `/docs` (Scalar UI).
- Use `aortix.parse_json_validated<T>(ctx.body_str())` for one-liner schema validation + JSON decode (`Result<T, Res>`), and `@aortix.ToSchema(name: "...")` to override the default module-qualified OpenAPI model name.
- Opt out of runtime validation when docs-only is desired via `.with_params_doc_only()` / `.with_body_doc_only()`.

### `HostHandler` (Filesystem, Clock, or `bsqlite` I/O)

```blood
const TAG_TIME: u64 = 1u64

layer AppHost: aortix.HostHandler needs { std.sys.Clock } {
    fn handle(tag: u64, _ctx: aortix.HostCtx) -> aortix.Res fails { aortix.HttpError } {
        if tag == TAG_TIME {
            let now_ns = std.time.wall_ns()
            return aortix.json_raw("{\"unix_ns\":$now_ns}")
        }
        fail .NotFound { msg: "unknown route" }
    }
}
```

Wire with `.host_get("/time", TAG_TIME)` and customize error JSON with `.on_error { ctx, err => ... }`.

### `HostCtx`, auth order & in-memory test tips

- **UTF-8 path/query & timestamps:** use `ctx.param_decoded(name)` and `ctx.query_decoded(key)` for percent-encoded non-ASCII slugs, and read `ctx.now_sec` (`i64` UTC epoch seconds) instead of hardcoding timestamps.
- **Repeated query parameters in `HostHandler`:** use `ctx.query_all_decoded(key)` / `ctx.query_all_decoded_opt(key)` on `HostCtx` (never read private `ctx.query_raw`). On older pinned revisions before `HostCtx.query_all_decoded`, extract via `ctx.query_all_decoded(key)` in `App.before { mut ctx => ... }` and pass values through `ctx.set_local(...)` / `ctx.local(...)`.
- **Auth before `.doc` schema validation:** `.doc(RouteDoc...)` runs automatic `422` validation before the handler body runs. Enforce authentication in `App.before` (or validate JSON manually after checking credentials in the handler) so unauthenticated requests return `401` rather than leaking schema `422` errors.
- **Custom headers & assertions in tests:** `TestResponse` exposes `.status`, `.body`, `.raw`, and `.body_bytes` fields (there is no `.body_str()` method). For requests needing custom headers (`Authorization`, `Origin`, `Cookie`), call `app.handle_raw("POST /path HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer ...\r\n...")`.

### Native SSE pub/sub & chunked pull streams

```blood
let hub = aortix.SseHub.default()
defer hub.release()

let app = aortix.App.new()
    .get("/events") { ctx =>
        aortix.sse_subscribe("updates")
            .with_last_event_id(ctx.header("last-event-id") ?? "")
            .with_retry_ms(2000u64)
            .with_sse_event(aortix.SseEvent.named("ready", "ok"))
    }
    .doc(aortix.RouteDoc.new("Live updates").with_response_sse(200u16, "SSE stream"))
    .post("/events") { ctx =>
        aortix.text("queued")
            .with_status(202u16)
            .with_sse_publish("updates", aortix.SseEvent.named("msg", ctx.body_str()))
    }

app.listen_with_hub("127.0.0.1:8080", hub)?
```

- Pull streams: `aortix.stream_with(content_type, tag, seed) { mut sc, mut out => ... }` or `aortix.sse_stream_with(tag, seed) { ... }` (default cap `65536` chunks; adjust with `.with_max_chunks(n)`).
- `.with_sse_publish` is fire-and-forget; check payload length in the handler if you want `413`.

### Native RFC 6455 WebSockets (`WsHub` + `WsHandler`)

```blood
layer ChatWs: aortix.WsHandler {
    fn on_open(conn: aortix.WsConn) -> aortix.WsAction { .SendText { text: "joined:${conn.meta}" } }
    fn on_message(conn: aortix.WsConn, msg: aortix.WsFrame) -> aortix.WsAction {
        if msg.is_text() { return .PublishText { room: conn.meta.clone(), text: msg.text() } }
        .PublishBinary { room: conn.meta.clone(), bytes: msg.payload.clone() }
    }
    fn on_close(_conn: aortix.WsConn, _code: u16) -> () { () }
}
```

- Upgrade a route with `aortix.ws_upgrade(tag).with_ws_room(room).with_ws_meta(room)` (optionally `.with_ws_subprotocol("chat.v1")`).
- Serve with `app.listen_ws(addr, ws_hub)?` (1w), `aortix.serve_ws(addr, workers, ws_hub)?` (Nw), or `listen_with_hubs`/`serve_with_hubs` when using both SSE and WebSockets. Existing `listen`/`serve` callers do not need `WsHandler`.

### Auth, cookies, multipart uploads & Range files

- **Auth:** `ctx.bearer_token()`, `ctx.basic_auth()`, `aortix.const_eq_str(a, b)` (constant-time compare), `ctx.client_ip(trusted_hops)` (raw-byte rightmost `X-Forwarded-For`; `0` never trusts `XFF`).
- **Cookies:** `res.with_set_cookie(aortix.Cookie.new("__Host-sid", val).path("/").secure().http_only().same_site(.Lax))` (enforces RFC 6265bis `__Host-`/`__Secure-`/`Partitioned` invariants).
- **Multipart uploads:** `ctx.multipart_default()` or `ctx.multipart(aortix.MultipartConfig { max_file_bytes: 1048576u64, ..aortix.MultipartConfig {} })`; always call `f.safe_filename()` before storing files on disk.
- **Range static files:** `aortix.file(...)` / `.static_dir(...)` support `ETag`/`If-None-Match` (`304`) and byte `Range` (`206`/`416`) with `If-Range` automatically.

### In-memory tests (`blood test`, zero sockets)

```blood
test "routes and SSE work in-memory" {
    let hub = aortix.SseHub.default()
    defer hub.release()
    provide { std.sys.MemFs, std.sys.Clock.Fixed, AppHost, aortix.AccessLogger.None } {
        let app = build_app()
        assert app.test_get("/health").status == 200u16
        let bad = app.test_post("/api/v1/items", r#"{"title":""}"#)
        assert bad.status == 422u16
        assert app.test_post_with_hub("/events", "hi", hub).status == 202u16
        let sse = app.test_get_with_hub("/events", hub)
        assert sse.decoded_chunked_body().contains("ready")
    }
}
```

## Verification gate

```sh
blood test && blood check --all-errors && blood lint
BLOOD_CPU=native blood build my_app.main --opt 3 --lto thin -o my_app
```

Run `aortix` behind a TLS-terminating reverse proxy (Caddy, Nginx, Envoy, or Cloudflare) in production.
