#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time

AORTIX_DIR = os.path.dirname(os.path.abspath(__file__))
BENCH_DIR = os.environ.get(
    "AORTIX_BENCH_DIR",
    "/Users/pichxyaponn/Library/Application Support/orca/chat-scratch/c519ed4e55fbb99a3e22e4b9bc2dcf93/plaintext-bench",
)

AORTIX_BIN = os.path.join(AORTIX_DIR, "aortix")
BLOOD_RAW_BIN = os.path.join(BENCH_DIR, "blood-http", "blood-http")
BLOOD_PKG_HTTP_BIN = os.path.join(BENCH_DIR, "blood-pkg-http", "blood-pkg-http")
BLOOD_BLUST_BIN = os.path.join(BENCH_DIR, "blood-blust", "blood-blust")
RUST_NTEX_BIN = os.path.join(BENCH_DIR, "rust-ntex", "target", "release", "rust-ntex-bench")
RUST_AXUM_BIN = os.path.join(BENCH_DIR, "rust-axum", "target", "release", "rust-axum-bench")
BUN_DIR = os.path.join(BENCH_DIR, "bun-elysia")
BUN_BIN = shutil.which("bun") or os.path.join(BUN_DIR, "bin", "bun")
PIPEBENCH = os.path.join(BENCH_DIR, "pipebench", "target", "release", "pipebench")

DATE_RE = re.compile(rb"Date: [A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT\r\n", re.IGNORECASE)


def compute_source_hash(root: str) -> str:
    pkg_dir = os.path.join(root, "packages", "aortix")
    rel_paths = []
    if os.path.isdir(pkg_dir):
        for name in sorted(os.listdir(pkg_dir)):
            if name.endswith(".blood") and name != "test_client.blood" and not name.endswith("_tests.blood"):
                rel_paths.append(os.path.join("packages", "aortix", name))
    cli_main = os.path.join("examples", "cli", "main.blood")
    if os.path.isfile(os.path.join(root, cli_main)):
        rel_paths.append(cli_main)
    h = hashlib.sha256()
    for rel in sorted(rel_paths):
        h.update(rel.replace(os.sep, "/").encode("utf-8"))
        h.update(b"\0")
        with open(os.path.join(root, rel), "rb") as f:
            h.update(f.read())
        h.update(b"\0")
    return h.hexdigest()


def assert_port_free(port: int) -> None:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
            raise RuntimeError(f"Port {port} is already occupied")
    except OSError:
        return


def wait_port(port: int, proc: subprocess.Popen, timeout: float = 5.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        rc = proc.poll()
        if rc is not None:
            err = proc.stderr.read().decode("utf-8", errors="replace").strip() if proc.stderr else ""
            raise RuntimeError(f"Server exited (rc={rc}): {err}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Port {port} did not open")


def recv_http_response(s: socket.socket) -> bytes:
    buf = b""
    while b"\r\n\r\n" not in buf:
        c = s.recv(4096)
        if not c:
            break
        buf += c
    head, _, body = buf.partition(b"\r\n\r\n")
    cl_match = re.search(rb"(?i)^content-length:\s*(\d+)\r?$", head, re.M)
    if cl_match:
        need = int(cl_match.group(1))
        while len(body) < need:
            c = s.recv(4096)
            if not c:
                break
            body += c
    return head + b"\r\n\r\n" + body


def preflight_route(port: int, expected_srv: str, route_kind: str = "plaintext") -> int:
    if route_kind == "plaintext":
        path = "/plaintext"
        expected_ct = b"content-type: text/plain"
        expected_body = b"Hello, World!"
    elif route_kind == "json":
        path = "/json"
        expected_ct = b"content-type: application/json"
        expected_body = b'{"message":"Hello, World!"}'
    elif route_kind == "param":
        path = "/users/42?lang=en"
        expected_ct = b"content-type: application/json"
        expected_body = b'{"id":42,"lang":"en"}'
    else:
        raise ValueError(route_kind)

    with socket.create_connection(("127.0.0.1", port), timeout=2.0) as s:
        s.settimeout(2.0)
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
        resp = recv_http_response(s)
        head, _, body = resp.partition(b"\r\n\r\n")
        low = head.lower() + b"\r\n"
        assert head.startswith(b"HTTP/1.1 200 OK\r\n") or head.startswith(b"HTTP/1.1 200 Ok\r\n"), resp
        assert f"server: {expected_srv.lower()}\r\n".encode() in low, resp
        assert DATE_RE.search(head + b"\r\n"), resp
        assert expected_ct in low, resp
        assert f"content-length: {len(expected_body)}\r\n".encode() in low, resp
        if route_kind == "plaintext":
            assert body == expected_body, resp
        else:
            assert json.loads(body.decode("utf-8")) == json.loads(expected_body.decode("utf-8")), resp
            assert body == expected_body, resp
        return len(resp)


def parse_ps_cputime(text: str) -> float:
    s = text.strip()
    days = 0.0
    if "-" in s:
        d_part, s = s.split("-", 1)
        days = float(d_part)
    parts = s.split(":")
    if len(parts) == 2:
        return days * 86400.0 + float(parts[0]) * 60.0 + float(parts[1])
    if len(parts) == 3:
        return days * 86400.0 + float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2])
    return 0.0


def sample_cputime_rss(pid: int) -> tuple[float, int]:
    try:
        out = subprocess.check_output(["ps", "-p", str(pid), "-o", "time=,rss="], text=True).strip()
        parts = out.split()
        if len(parts) >= 2:
            return parse_ps_cputime(parts[0]), int(parts[1])
    except Exception:
        pass
    return 0.0, 0


def detect_thermal_drift(sc_sum: dict) -> dict:
    drops = []
    for target, stats in sc_sum.items():
        runs = stats.get("runs", [])
        if len(runs) >= 3 and runs[0] > 0.0:
            drop_pct = (runs[0] - runs[-1]) / runs[0] * 100.0
            drops.append((target, drop_pct))
    if not drops:
        return {"detected": False, "median_drop_pct": 0.0, "affected_targets": 0, "total_targets": 0}
    affected = sum(1 for _, pct in drops if pct > 5.0)
    med_drop = statistics.median([pct for _, pct in drops])
    detected = (affected / len(drops)) >= 0.60 and med_drop > 5.0
    return {
        "detected": detected,
        "median_drop_pct": round(med_drop, 2),
        "affected_targets": affected,
        "total_targets": len(drops),
    }


def target_spec(name: str, port: int) -> tuple[list[str], str, dict[str, str], str, int]:
    env = os.environ.copy()
    cwd = BENCH_DIR
    actual_port = port
    if name == "blood_raw":
        cmd = [BLOOD_RAW_BIN, f"127.0.0.1:{port}", "1"]
        env["BLOOD_THREADS"] = "4"
        expected = "B"
    elif name == "aortix_static":
        cmd = [AORTIX_BIN, f"127.0.0.1:{port}", "1", "static"]
        env["BLOOD_THREADS"] = "4"
        expected = "A"
    elif name == "aortix_dynamic":
        cmd = [AORTIX_BIN, f"127.0.0.1:{port}", "1", "dynamic"]
        env["BLOOD_THREADS"] = "4"
        expected = "A"
    elif name == "blood_pkg_http":
        actual_port = 18643
        cmd = [BLOOD_PKG_HTTP_BIN]
        env["BLOOD_THREADS"] = "4"
        expected = "H"
    elif name == "blood_blust":
        actual_port = 18644
        cmd = [BLOOD_BLUST_BIN]
        env["BLOOD_THREADS"] = "4"
        expected = "L"
    elif name == "rust_ntex":
        cmd = [RUST_NTEX_BIN, f"127.0.0.1:{port}"]
        expected = "N"
    elif name == "rust_axum":
        cmd = [RUST_AXUM_BIN, f"127.0.0.1:{port}"]
        expected = "X"
    elif name == "elysia_static":
        cmd = [BUN_BIN, os.path.join(BUN_DIR, "elysia_static.ts"), str(port)]
        env["NODE_ENV"] = "production"
        cwd = BUN_DIR
        expected = "E"
    elif name == "elysia_dynamic":
        cmd = [BUN_BIN, os.path.join(BUN_DIR, "elysia_dynamic.ts"), str(port)]
        env["NODE_ENV"] = "production"
        cwd = BUN_DIR
        expected = "E"
    elif name == "hono_bun":
        cmd = [BUN_BIN, os.path.join(BUN_DIR, "hono_bun.ts"), str(port)]
        env["NODE_ENV"] = "production"
        cwd = BUN_DIR
        expected = "H"
    else:
        raise ValueError(name)
    return cmd, cwd, env, expected, actual_port


def start_target(name: str, port: int, route_kind: str = "plaintext") -> tuple[subprocess.Popen, int, int]:
    cmd, cwd, env, expected, actual_port = target_spec(name, port)
    assert_port_free(actual_port)
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    try:
        wait_port(actual_port, proc)
        resp_len = preflight_route(actual_port, expected, route_kind)
    except Exception:
        stop_target(proc)
        raise
    return proc, resp_len, actual_port


def stop_target(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    if proc.stderr is not None:
        proc.stderr.close()


def measure_startup_ms(name: str, port: int, runs: int = 10) -> dict:
    cmd, cwd, env, _expected, actual_port = target_spec(name, port)
    samples: list[float] = []
    for _ in range(runs):
        assert_port_free(actual_port)
        t0 = time.perf_counter()
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        try:
            deadline = t0 + 5.0
            got_ok = False
            while time.perf_counter() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read().decode("utf-8", errors="replace").strip() if proc.stderr else ""
                    raise RuntimeError(f"Startup exited early for {name}: {err}")
                try:
                    with socket.create_connection(("127.0.0.1", actual_port), timeout=0.2) as s:
                        s.settimeout(0.5)
                        s.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                        resp = recv_http_response(s)
                        if resp.startswith(b"HTTP/1.1 200 OK\r\n") or resp.startswith(b"HTTP/1.1 200 Ok\r\n"):
                            dt_ms = (time.perf_counter() - t0) * 1000.0
                            samples.append(round(dt_ms, 2))
                            got_ok = True
                            break
                except OSError:
                    time.sleep(0.0005)
            if not got_ok:
                raise RuntimeError(f"Startup timed out for {name}")
        finally:
            stop_target(proc)
            time.sleep(0.05)
    return {
        "median_ms": round(statistics.median(samples), 2),
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
        "runs": len(samples),
        "samples_ms": samples,
    }


def run_pipe(name: str, port: int, secs: int) -> dict:
    srv, resp_len, actual_port = start_target(name, port, "plaintext")
    try:
        subprocess.run([PIPEBENCH, f"127.0.0.1:{actual_port}", "2", "64", "16", "1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        srv_t0, _ = sample_cputime_rss(srv.pid)
        wall_t0 = time.monotonic()
        cli = subprocess.Popen([PIPEBENCH, f"127.0.0.1:{actual_port}", "2", "64", "16", str(secs)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(max(0.8, secs * 0.7))
        cli_t1, _ = sample_cputime_rss(cli.pid)
        cli_wall = max(0.05, time.monotonic() - wall_t0)
        srv_t1, srv_rss = sample_cputime_rss(srv.pid)
        wall_dt = max(0.05, time.monotonic() - wall_t0)
        out, err = cli.communicate()
        if cli.returncode != 0:
            raise RuntimeError(f"pipebench failed: {err}")
        res = json.loads(out.strip())
        if res["ok"] == 0 or res["err"] > 0:
            raise RuntimeError(f"unhealthy pipebench for {name}: {res}")
        res["srv_cpu"] = round(max(0.0, (srv_t1 - srv_t0) / wall_dt * 100.0), 1)
        res["srv_rss_kb"] = srv_rss
        res["cli_cpu"] = round(max(0.0, cli_t1 / cli_wall * 100.0), 1)
        res["resp_len"] = resp_len
        return res
    finally:
        stop_target(srv)
        time.sleep(0.15)


def run_oha(name: str, port: int, secs: int, path: str = "/plaintext", route_kind: str = "plaintext") -> dict:
    srv, resp_len, actual_port = start_target(name, port, route_kind)
    url = f"http://127.0.0.1:{actual_port}{path}"
    try:
        subprocess.run(
            ["oha", "--no-tui", "--http-version", "1.1", "--disable-compression",
             "-w", "-t", "2s", "-c", "64", "-z", "1s", url],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )
        srv_t0, _ = sample_cputime_rss(srv.pid)
        wall_t0 = time.monotonic()
        cli = subprocess.Popen(
            ["oha", "--no-tui", "--http-version", "1.1", "--disable-compression",
             "-w", "-t", "2s", "--output-format", "json", "-c", "64", "-z", f"{secs}s", url],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(max(0.8, secs * 0.7))
        cli_t1, _ = sample_cputime_rss(cli.pid)
        cli_wall = max(0.05, time.monotonic() - wall_t0)
        srv_t1, srv_rss = sample_cputime_rss(srv.pid)
        wall_dt = max(0.05, time.monotonic() - wall_t0)
        out, err = cli.communicate()
        if cli.returncode != 0:
            raise RuntimeError(f"oha failed: {err}")
        data = json.loads(out)
        ok_200 = int(data["statusCodeDistribution"].get("200", 0))
        non_200 = sum(int(v) for k, v in data["statusCodeDistribution"].items() if k != "200")
        all_errs = sum(int(v) for v in data["errorDistribution"].values())
        p50 = data.get("latencyPercentiles", {}).get("p50")
        p99 = data.get("latencyPercentiles", {}).get("p99")
        res = {
            "rps": float(data["summary"]["requestsPerSec"]),
            "ok": ok_200,
            "err": non_200 + all_errs,
            "p50_ms": float(p50) * 1000.0 if p50 is not None else None,
            "p99_ms": float(p99) * 1000.0 if p99 is not None else None,
            "srv_cpu": round(max(0.0, (srv_t1 - srv_t0) / wall_dt * 100.0), 1),
            "srv_rss_kb": srv_rss,
            "cli_cpu": round(max(0.0, cli_t1 / cli_wall * 100.0), 1),
            "resp_len": resp_len,
        }
        if ok_200 == 0 or res["err"] > 0:
            raise RuntimeError(f"unhealthy oha for {name} ({path}): {res}")
        return res
    finally:
        stop_target(srv)
        time.sleep(0.15)


def summarize(runs: list[dict], kind: str) -> dict:
    vals = [r["rps"] for r in runs]
    srv_cpu_med = statistics.median([r["srv_cpu"] for r in runs])
    cli_cpu_med = statistics.median([r["cli_cpu"] for r in runs])
    out = {
        "median": statistics.median(vals),
        "min": min(vals),
        "max": max(vals),
        "runs": vals,
        "total_ok": sum(r["ok"] for r in runs),
        "total_err": sum(r["err"] for r in runs),
        "srv_cpu_med": srv_cpu_med,
        "cli_cpu_med": cli_cpu_med,
        "srv_rss_mb": statistics.median([r["srv_rss_kb"] for r in runs]) / 1024.0,
        "resp_len": runs[0]["resp_len"],
        "server_saturated": srv_cpu_med >= 85.0,
    }
    if kind == "oha":
        out["p50_ms_med"] = statistics.median([r["p50_ms"] for r in runs])
        out["p99_ms_med"] = statistics.median([r["p99_ms"] for r in runs])
    return out


def check_ratios(results: dict, min_static_ratio: float | None) -> None:
    pipe = results.get("scenarios", {}).get("pipe16_1w", {})
    for sc_name, sc in results.get("scenarios", {}).items():
        for target, stats in sc.items():
            if stats.get("total_err", 0) > 0:
                raise SystemExit(f"FAIL: {sc_name}/{target} reported {stats['total_err']} errors")
    if min_static_ratio is not None:
        raw_med = pipe.get("blood_raw", {}).get("median", 0.0)
        st_med = pipe.get("aortix_static", {}).get("median", 0.0)
        if raw_med <= 0.0:
            raise SystemExit("FAIL: missing blood_raw median in pipe16_1w")
        ratio = st_med / raw_med
        print(f"RATIO pipe16_1w aortix_static/blood_raw = {ratio:.4f} (min={min_static_ratio:.4f})", flush=True)
        if ratio < min_static_ratio:
            raise SystemExit(f"FAIL: static ratio {ratio:.4f} < {min_static_ratio:.4f}")


def read_pkg_ver(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("version", "unknown")
    except Exception:
        return "unknown"


def read_cargo_lock_ver(lock_path: str, pkg_name: str) -> str:
    try:
        text = open(lock_path, encoding="utf-8").read()
        m = re.search(rf'name = "{re.escape(pkg_name)}"\nversion = "([^"]+)"', text)
        return m.group(1) if m else "unknown"
    except Exception:
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description="Blood + cross-language interleaved benchmark runner for aortix")
    parser.add_argument("rounds", nargs="?", type=int, default=5, help="Interleaved rounds per scenario")
    parser.add_argument("secs", nargs="?", type=int, default=2, help="Seconds per timed run")
    parser.add_argument("--cooldown", type=int, default=15, help="Cooldown seconds between scenarios (default 15)")
    parser.add_argument(
        "--round-cooldown",
        type=int,
        default=0,
        help="Optional cooldown seconds between rounds within a scenario (default 0, useful on fanless CPUs)",
    )
    parser.add_argument(
        "--suite",
        choices=["core", "full"],
        default="full",
        help="Benchmark suite: core (plaintext pipe16 + oha_ka) or full (adds oha_json, oha_param, startup_ms)",
    )
    parser.add_argument(
        "--blood-only",
        action="store_true",
        help="Run only Blood targets",
    )
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="Start each selected target, verify HTTP/1.1 preflight parity across all routes, print lengths, and exit",
    )
    parser.add_argument(
        "--min-static-ratio",
        type=float,
        default=None,
        help="Fail non-zero if pipe16_1w aortix_static/blood_raw median falls below this ratio (e.g. 0.93)",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate existing bench_results.json against --min-static-ratio without running benchmarks",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Print a concise Markdown/text summary of existing bench_results.json (medians, p50/p99, RSS, drift, cold start)",
    )
    args = parser.parse_args()

    out_path = os.path.join(AORTIX_DIR, "bench_results.json")
    if args.summary:
        with open(out_path) as f:
            existing = json.load(f)
        print_summary(existing)
        return
    if args.check_only:
        with open(out_path) as f:
            existing = json.load(f)
        check_ratios(existing, args.min_static_ratio)
        print("PASS: bench_results.json gate ok", flush=True)
        return

    rounds = args.rounds
    secs = args.secs
    cooldown = max(0, args.cooldown)
    round_cooldown = max(0, args.round_cooldown)
    blood_targets = ["blood_raw", "aortix_static", "aortix_dynamic", "blood_pkg_http", "blood_blust"]
    cross_targets = ["rust_ntex", "rust_axum", "elysia_static", "elysia_dynamic", "hono_bun"]
    targets = blood_targets if args.blood_only else blood_targets + cross_targets

    blood_dyn = ["aortix_dynamic", "blood_pkg_http", "blood_blust"]
    cross_dyn = ["rust_ntex", "rust_axum", "elysia_dynamic", "hono_bun"]
    dyn_targets = blood_dyn if args.blood_only else blood_dyn + cross_dyn

    startup_targets = (
        ["aortix_static", "blood_pkg_http", "blood_blust"]
        if args.blood_only
        else ["aortix_static", "blood_pkg_http", "blood_blust", "rust_ntex", "rust_axum", "elysia_dynamic", "hono_bun"]
    )

    ports = {
        "blood_raw": 18602,
        "aortix_static": 18603,
        "aortix_dynamic": 18604,
        "blood_pkg_http": 18643,
        "blood_blust": 18644,
        "rust_ntex": 18645,
        "rust_axum": 18646,
        "elysia_static": 18647,
        "elysia_dynamic": 18648,
        "hono_bun": 18649,
    }

    if args.preflight_only:
        for t in targets:
            srv, resp_len, actual_port = start_target(t, ports[t], "plaintext")
            try:
                extra = ""
                if args.suite == "full" and t in dyn_targets:
                    _, _, _, expected, _ = target_spec(t, ports[t])
                    j_len = preflight_route(actual_port, expected, "json")
                    p_len = preflight_route(actual_port, expected, "param")
                    extra = f" json={j_len}B param={p_len}B"
                print(f"PREFLIGHT OK {t:15s} port={actual_port} plaintext={resp_len}B{extra}", flush=True)
            finally:
                stop_target(srv)
                time.sleep(0.1)
        return

    blood_ver = subprocess.check_output(["blood", "--version"], text=True).strip()
    m_ver = re.search(r"blood\s+(\d+\.\d+\.\d+)", blood_ver)
    blood_short = m_ver.group(1) if m_ver else "unknown"
    aortix_ver = "unknown"
    aortix_pkg = os.path.join(AORTIX_DIR, "packages", "aortix", "package.blood")
    if os.path.isfile(aortix_pkg):
        with open(aortix_pkg, encoding="utf-8") as af:
            m_aortix = re.search(r'version:\s*"([^"]+)"', af.read())
            if m_aortix:
                aortix_ver = m_aortix.group(1)
    blust_ver = "unknown"
    blust_pkg = os.path.join(BENCH_DIR, "blood-blust", "package.blood")
    if os.path.isfile(blust_pkg):
        with open(blust_pkg, encoding="utf-8") as bf:
            m_blust = re.search(r'tag:\s*"([^"]+)"', bf.read())
            if m_blust:
                blust_ver = m_blust.group(1)
    versions = {
        "blood": blood_ver,
        "aortix": aortix_ver,
        "blood_pkg_http": f"{blood_short} (first-party)",
        "blust": blust_ver,
    }
    if not args.blood_only:
        versions.update(
            {
                "rust": subprocess.check_output(["rustc", "--version"], text=True).strip(),
                "ntex": read_cargo_lock_ver(os.path.join(BENCH_DIR, "rust-ntex", "Cargo.lock"), "ntex"),
                "axum": read_cargo_lock_ver(os.path.join(BENCH_DIR, "rust-axum", "Cargo.lock"), "axum"),
                "bun": subprocess.check_output([BUN_BIN, "--version"], text=True).strip(),
                "elysia": read_pkg_ver(os.path.join(BUN_DIR, "node_modules", "elysia", "package.json")),
                "hono": read_pkg_ver(os.path.join(BUN_DIR, "node_modules", "hono", "package.json")),
            }
        )
    meta = {
        "uptime_start": subprocess.check_output(["uptime"], text=True).strip(),
        "cpu": subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip(),
        "rounds": rounds,
        "secs_per_run": secs,
        "suite": args.suite,
        "source_sha256": compute_source_hash(AORTIX_DIR),
        "versions": versions,
        "aortix_bin_bytes": os.path.getsize(AORTIX_BIN),
        "blood_raw_bin_bytes": os.path.getsize(BLOOD_RAW_BIN),
    }

    scenario_plan: list[tuple[str, str, list[str], str, str]] = [
        ("pipe16_1w", "pipe", targets, "/plaintext", "plaintext"),
        ("oha_ka_1w", "oha", targets, "/plaintext", "plaintext"),
    ]
    if args.suite == "full":
        scenario_plan.extend(
            [
                ("oha_json_1w", "oha", dyn_targets, "/json", "json"),
                ("oha_param_1w", "oha", dyn_targets, "/users/42?lang=en", "param"),
            ]
        )

    results: dict = {"meta": meta, "scenarios": {}, "thermal_drift": {}}
    for sc_idx, (sc_name, kind, sc_targets, path, route_kind) in enumerate(scenario_plan):
        if sc_idx > 0 and cooldown > 0:
            print(f"--- Cooldown {cooldown}s before {sc_name} ---", flush=True)
            time.sleep(cooldown)
        print(f"=== {sc_name} ({rounds} interleaved rounds, {secs}s/run, {len(sc_targets)} targets, {path}) ===", flush=True)
        raw = {t: [] for t in sc_targets}
        for r in range(rounds):
            if r > 0 and round_cooldown > 0:
                time.sleep(round_cooldown)
            order = sc_targets[r % len(sc_targets):] + sc_targets[:r % len(sc_targets)]
            for t in order:
                res = (
                    run_pipe(t, ports[t], secs)
                    if kind == "pipe"
                    else run_oha(t, ports[t], secs, path, route_kind)
                )
                raw[t].append(res)
                print(
                    f"  r{r+1} {t:14s}: rps={res['rps']:10.1f} ok={res['ok']:8d} err={res['err']} "
                    f"srv={res['srv_cpu']:5.1f}% cli={res['cli_cpu']:5.1f}% rss={res['srv_rss_kb']/1024:5.1f}MB",
                    flush=True,
                )
        sc_sum = {t: summarize(raw[t], kind) for t in sc_targets}
        results["scenarios"][sc_name] = sc_sum
        drift = detect_thermal_drift(sc_sum)
        results["thermal_drift"][sc_name] = drift
        print(f"  SUMMARY {sc_name}:", flush=True)
        for t in sc_targets:
            s = sc_sum[t]
            extra = f" p50={s['p50_ms_med']:.3f}ms p99={s['p99_ms_med']:.3f}ms" if kind == "oha" else ""
            print(
                f"    {t:14s}: med={s['median']:10.1f} [{s['min']:10.1f}..{s['max']:10.1f}] "
                f"srv={s['srv_cpu_med']:5.1f}% rss={s['srv_rss_mb']:5.1f}MB len={s['resp_len']}B{extra}",
                flush=True,
            )
        if drift["detected"]:
            print(f"  [WARN] Thermal drift detected in {sc_name}: {drift}", flush=True)

    if args.suite == "full":
        print(f"=== startup_ms (10 cold starts -> first 200 OK over TCP) ===", flush=True)
        startup_res = {}
        for t in startup_targets:
            st = measure_startup_ms(t, ports[t], runs=10)
            startup_res[t] = st
            print(
                f"    {t:14s}: med={st['median_ms']:6.2f}ms [{st['min_ms']:6.2f}..{st['max_ms']:6.2f}ms]",
                flush=True,
            )
        results["startup_ms"] = startup_res

    meta["uptime_end"] = subprocess.check_output(["uptime"], text=True).strip()
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved {out_path}", flush=True)
    check_ratios(results, args.min_static_ratio)


def print_summary(results: dict) -> None:
    meta = results.get("meta", {})
    vers = meta.get("versions", {})
    print(
        f"aortix={vers.get('aortix', '?')} blood={vers.get('blood', '?')} "
        f"cpu={meta.get('cpu', '?')} rounds={meta.get('rounds', '?')} "
        f"sha={str(meta.get('source_sha256', ''))[:12]}"
    )
    total_err = 0
    for sc_name, targets in results.get("scenarios", {}).items():
        td = results.get("thermal_drift", {}).get(sc_name, {})
        sc_err = sum(v.get("total_err", 0) for v in targets.values() if isinstance(v, dict))
        total_err += sc_err
        print(
            f"\n=== {sc_name} (drift={td.get('detected')} affected={td.get('affected_targets')}/{td.get('total_targets')} err={sc_err}) ==="
        )
        for k, v in targets.items():
            if not isinstance(v, dict) or "median" not in v:
                continue
            p50 = f"{v['p50_ms_med']:.3f}" if v.get("p50_ms_med") is not None else "-"
            p99 = f"{v['p99_ms_med']:.3f}" if v.get("p99_ms_med") is not None else "-"
            print(
                f"  {k:15s} med={round(v['median']):>10,}  rss={v.get('srv_rss_mb', 0):5.1f}MB  "
                f"p50={p50}  p99={p99}  srv={v.get('srv_cpu_med', 0):5.1f}%  err={v.get('total_err', 0)}"
            )
    if results.get("startup_ms"):
        print("\n=== startup_ms ===")
        for k, v in results["startup_ms"].items():
            print(f"  {k:15s} med={v['median_ms']:6.2f}ms [{v['min_ms']:6.2f}..{v['max_ms']:6.2f}ms]")
    print(f"\nTOTAL_ERR={total_err}")


if __name__ == "__main__":
    main()
