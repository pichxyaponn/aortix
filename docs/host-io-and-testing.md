# Host I/O, Multi-Worker & Testing

Blood stored function pointers (`fn(Ctx<S>) -> Res`) cannot declare `needs`/`fails`, so `aortix` keeps host I/O explicit and testable.

## 1. Static files (`file` / `.static_dir`)

Return `aortix.file("public/index.html", "text/html")` or mount `.static_dir("/assets", "public")`.

- Single-open `ReadNonBlockNoFollow` + `Fs.stat_fd` + `Fs.read_at` blocks absolute paths, `.`/`..`, FIFO hangs, and symlink escapes (`403`).
- Supports RFC 9110 byte **`Range` (`206 Partial Content` / `416`)**, strong-only `If-Range`, multi-range DoS fallback, `ETag` / `If-None-Match` (`304`), and `max_static_file_bytes` (`413`, default 16 MiB).

## 2. Custom `HostHandler`

Wire `.host_get` / `.host_post` / `.host_put` / `.host_patch` / `.host_delete` to a `u64` tag:

```blood
const TAG_TIME: u64 = 1u64

layer MyHost: aortix.HostHandler needs { std.sys.Clock } {
    fn handle(tag: u64, _ctx: aortix.HostCtx) -> aortix.Res fails { aortix.HttpError } {
        if tag == TAG_TIME {
            let now_ns = std.time.wall_ns()
            return aortix.json_raw("{\"unix_ns\":$now_ns}")
        }
        fail .NotFound { msg: "unknown host route" }
    }
}
```

- `HttpError` maps directly to HTTP statuses (customize globally via `.on_error`).
- Read `std.sys.Env` once at startup and pass config into `App.with_state(...)`.
- **External / async server loops (`v0.5.1+`):** Custom servers that answer `.host_*` routes asynchronously can split dispatch via `App.dispatch_until_host(...) -> Option<HostCall<S>>` (runs rate limits, `.before` hooks, and `422` validation), pass `call.host_ctx()` to their own async handler, and finalize later with `App.finish_host(call, result, ...)` (preserving per-call `RateLimit-*` headers, `.on_error`, and `.after` hooks across interleaved requests), sharing multi-worker tables via `pub layer SharedRateLimitStore`.

## 3. Access logging & multi-worker

- **Logging:** Enable `.with_access_log()` with `AccessLogger.Stderr`, `AccessLogger.JsonStderr` (structured JSON with `request_id`), `AccessLogger.None`, or a custom layer.
- **1 worker (`App<S>`):** `app.listen(addr)?`, `app.listen_with_hub(addr, sse_hub)?`, `app.listen_ws(addr, ws_hub)?`, or `app.listen_with_hubs(addr, sse_hub, ws_hub)?` (plus `listen_mut*` variants).
- **N workers (`App<()>`):** Implement `layer MyFactory: aortix.AppFactory` and call `aortix.serve(addr, workers)?`, `aortix.serve_with_hub(addr, workers, sse_hub)?`, `aortix.serve_ws(addr, workers, ws_hub)?`, or `aortix.serve_with_hubs(addr, workers, sse_hub, ws_hub)?`.

## 4. In-memory testing (`blood test`)

Test routes, `422` schemas, CORS, gzip, OpenAPI, and SSE replay in microseconds with zero sockets:

```blood
test "in-memory API and SSE test" {
    let hub = aortix.SseHub.default()
    defer hub.release()

    provide { std.sys.MemFs, std.sys.Clock.Fixed, MyHost, aortix.AccessLogger.None } {
        let app = build_app()

        assert app.test_get("/health").status == 200u16
        assert app.test_post("/api/v1/items", r#"{"title":"hi"}"#).status == 201u16

        assert app.test_post_with_hub("/api/v1/items", r#"{"title":"live"}"#, hub).status == 201u16
        let sse = app.handle_raw_with_hub("GET /events HTTP/1.1\r\nHost: localhost\r\nLast-Event-ID: 0\r\n\r\n", hub)
        assert sse.decoded_chunked_body().contains("live")
    }
}
```

Keep `build_app()` as `priv fn` so sibling `*_tests.blood` files call it directly with `0` lint warnings.
