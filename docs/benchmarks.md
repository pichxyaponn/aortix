# Benchmarks

Head-to-head Blood `0.0.28` and cross-language (Rust & Bun) HTTP/1.1 benchmarks measured in one interleaved 4-scenario run: `/plaintext` (`pipe16_1w` + `oha_ka_1w`), real per-request `/json` serialization (`oha_json_1w`, exact `146B` parity), dynamic `/users/42?lang=en` routing + JSON (`oha_param_1w`, exact `140B` parity), and 10-run cold-start `startup_ms`.

## Results

<!-- BEGIN:BENCH_CHARTS -->
<!-- Rendered as interactive bars on the docs site directly from bench_results.json -->
<!-- END:BENCH_CHARTS -->

### Plaintext: Blood `0.0.28` frameworks

<!-- BEGIN:BENCH_TABLE -->
| Blood `0.0.28` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.5.1`) | **3,742,152** | **186,938** | **0.284 / 0.597 ms** | **2.6 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **3,040,598** | **185,731** | **0.286 / 0.609 ms** | **2.5 MB** |
| Blood `pkg/http` (`0.0.28`, first-party) | 2,504,627 | 180,806 | 0.296 / 0.629 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,660,563 | 172,135 | 0.313 / 0.672 ms | 2.1 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,743,952 req/s` (`pipe16_1w`), `188,377 req/s` (`oha_ka_1w`), `0.281 / 0.578 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.28`) | 126B | **3,742,152** | **186,938** | **0.284 / 0.597 ms** | **2.6 MB** |
| **`aortix` dynamic** (Blood `0.0.28`, 0 allocs) | 126B | **3,040,598** | **185,731** | **0.286 / 0.609 ms** | **2.5 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,699,517 | 169,827 | 0.321 / 0.683 ms | 41.3 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,579,078 | 173,529 | 0.364 / 0.507 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 532,828 | 156,113 | 0.405 / 0.500 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 237,378 | 150,998 | 0.371 / 0.811 ms | 56.7 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 220,044 | 145,825 | 0.387 / 0.827 ms | 52.0 MB |

### JSON & Dynamic `:id` + Query (exact `146B` / `140B` wire parity, real per-request JSON)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.28`) | **182,975** | **0.290 / 0.619 ms** | **180,113** | **0.296 / 0.633 ms** | 15.52 ms |
| Blood `pkg/http` (`0.0.28`, first-party) | 179,599 | 0.298 / 0.645 ms | 175,394 | 0.306 / 0.661 ms | 14.67 ms |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 171,844 | 0.366 / 0.511 ms | 170,578 | 0.370 / 0.521 ms | 45.42 ms |
| `Blust` `v0.6.0` (Blood `0.0.28`) | 170,292 | 0.317 / 0.684 ms | 166,082 | 0.328 / 0.702 ms | 15.11 ms |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 155,262 | 0.406 / **0.501 ms** | 151,026 | 0.419 / **0.506 ms** | **12.96 ms** |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 147,749 | 0.379 / 0.823 ms | 139,624 | 0.406 / 0.876 ms | 36.64 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 144,254 | 0.390 / 0.843 ms | 138,098 | 0.411 / 0.883 ms | 22.38 ms |
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine** | Apple M2 (macOS arm64), 1 worker / 1 CPU core saturated per target |
| **Blood flags** | Blood `0.0.28`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Rust / Bun flags** | Rust `1.101.0` (`RUSTFLAGS="-C target-cpu=native"`, `opt-level=3`, `lto="thin"`, `codegen-units=1`, `serde_json`, 1w); Bun `1.5.0` (`NODE_ENV=production`) |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 60s scenario cooldown, 5s round cooldown), **0 errors across 170 timed runs**, **`thermal_drift.detected: false`** across all 4 scenarios |
| **Workloads** | `pipe16_1w` (64 conns, depth 16), `oha_ka_1w` (`/plaintext`), `oha_json_1w` (`/json`, `{"message":"Hello, World!"}`), `oha_param_1w` (`/users/42?lang=en`, `{"id":42,"lang":"en"}`), `startup_ms` (10 cold spawns to first `200 OK`) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated in CI (`spills=0` on arm64 `macos-15`, `<=32` on x86_64 `ubuntu-latest` via `check_hotpath_spills.sh`).
- **Wire parity & honest tradeoffs:** On `/json` and `/users/42?lang=en`, all 7 dynamic frameworks emit byte-identical `146B` and `140B` responses with real per-request JSON serialization; `aortix` leads throughput and `p50` across all 4 workloads while Rust `axum`/`ntex` hold tighter `p99` tail latency (`0.501–0.521 ms` vs `0.619–0.633 ms`) and `axum`/`pkg/http`/`Blust` start `~0.4–2.6 ms` faster on cold spawn (`13.0–15.1 ms` vs `15.5 ms` because `aortix` pre-compiles AOT templates at startup).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --suite full --cooldown 60 --round-cooldown 5 --min-static-ratio 0.93
```
