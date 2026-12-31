# AGENTS.md — Building with `aortix`

This project uses [`aortix`](https://github.com/pichxyaponn/aortix) on Blood `0.0.29`.

## Commands

```sh
blood pkg lock        # Resolve/verify aortix dependency
blood test            # Fast in-memory tests (no sockets needed)
blood check && blood lint
BLOOD_CPU=native blood build my_app.main --opt 3 --lto thin -o my_app
```

## Core patterns

- **1 Dep, 0 Grants:** `package.blood` only needs `Dep { name: "aortix", ... }` with `caps: [.Clock, .Fs, .Net, .Process, .Scheduler, .Stdio]`.
- **Handlers are pure `fn(Ctx<S>) -> Res`:** Blood stored function pointers cannot capture locals or declare `needs`/`fails`.
  - Pass shared config/state via `App.with_state(move my_state)` and read `ctx.state`.
  - Perform `std.sys.Fs` / `std.sys.Clock` I/O through a `layer MyHost: aortix.HostHandler` wired with `.host_get` / `.host_post` / `.host_put` / `.host_patch` / `.host_delete`.
  - Return `aortix.file(path, content_type)` or mount `.static_dir(prefix, root)` for safe static files.
- **Single-source validation + OpenAPI 3.1 + Scalar:** Attach `.doc(RouteDoc.new(...)...)` right after a route. `aortix` automatically validates `path`, `query`, `header`, `cookie`, and JSON `body` (`422 Unprocessable Entity`) and serves `/openapi.json` + `/docs`.
- **Scoped middleware:** `.before` and `.after` registered inside `.group("/prefix") { move g => ... }` only run under that prefix (supporting `:param` and `*` segments) and guard `404`/`405` there too.
- **Streaming & Native SSE:**
  - Chunked responses: `aortix.chunked(...)`, `aortix.chunked_text(...)`, or pull generator `aortix.stream_with(...)`.
  - Live SSE pub/sub: create `let hub = aortix.SseHub.default(); defer hub.release()`, listen with `app.listen_with_hub(addr, hub)?` (or `aortix.serve_with_hub` for N workers), subscribe with `aortix.sse_subscribe("topic")`, and publish with `.with_sse_publish("topic", event)`.
  - If spawning background `scope { fork { ... } }` tasks alongside a server, open `std.sys.Signals.open([.Int, .Term])` on the main thread **before** `fork` so Linux worker threads inherit masked signals.
- **In-memory tests:** Keep `build_app()` as `priv fn` so sibling `*_tests.blood` can call it directly without `unwired_export` lint warnings, and run assertions inside `provide { std.sys.MemFs, std.sys.Clock.Fixed, AppHost, aortix.AccessLogger.None }`.
- **Deployment:** Run behind a TLS-terminating reverse proxy (Caddy, Nginx, Cloudflare). Keep `aortix` HTTP/1.1 limits tuned via `AppConfig`.
