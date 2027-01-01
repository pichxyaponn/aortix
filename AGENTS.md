# AGENTS.md — aortix

Project instructions for coding agents working in this repository (`aortix`).

## Stack & Workspace Layout

- **Language:** Blood `0.0.30` (`workspace.blood` pins `toolchain: "0.0.30"`, zero external dependencies).
- **Packages:**
  - `packages/aortix` — pure library package (`aortix` v0.6.0, **no `entry`**, explicit `caps`). Never put a `fn main()` that provides host layers (`std.sys.Host` / `std.tasks.PoolTasks`) inside `packages/aortix`, or `blood pkg add` consumers will be refused by the compiler.
  - `examples/cli` — demo & benchmark binary (`aortix_cli`, `entry: "aortix_cli.main"`) depending on `aortix`.
- **Language reference:** Run `blood guide` for syntax/laws, `blood guide std` for typed stdlib signatures, and `blood guide list` for all topics. Do not guess Blood syntax or stdlib APIs.
- **Auto-sync:** `blood check` and `blood test` auto-sync disk files into the Blood store.

## Verification Gate (Run After Edits)

Always verify changes from the workspace root before reporting completion:

```sh
blood test && blood check && blood lint
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./aortix --self-check
```

- `blood test` must pass 100% (currently 51/51 tests across `aortix` and all examples).
- `blood lint` must report `0 lint findings`.
- `./scripts/check_hotpath_spills.sh` must report `spills=0` on arm64 (`<=32` on x86_64) for `aortix.App.dispatch_slow`.
- For any change under `packages/aortix/` or `examples/cli/`, also run the live TCP compliance suite:

```sh
python3 verify_aortix.py
./scripts/check_pkg_consumer.sh
```

## Blood `0.0.30` Constraints (Architecture Boundaries)

Respect these verified compiler/runtime laws to avoid dead ends:

1. **Stored function pointers (`fn(T) -> R`) cannot capture outer variables and cannot declare `needs` or `fails`.**
   - Pass request-independent data through `App.with_state(move state)` (`ctx.state`) or declarative `App` fields (`CorsConfig`, `RouteTarget.StaticDir`).
   - Perform host I/O through `Res.file` (`resolve_file_body`) or the `shareable service HostHandler` (`.host_get`/`.host_post`/`.host_put`/`.host_delete`).
2. **`fn(T) -> R` is not `Portable`.**
   - Do not wrap `App<S>` in `Shared<App<S>>` across `fork { ... }`.
   - Multi-worker `serve` constructs a per-worker `App` inside each worker thread via `shareable service AppFactory` so the hot path has zero shared locks.
3. **No `dyn` trait objects and no default generic type parameters.**
   - Use function pointers, enums (`RouteTarget<S>`, `BodyKind`, `BeforeAction`), or `service`/`layer`.
4. **Non-shareable host services:** `std.sys.Env` and `std.sys.Signals` are non-shareable in Blood `0.0.30`. Read them at startup and pass values in via state/config.
5. **Zero-alloc map lookup:** Use `Map.index_of_slice_opt` on raw byte slices rather than allocating temporary `str` keys on the request hot path.

## Performance & Protocol Invariants (Do Not Regress)

- **Zero-alloc budgets:** Keep `@budget(max_heap_allocs: 0)` passing in `packages/aortix/router.blood` (exact lookup) and `packages/aortix/test_client.blood` (static, dynamic, AOT gzip, and AOT OpenAPI/Scalar dispatch).
- **Two-phase compilation:** `App.with_config`, `.static_text`, `.static_json`, `.with_cors`, `.before`, and `.after` mark `app.compiled = false`; `App.compile()` builds `errors`, `statics`, and `fast_statics` once so config order never causes stale `Server` headers.
- **HTTP/1.1 RFC 9110/9112 hardening:**
  - Validate header names against RFC `tchar` on both request parsing and response builders (`is_safe_header_name`); reject non-HTAB CTL bytes (`< 0x20`, `0x7F`) and blank/whitespace-only values in response headers and `redirect()` locations (`is_safe_header_part`); sanitize `AppConfig.server_name`; floor `max_read_buf >= max_body_bytes + 8192`.
  - Require a single non-empty, whitespace-free `Host` header in HTTP/1.1; scan all `Cookie` headers on raw bytes before per-cookie UTF-8 conversion (`find_cookie_in_header_bytes`) so non-UTF-8 sibling cookies never erase valid cookies or hide invalid ones.
  - Preserve raw binary bodies behind `Ctx.body_bytes()` / `HostCtx.body_bytes()` without silent UTF-8 loss (keep internal raw fields private on `Ctx`/`HostCtx`).
  - Enforce `Content-Length` framing (`max_body_bytes` -> `413`) and bounded RFC 9112 §7.1 `Transfer-Encoding: chunked` request decoding (validate RFC 9112 §7.1.1 `chunk-ext` grammar, reject `TE+CL`, duplicate/non-chunked `TE`, HTTP/1.0 `TE`, bare-LF terminators immediately, and CTL bytes in chunk-size lines/trailer values -> `400`; enforce `max_body_bytes`, bounded chunked wire cap, and overflowing hex chunk sizes -> `413`, never `431`).
  - Keep `Connection: close` sticky across repeated `Connection` headers.
  - Omit `Content-Length` on `204 No Content` and `304 Not Modified`; send 0-byte body on `HEAD`, `204`, and `304`; emit RFC 9110 `ETag` (`inode-mtime-len`) and support conditional `If-None-Match` (`304`) on `GET`/`HEAD` static files.
  - On oversized requests (`> max_read_buf` or `> 64` headers), send `431` and perform RFC 9112 §9.6 graceful `shutdown_write` + recv drain so clients do not hit `ECONNRESET` and CPU returns to 0%.
  - Resume `process_read_buf` after draining backpressured `write_buf`, drain buffered responses on `peer_eof` (`SHUT_WR`), enforce `max_connections` with oversized buffer shrink on `close_slot`, enforce both `idle_timeout_sec` and Slowloris `header_timeout_sec` (`408 Request Timeout`, never while the server itself holds unsent `write_buf` bytes), handle graceful `SIGINT`/`SIGTERM` shutdown (`shutdown_timeout_sec`; in-flight requests finish via `ConnSlot.shutdown_pending`, pull streams run to completion, and close-only slots drop read interest so nothing busy-spins) in both `App.listen` and multi-worker `serve` (with non-blocking accept poller + worker shutdown sentinel), and sleep on non-`WouldBlock` accept errors in both `App.listen` and `serve`.
- **File safety & routing:** `is_safe_file_path` rejects empty paths, leading `/` or `\`, NUL bytes, `.`, and `..` segments (`403`); `resolve_file_body_conditional` enforces `std.sys.Fs.resolve` root containment (blocking symlink escapes -> `403`), rejects non-regular files and files exceeding `max_static_file_bytes` (`413`) before reading, and tries `<dir>/index.html` then `404` on `.Dir` (never `500`). Dynamic routes match single slashes strictly, and `fast_statics` only accelerates routes that win `Router.lookup` and have no matching scoped/global hooks, CORS, or access logging.
- **Scoped middleware & access logging:** `.group` roots its prefix with `/`; `.before`/`.after` inside `.group(prefix)` match only that prefix segment by segment exactly like `Router` patterns (`:param` = one non-empty segment, `*` = rest) across `Matched`, `405`, and `404` responses without disabling `fast_statics` outside the group; access logging uses `shareable service AccessLogger` (default `AccessLogger.None`, built-in `AccessLogger.Stderr`) enabled via `.with_access_log()`.
- **Chunked response streaming & Native SSE (`stream.blood`, `server.blood`):**
  - Strip framing headers (`Content-Length`, `Transfer-Encoding`, `Connection`) in both `write_res_wire` and `write_stream_head` so caller headers can never induce `TE+CL` smuggling; emit `Transfer-Encoding: chunked` only on HTTP/1.1 (never HTTP/1.0, never on `204`/`304`/`1xx`) and never gzip streaming bodies or `text/event-stream`.
  - `SseHub` wraps linear `Shared<Mutex<SseHubInner>>` inside `pub struct SseHub` (derived `Shareable + Portable`, no `.Random` cap, no `std.crypto` imports — sorted `O(log T)` `Vec<TopicBucket>` is HashDoS-immune), enforces registered `worker_id`, atomic `max_topics` pre-checks with non-self-evicting `protected` topics, global monotonic `seq` cross-topic `Last-Event-ID` replay, WHATWG HTML §9.2.6 `\0` rejection & OWS trimming in `id`, wire-accurate `sse_event_wire_bytes` accounting (including 7× newline expansion + `max_event_wire_bytes`), and per-topic `close_topic` that preserves multi-topic subscribers on remaining topics.
  - Pull streams that hit `max_chunks` (default `65536`, `Res.with_max_chunks`) or the shutdown deadline close WITHOUT `0\r\n\r\n` (RFC 9112 §8 incomplete); empty generator steps yield to the poller instead of ending the stream.
  - The wire encoders (`write_res_wire`, `write_stream_head`, `write_sse_reject_503`) re-check `content_type` (`application/octet-stream` fallback) and every header with `is_safe_header_name`/`is_safe_header_part`, because `Res` fields are public.
  - `Schema` validation rejects duplicate keys at every depth of untyped values (`Schema.any()`, undeclared fields, item-less arrays) in `O(n log n)`, resolves `$ref` targets before applying `nullable`, skips per-item checks past `max_items`, and caps `422` bodies at 64 issues plus a truncation note.
  - `ConnSlot` compacts `write_buf` on partial sends (`compact_slot_write_buf`), enforces `max_sse_write_buf` across live deliveries, heartbeats, and initial/replay bursts without killing healthy (`unsent == 0`) subscribers on a single large valid event, enforces `idle_timeout_sec` on draining (`close_after_write`) SSE sockets, and drains + writes `0\r\n\r\n` cleanly on `SIGTERM`/`SIGINT`, `CloseStream`, and TCP `SHUT_WR`.
  - Deferred `AccessLogger` and `reject_bytes` ensure capacity-rejected SSE (`503`) logs `503` (not `200`), preserves CORS/`.after`/security headers, and rolls back `with_sse_publish`; `after` hooks setting `>= 400` also suppress `with_sse_publish`.
  - Multi-worker `serve_with_hub` shares ONE `std.sys.Waker` (`SPECIAL_TOKEN_RAW`) per worker poller for both `inbox` and `SseHub` (Blood `0.0.30` `Poller` permits only one waker token per poller).

- **v0.4 Production API & Uploads (`auth.blood`, `ratelimit.blood`, `multipart.blood`, `response.blood`):**
  - `Cookie.format` enforces RFC 6265bis case-insensitive `__Host-` (`Secure`, `Path=/`, no `Domain`) and `__Secure-` (`Secure`) prefixes plus `SameSite=None`/`Partitioned` requiring `Secure`.
  - `extract_client_ip_from_header_bytes` parses raw `X-Forwarded-For` header bytes from right to left so `obs-text` (`0x80..0xFF`) in attacker-supplied left entries never drops a proxy-appended IP; `trusted_hops == 0` never trusts `X-Forwarded-For`.
  - `RateLimitTable` runs epoch-relative overflow-safe integer-ns GCRA with HashDoS-immune sorted lookup and fail-closed expired-only eviction (active buckets are never evicted by key floods); `serve`/`serve_with_hub` automatically provides `SharedRateLimitStore` across all workers while `dispatch_slow` stays on 3 `needs` (`spills=0` on arm64) by routing `has_global_slow` directly to `dispatch_cold`.
  - `Ctx.multipart`/`HostCtx.multipart` rejects duplicate `Content-Type` headers, duplicate `boundary`/part headers, unquoted boundary spaces, and desynchronized `\\"` quoted pairs, enforces `max_parts`/`max_header_bytes`/`max_field_bytes`/`max_file_bytes`/`max_preamble_bytes`, and provides `sanitize_upload_filename` stripping both `/` and `\`.
  - Static file serving opens once with `std.sys.OpenHow.ReadNonBlockNoFollow` + `Fs.stat_fd` + `Fs.read_at`, evaluates `If-None-Match` and single-range `Range: bytes=...` (`206`/`416`) only on `res.status == 200`, enforces strong-only `If-Range`, falls back to `200` on multi-range / multiple `Range` or `If-Range` lines, returns `416` on inverted ranges, and skips gzip on `206`.
- **v0.5 Native RFC 6455 WebSockets (`ws.blood`, `server.blood`):**
  - Pure-Blood SHA-1 + Base64 handshake (`0` external deps, `0` Grants, no `std.crypto` imports), rejecting duplicate `Sec-WebSocket-Key`/`Sec-WebSocket-Version` headers, honoring multi-line `Connection`/`Upgrade` headers, returning `426` + `Sec-WebSocket-Version: 13` on unsupported versions, and stripping framing/hop headers on `101`.
  - Strict RFC 6455 frame validation: client masking (`1002`), RSV=0 (`1002`), minimal 16/64-bit length encoding (`1002`), control frame `fin=1` & `<=125B` (`1002`), fragmented message reassembly with interleaved `Ping`/`Pong`, UTF-8 text/close-reason validation (`1007`), valid close codes (`1002`), `max_frame_bytes`/`max_message_bytes` (`1009`), pipelined WS frames after HTTP upgrade, periodic `Ping` heartbeats, backpressure `max_write_buf` eviction, and graceful `SIGTERM` `1001 Going Away` close frames.
  - Lock-safe, HashDoS-immune multi-worker `WsHub` shares each worker's poller `Waker` via `std.sys.Waker.share`; backwards-compatible `App.listen*`/`serve*` wrap `WsHandler.None`, while `App.listen_ws`/`listen_with_hubs`/`serve_ws`/`serve_with_hubs` expose `shareable service WsHandler`.

## Module Map

| Path | Scope |
|---|---|
| `workspace.blood` | Workspace root (`packages/*`, `examples/*`, Blood `0.0.30`) |
| `packages/aortix/wire.blood` | Wire parser (`WireRequest.is_http11`), `Span`, `Method`, URL percent-decode, cookie parser, `DateCache`, `StaticTemplate`, `Allow` |
| `packages/aortix/router.blood` | `Router` (`exact_index` + dynamic segment matcher) and `ParamSpan` |
| `packages/aortix/auth.blood` | RFC 6265bis `Cookie` builder, `const_eq`, `Bearer`/`Basic` auth, raw-byte `X-Forwarded-For` parser, `RequestIdConfig` |
| `packages/aortix/ratelimit.blood` | Bounded GCRA `RateLimitTable`, shareable `RateLimiter`, and multi-worker `RateLimitStore` service |
| `packages/aortix/multipart.blood` | Hardened RFC 7578 `multipart/form-data` parser and upload filename sanitizer |
| `packages/aortix/stream.blood` | RFC 9112 hex chunked framing, WHATWG §9.2.6 SSE encoder, `StreamPull`, `SseSpec`, `SseConfig`, and `SseHub` pub/sub + replay ring |
| `packages/aortix/ws.blood` | Pure-Blood RFC 6455 SHA-1/Base64 handshake, frame encoder/decoder, `WsHandler` service, `WsAction`, `WsConfig`, and lock-safe multi-worker `WsHub` |
| `packages/aortix/response.blood` | `Res`, `BodyKind` (incl. `Chunked`/`Stream`/`Sse`), `HttpError`, MIME table, `is_safe_file_path`, `resolve_file_body`, buffered & streaming wire encoders |
| `packages/aortix/context.blood` | `Ctx<S>`, reusable `CtxScratch` (+ lazy `CompressScratch` & deferred SSE/publish fields), `HostCtx`, `HostHandler`, decoded params/query, cookies, `parse_json` |
| `packages/aortix/pipeline.blood` | `CompressionConfig`, RFC 9110 `Accept-Encoding`, AOT + dynamic `gzip` (skipping streaming/`text/event-stream`), `Vary` merge, `ETag` weakening, default/security headers |
| `packages/aortix/schema.blood` | JSON Schema Draft 2020-12 DSL, runtime `422` validator (`path`/`query`/`header`/`cookie`/`body`), Unicode code points, dup-key guard, formats, `parse_json_validated` |
| `packages/aortix/schema_derive.blood` | Compile-time `@derive(aortix.ToSchema)` macro (`std.meta.DerivePlan`), `SchemaAttrs`, primitive/container/refined-type & unit-enum impls |
| `packages/aortix/openapi.blood` | OpenAPI 3.1.0 spec builder, `RouteDoc` helpers (incl. `.with_response_sse`), and hardened Scalar API Reference HTML generator |
| `packages/aortix/app.blood` | Two-phase `App<S>`, `AppConfig`, `CorsConfig`, `RouteValidator`, plugins, static dir, AOT OpenAPI/Scalar/gzip, `.on_error`, fast & streaming dispatch paths |
| `packages/aortix/test_client.blood` | In-memory `TestResponse`, `handle_raw`/`test_*`/`*_with_hub` helpers, `decoded_chunked_body`, and core unit/budget tests |
| `packages/aortix/server.blood` | `AppFactory`, `kqueue`/`std.sys.Poll` event loop, streaming/SSE `ConnMode`, heartbeat/backpressure/compaction, idle sweep, accept backoff, `App.listen`/`listen_mut`/`listen_with_hub` (1w) & `serve`/`serve_with_hub` (Nw) |
| `examples/cli/main.blood` | Demo & benchmark CLI (`static`, `dynamic`, `demo`, `cap`, `--self-check`) |
| `examples/url_shortener/` | Showcase URL shortener with Web UI, `ETag`/`304`, thread-safe `Shared<Mutex>` clicks, scoped admin auth, `AccessLogger.Stderr` |
| `examples/tasks_api/` | Showcase REST CRUD API (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`) with full contract `422` validation, gzip, security headers, `.on_error`, atomic JSON |
| `examples/live_events/` | Showcase live SSE rooms app with HTML `EventSource` client, `Last-Event-ID` replay, background `fork` ticker, token pull stream, `HostHandler` stats, Scalar `/docs` |
| `examples/notes_sqlite/` | Showcase full-stack `bsqlite` + FTS5 Notes API with CRUD, Schema `422`, SSE broadcasts, and Scalar `/docs` |
| `examples/live_chat/` | Showcase native RFC 6455 WebSocket chat rooms with browser WS UI, cross-worker `WsHub`, HTTP broadcast bridge, and Scalar `/docs` |
| `skills/aortix/SKILL.md` | Drop-in coding-agent skill for Claude Code, Codex, and Antigravity |
| `verify_aortix.py` | Live socket regression suite (20 suites covering features, chunked req/res, SSE pub/sub/replay/heartbeat/backpressure/SHUT_WR, WebSocket 1w/2w rooms/fragmentation/1001/1002/1007/1009, contract `422`, gzip, ETag/304, Range `206`/`416`, GCRA `429`, multipart upload, OpenAPI/Scalar, burst, timeouts, SIGTERM 1w+2w, live `tasks_api`, `url_shortener`, `live_events`, `notes_sqlite`, `live_chat`) |
| `scripts/check_release_hygiene.sh` | Pre-release hygiene, `SECURITY.md`, toolchain pin parity, Quick Start compile/lint, and README-vs-`bench_results.json` parity gate |
| `scripts/check_hotpath_spills.sh` | Static register-spill gate (`spills=0` on arm64, `<=32` on x86_64 for `aortix.App.dispatch_slow`) |
| `scripts/check_pkg_consumer.sh` | External `blood pkg` consumer smoke check (v0.1–v0.6 public APIs including WebSockets & `@derive(ToSchema)`; catches library manifest/host-layer regressions) |
| `bench_aortix.py` | Interleaved benchmark script (`AORTIX_BENCH_DIR`, `--summary`, `--min-static-ratio`, `bench_results.json`) |
| `.github/workflows/ci.yml` | CI workflow (`macos-15`, `ubuntu-latest`, `docker-template`) enforcing tests, lint, live compliance, consumer installability, and Docker smoke build |

## Repository Hygiene

- Never commit the compiled `aortix` binary, `.blood/` store cache, `decisions.tsv`, `.DS_Store`, or `__pycache__/`.
- Keep `CLAUDE.md` as a thin pointer to `AGENTS.md` so agent instructions stay single-source.
