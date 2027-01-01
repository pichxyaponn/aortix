# Benchmarks

Head-to-head Blood `0.0.29` and cross-language (Rust & Bun) HTTP/1.1 benchmarks measured in one interleaved 4-scenario run: `/plaintext` (`pipe16_1w` + `oha_ka_1w`), real per-request `/json` serialization (`oha_json_1w`, exact `146B` parity), dynamic `/users/42?lang=en` routing + JSON (`oha_param_1w`, exact `140B` parity), and 10-run cold-start `startup_ms`.

## Results

<!-- BEGIN:BENCH_CHARTS -->
<!-- Rendered as interactive bars on the docs site directly from bench_results.json -->
<!-- END:BENCH_CHARTS -->

### Plaintext: Blood `0.0.29` frameworks

<!-- BEGIN:BENCH_TABLE -->
| Blood `0.0.29` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.5.2`) | **3,726,319** | **189,200** | **0.282 / 0.582 ms** | **2.4 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **2,988,722** | **184,064** | **0.288 / 0.608 ms** | **2.3 MB** |
| Blood `pkg/http` (`0.0.29`, first-party) | 2,431,848 | 174,406 | 0.311 / 0.668 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,650,323 | 169,989 | 0.320 / 0.680 ms | 2.0 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,802,300 req/s` (`pipe16_1w`), `189,543 req/s` (`oha_ka_1w`), `0.278 / 0.569 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.29`) | 126B | **3,726,319** | **189,200** | **0.282 / 0.582 ms** | **2.4 MB** |
| **`aortix` dynamic** (Blood `0.0.29`, 0 allocs) | 126B | **2,988,722** | **184,064** | **0.288 / 0.608 ms** | **2.3 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,682,731 | 171,384 | 0.317 / 0.683 ms | 41.2 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,585,294 | 173,532 | 0.363 / 0.514 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 530,067 | 155,369 | 0.403 / 0.503 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 235,039 | 150,640 | 0.371 / 0.806 ms | 56.7 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 218,285 | 143,635 | 0.391 / 0.838 ms | 52.2 MB |

### JSON & Dynamic `:id` + Query (exact `146B` / `140B` wire parity, real per-request JSON)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.29`) | **183,490** | **0.291 / 0.613 ms** | **180,819** | **0.294 / 0.619 ms** | 14.01 ms |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 173,120 | 0.364 / 0.517 ms | 172,188 | 0.366 / 0.521 ms | 46.98 ms |
| Blood `pkg/http` (`0.0.29`, first-party) | 169,915 | 0.317 / 0.675 ms | 167,836 | 0.325 / 0.697 ms | **12.32 ms** |
| `Blust` `v0.6.0` (Blood `0.0.29`) | 166,502 | 0.324 / 0.697 ms | 163,339 | 0.335 / 0.720 ms | 13.39 ms |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 153,005 | 0.408 / **0.511 ms** | 149,408 | 0.424 / **0.512 ms** | 14.52 ms |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 146,622 | 0.383 / 0.874 ms | 141,798 | 0.401 / 0.877 ms | 35.16 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 142,352 | 0.395 / 0.856 ms | 135,943 | 0.416 / 0.891 ms | 29.62 ms |
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine** | Apple M2 (macOS arm64), 1 worker / 1 CPU core saturated per target |
| **Blood flags** | Blood `0.0.29`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Rust / Bun flags** | Rust `1.101.0` (`RUSTFLAGS="-C target-cpu=native"`, `opt-level=3`, `lto="thin"`, `codegen-units=1`, `serde_json`, 1w); Bun `1.5.0` (`NODE_ENV=production`) |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 75s scenario cooldown, 12s round cooldown), **0 errors across 170 timed runs**, **`thermal_drift.detected: false`** across all 4 scenarios |
| **Workloads** | `pipe16_1w` (64 conns, depth 16), `oha_ka_1w` (`/plaintext`), `oha_json_1w` (`/json`, `{"message":"Hello, World!"}`), `oha_param_1w` (`/users/42?lang=en`, `{"id":42,"lang":"en"}`), `startup_ms` (10 cold spawns to first `200 OK`) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated in CI (`spills=0` on arm64 `macos-15`, `<=32` on x86_64 `ubuntu-latest` via `check_hotpath_spills.sh`).
- **Wire parity & honest tradeoffs:** On `/json` and `/users/42?lang=en`, all 7 dynamic frameworks emit byte-identical `146B` and `140B` responses with real per-request JSON serialization; `aortix` leads throughput and `p50` across all 4 workloads while Rust `axum`/`ntex` hold tighter `p99` tail latency (`0.511–0.521 ms` vs `0.613–0.619 ms`) and `pkg/http`/`Blust` start `~0.6–1.7 ms` faster on cold spawn (`12.3–13.4 ms` vs `14.0 ms` because `aortix` pre-compiles AOT templates at startup).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --suite full --cooldown 75 --round-cooldown 12 --min-static-ratio 0.93
```
