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
| **`aortix` static** (`.static_text`, `v0.5.3`) | **3,762,302** | **187,172** | **0.283 / 0.589 ms** | **2.4 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **2,982,482** | **185,132** | **0.285 / 0.596 ms** | **2.3 MB** |
| Blood `pkg/http` (`0.0.30`, first-party) | 2,441,283 | 173,639 | 0.313 / 0.664 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,669,666 | 168,165 | 0.323 / 0.681 ms | 2.0 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,824,412 req/s` (`pipe16_1w`), `189,324 req/s` (`oha_ka_1w`), `0.279 / 0.569 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.30`) | 126B | **3,762,302** | **187,172** | **0.283 / 0.589 ms** | **2.4 MB** |
| **`aortix` dynamic** (Blood `0.0.30`, 0 allocs) | 126B | **2,982,482** | **185,132** | **0.285 / 0.596 ms** | **2.3 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,702,184 | 167,525 | 0.324 / 0.696 ms | 41.3 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,605,450 | 171,245 | 0.367 / 0.517 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 532,385 | 156,876 | 0.403 / 0.488 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 239,268 | 150,937 | 0.372 / 0.794 ms | 56.6 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 220,798 | 145,527 | 0.389 / 0.832 ms | 51.8 MB |

### JSON & Dynamic `:id` + Query (exact `146B` / `140B` wire parity, real per-request JSON)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.30`) | **185,030** | **0.286 / 0.604 ms** | **180,440** | **0.296 / 0.626 ms** | 14.43 ms |
| Blood `pkg/http` (`0.0.30`, first-party) | 172,282 | 0.316 / 0.668 ms | 166,885 | 0.327 / 0.693 ms | 13.90 ms |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 171,799 | 0.367 / 0.505 ms | 169,465 | 0.372 / **0.512 ms** | 47.85 ms |
| `Blust` `v0.6.0` (Blood `0.0.30`) | 166,802 | 0.327 / 0.691 ms | 161,309 | 0.338 / 0.718 ms | 14.28 ms |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 155,132 | 0.407 / **0.499 ms** | 149,635 | 0.421 / 0.542 ms | **13.64 ms** |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 148,481 | 0.378 / 0.812 ms | 137,785 | 0.413 / 0.881 ms | 35.28 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 144,280 | 0.393 / 0.834 ms | 137,277 | 0.415 / 0.884 ms | 27.83 ms |
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine** | Apple M2 (macOS arm64), 1 worker / 1 CPU core saturated per target |
| **Blood flags** | Blood `0.0.30`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Rust / Bun flags** | Rust `1.101.0` (`RUSTFLAGS="-C target-cpu=native"`, `opt-level=3`, `lto="thin"`, `codegen-units=1`, `serde_json`, 1w); Bun `1.5.0` (`NODE_ENV=production`) |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 120s scenario cooldown, 35s round cooldown), **0 errors across 170 timed runs**, **`thermal_drift.detected: false`** (`0` affected targets across all 4 scenarios) |
| **Workloads** | `pipe16_1w` (64 conns, depth 16), `oha_ka_1w` (`/plaintext`), `oha_json_1w` (`/json`, `{"message":"Hello, World!"}`), `oha_param_1w` (`/users/42?lang=en`, `{"id":42,"lang":"en"}`), `startup_ms` (10 cold spawns to first `200 OK`) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated in CI (`spills=0` on arm64 `macos-15`, `<=32` on x86_64 `ubuntu-latest` via `check_hotpath_spills.sh`).
- **Wire parity & honest tradeoffs:** On `/json` and `/users/42?lang=en`, all 7 dynamic frameworks emit byte-identical `146B` and `140B` responses with real per-request JSON serialization; `aortix` leads throughput and `p50` across all 4 workloads while Rust `axum`/`ntex` hold tighter `p99` tail latency (`0.499–0.542 ms` vs `0.604–0.626 ms`) and `axum`/`pkg/http` start `~0.5–0.8 ms` faster on cold spawn (`13.6–13.9 ms` vs `14.4 ms` because `aortix` pre-compiles AOT templates at startup).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --suite full --cooldown 120 --round-cooldown 35 --min-static-ratio 0.93
```
