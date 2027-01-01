# Benchmarks

Head-to-head Blood `0.0.30` and cross-language (Rust & Bun) HTTP/1.1 benchmarks measured in one interleaved 4-scenario run: `/plaintext` (`pipe16_1w` + `oha_ka_1w`), real per-request `/json` serialization (`oha_json_1w`, exact `146B` parity), dynamic `/users/42?lang=en` routing + JSON (`oha_param_1w`, exact `140B` parity), and 10-run cold-start `startup_ms`.

## Results

<!-- BEGIN:BENCH_CHARTS -->
<!-- Rendered as interactive bars on the docs site directly from bench_results.json -->
<!-- END:BENCH_CHARTS -->

### Plaintext: Blood `0.0.30` frameworks

<!-- BEGIN:BENCH_TABLE -->
| Blood `0.0.30` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.6.0`) | **3,677,617** | **188,413** | **0.282 / 0.593 ms** | **2.4 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **2,930,023** | **185,165** | **0.287 / 0.609 ms** | **2.4 MB** |
| Blood `pkg/http` (`0.0.30`, first-party) | 2,419,006 | 172,675 | 0.313 / 0.669 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,652,430 | 169,649 | 0.320 / 0.682 ms | 2.0 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,813,600 req/s` (`pipe16_1w`), `189,496 req/s` (`oha_ka_1w`), `0.282 / 0.570 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.30`) | 126B | **3,677,617** | **188,413** | **0.282 / 0.593 ms** | **2.4 MB** |
| **`aortix` dynamic** (Blood `0.0.30`, 0 allocs) | 126B | **2,930,023** | **185,165** | **0.287 / 0.609 ms** | **2.4 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,678,723 | 169,876 | 0.320 / 0.687 ms | 41.2 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,584,516 | 174,261 | 0.361 / 0.512 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 522,807 | 156,768 | 0.403 / 0.486 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 237,636 | 152,278 | 0.368 / 0.796 ms | 56.6 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 216,832 | 146,154 | 0.387 / 0.822 ms | 52.4 MB |

### JSON & Dynamic `:id` + Query (exact `146B` / `140B` wire parity, real per-request JSON)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.30`) | **184,757** | **0.289 / 0.611 ms** | **180,157** | **0.297 / 0.633 ms** | **13.25 ms** |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 172,829 | 0.364 / 0.518 ms | 170,484 | 0.370 / 0.507 ms | 48.77 ms |
| Blood `pkg/http` (`0.0.30`, first-party) | 172,705 | 0.315 / 0.675 ms | 168,193 | 0.325 / 0.701 ms | 13.44 ms |
| `Blust` `v0.6.0` (Blood `0.0.30`) | 169,232 | 0.322 / 0.685 ms | 163,550 | 0.334 / 0.717 ms | 13.88 ms |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 155,724 | 0.406 / **0.497 ms** | 149,582 | 0.421 / **0.497 ms** | 13.38 ms |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 150,422 | 0.374 / 0.802 ms | 138,906 | 0.410 / 0.873 ms | 35.25 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 146,268 | 0.389 / 0.831 ms | 137,290 | 0.415 / 0.881 ms | 29.12 ms |
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine** | Apple M2 (macOS arm64), 1 worker / 1 CPU core saturated per target |
| **Blood flags** | Blood `0.0.30`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Rust / Bun flags** | Rust `1.101.0` (`RUSTFLAGS="-C target-cpu=native"`, `opt-level=3`, `lto="thin"`, `codegen-units=1`, `serde_json`, 1w); Bun `1.5.0` (`NODE_ENV=production`) |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 120s scenario cooldown, 35s round cooldown), **0 errors across 170 timed runs**, **`thermal_drift.detected: false`** across all 4 scenarios |
| **Workloads** | `pipe16_1w` (64 conns, depth 16), `oha_ka_1w` (`/plaintext`), `oha_json_1w` (`/json`, `{"message":"Hello, World!"}`), `oha_param_1w` (`/users/42?lang=en`, `{"id":42,"lang":"en"}`), `startup_ms` (10 cold spawns to first `200 OK`) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated in CI (`spills=0` on arm64 `macos-15`, `<=32` on x86_64 `ubuntu-latest` via `check_hotpath_spills.sh`).
- **Wire parity & honest tradeoffs:** On `/json` and `/users/42?lang=en`, all 7 dynamic frameworks emit byte-identical `146B` and `140B` responses with real per-request JSON serialization; `aortix` leads throughput, `p50`, and cold start (`13.25 ms` vs `13.38–48.77 ms`) across all 4 workloads while Rust `axum`/`ntex` hold tighter `p99` tail latency (`0.497–0.518 ms` vs `0.611–0.633 ms`).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --suite full --cooldown 120 --round-cooldown 35 --min-static-ratio 0.93
```
