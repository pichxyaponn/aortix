#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

fail=0

STRICT_BENCH=0
POST_RELEASE=0
if [ "${GITHUB_REF_TYPE:-}" = "tag" ]; then
  STRICT_BENCH=1
fi
for arg in "$@"; do
  if [ "$arg" = "--strict-bench" ]; then
    STRICT_BENCH=1
  elif [ "$arg" = "--post-release" ]; then
    POST_RELEASE=1
  fi
done

echo "Checking release hygiene in $ROOT (strict_bench=$STRICT_BENCH post_release=$POST_RELEASE) ..."

# 1. Required files
for f in LICENSE README.md SECURITY.md workspace.blood packages/aortix/package.blood; do
  if [ ! -f "$f" ]; then
    echo "FAIL: missing required file: $f" >&2
    fail=1
  fi
done

# 2. Pure library package must not declare entry or provide Host/PoolTasks
if grep -qE '^\s*entry\s*:' packages/aortix/package.blood; then
  echo "FAIL: packages/aortix/package.blood must not declare an entry" >&2
  fail=1
fi
if grep -rnE 'std\.sys\.Host|std\.tasks\.PoolTasks' packages/aortix/*.blood >/dev/null 2>&1; then
  echo "FAIL: packages/aortix must not provide Host or PoolTasks layers" >&2
  fail=1
fi

# 3. No leaked internal design-reference shorthands or unprovisioned placeholder domains in tracked or untracked source files
BANNED_REGEX='ElysiaJS-style|Express-style|aortix\.dev'
SCAN_LIST=()
while IFS= read -r -d '' f; do
  [ -f "$f" ] && SCAN_LIST+=("$f")
done < <(git ls-files -z --cached --others --exclude-standard -- ':!scripts/check_release_hygiene.sh' ':!decisions.tsv')
if [ "${#SCAN_LIST[@]}" -gt 0 ]; then
  MATCHES=$(grep -inE "$BANNED_REGEX" "${SCAN_LIST[@]}" 2>/dev/null || true)
  if [ -n "$MATCHES" ]; then
    echo "FAIL: banned placeholder or internal design-reference text found in source files:" >&2
    echo "$MATCHES" >&2
    fail=1
  fi
fi

# 4. README install snippet must include explicit --caps flag for blood pkg add
if grep -q 'blood pkg add github:' README.md; then
  if ! grep -qE 'blood pkg add github:.*--caps ' README.md; then
    echo "FAIL: README.md blood pkg add snippet is missing --caps" >&2
    fail=1
  fi
fi

# 5. No stale legacy multi-runtime benchmark JSON artifact
if [ -e bench_all_results.json ]; then
  echo "FAIL: stale legacy bench_all_results.json found (use bench_results.json)" >&2
  fail=1
fi

# 6. README benchmark numbers must match bench_results.json (full 5+ rounds, fresh source hash, 0 errors, 0 drift)
if [ -f bench_results.json ]; then
  if ! STRICT_BENCH="$STRICT_BENCH" python3 - <<'PY'
import hashlib, json, os, sys

strict_bench = os.environ.get("STRICT_BENCH") == "1"
with open("bench_results.json", encoding="utf-8") as f:
    data = json.load(f)
with open("README.md", encoding="utf-8") as f:
    readme = f.read()

errs = []
meta = data.get("meta", {})
rounds = meta.get("rounds", 0)
if rounds < 5:
    errs.append(f"bench_results.json has rounds={rounds} (< 5); run full 5-round benchmark")

scenarios = data.get("scenarios", {})
for req_sc in ("pipe16_1w", "oha_ka_1w"):
    if req_sc not in scenarios:
        errs.append(f"bench_results.json missing required scenario {req_sc}")

pkg_dir = os.path.join("packages", "aortix")
rel_paths = []
if os.path.isdir(pkg_dir):
    for name in sorted(os.listdir(pkg_dir)):
        if name.endswith(".blood") and name != "test_client.blood" and not name.endswith("_tests.blood"):
            rel_paths.append(os.path.join("packages", "aortix", name))
cli_main = os.path.join("examples", "cli", "main.blood")
if os.path.isfile(cli_main):
    rel_paths.append(cli_main)
def hash_sources(manifest_version_override=None):
    h = hashlib.sha256()
    for rel in sorted(rel_paths):
        h.update(rel.replace(os.sep, "/").encode("utf-8"))
        h.update(b"\0")
        with open(rel, "rb") as sf:
            raw = sf.read()
        if manifest_version_override and rel.replace(os.sep, "/") == "packages/aortix/package.blood":
            import re
            raw = re.sub(
                rb'(^\s*version:\s*")[^"]+(")',
                lambda m: m.group(1) + manifest_version_override.encode("utf-8") + m.group(2),
                raw,
                count=1,
                flags=re.M,
            )
        h.update(raw)
        h.update(b"\0")
    return h.hexdigest()

actual_hash = hash_sources()
recorded_hash = meta.get("source_sha256")
benched_ver = meta.get("versions", {}).get("aortix")
manifest_only_match = bool(benched_ver) and recorded_hash == hash_sources(benched_ver)
if not recorded_hash:
    errs.append("bench_results.json missing meta.source_sha256; re-run bench_aortix.py")
elif recorded_hash != actual_hash and not manifest_only_match:
    msg = (
        f"bench_results.json is stale (source_sha256={recorded_hash[:12]} != current {actual_hash[:12]}); "
        "re-run full 5-round bench_aortix.py before tagging a release"
    )
    if strict_bench:
        errs.append(msg)
    else:
        print(f"WARN: {msg}", file=sys.stderr)

for sc_name, drift in data.get("thermal_drift", {}).items():
    if drift.get("detected"):
        errs.append(f"thermal drift detected in {sc_name}")

for sc_name, targets in scenarios.items():
    for tgt, stats in targets.items():
        if stats.get("total_err", 0) != 0:
            errs.append(f"{sc_name}.{tgt} has total_err={stats.get('total_err')}")
        med = stats.get("median")
        if med is not None:
            formatted = f"{round(med):,}"
            if formatted not in readme:
                errs.append(f"README.md missing {sc_name}.{tgt} median {formatted}")

if errs:
    for e in errs:
        print(f"FAIL: {e}", file=sys.stderr)
    sys.exit(1)
PY
  then
    fail=1
  fi
fi

# 7. All Blood toolchain version references across docs/CI/scripts must match workspace.blood
if ! STRICT_BENCH="$STRICT_BENCH" POST_RELEASE="$POST_RELEASE" python3 - <<'PY'
import json, os, re, sys

strict_bench = os.environ.get("STRICT_BENCH") == "1"
with open("workspace.blood", encoding="utf-8") as f:
    m = re.search(r'^\s*toolchain:\s*"(0\.0\.\d+)"', f.read(), re.M)
if not m:
    print("FAIL: could not read toolchain pin from workspace.blood", file=sys.stderr)
    sys.exit(1)
pin = m.group(1)

bench_pin = None
if os.path.isfile("bench_results.json"):
    with open("bench_results.json", encoding="utf-8") as f:
        bdata = json.load(f)
    mb = re.search(r"0\.0\.\d+", bdata.get("meta", {}).get("versions", {}).get("blood", ""))
    if mb:
        bench_pin = mb.group(0)

files = [
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "llms.txt",
    ".github/workflows/ci.yml",
    "scripts/check_pkg_consumer.sh",
    "template/package.blood",
    "template/README.md",
    "template/AGENTS.md",
    "template/Dockerfile",
    "skills/aortix/SKILL.md",
    "docs/getting-started.md",
    "docs/benchmarks.md",
    "docs/deployment-and-security.md",
    "examples/url_shortener/public/index.html",
]
errs = []
for path in files:
    if not os.path.isfile(path):
        continue
    with open(path, encoding="utf-8") as f:
        text = f.read()
    allowed = {pin}
    if not strict_bench and bench_pin and path in ("README.md", "docs/benchmarks.md"):
        allowed.add(bench_pin)
    found = sorted({v for v in re.findall(r'(?<![0-9.])0\.0\.\d+(?![0-9.])', text) if v not in allowed})
    if found:
        errs.append(f"{path} contains Blood toolchain version(s) differing from workspace.blood ({pin}): {' '.join(found)}")
if os.path.isfile("SECURITY.md"):
    with open("SECURITY.md", encoding="utf-8") as f:
        sec_txt = f.read()
    with open("packages/aortix/package.blood", encoding="utf-8") as pf:
        pm = re.search(r'^\s*version:\s*"(\d+\.\d+)\.\d+"', pf.read(), re.M)
    minor_prefix = pm.group(1) if pm else "0.6"
    if f"Blood (`{pin}`)" not in sec_txt:
        errs.append(f"SECURITY.md scope note missing current Blood (`{pin}`)")
    if not re.search(rf"^\|\s*`{re.escape(minor_prefix)}\.[^`]*`\s*\|\s*`{re.escape(pin)}`\s*\|\s*Yes\s*\|", sec_txt, re.M):
        errs.append(f"SECURITY.md active {minor_prefix}.x row does not match Blood toolchain {pin}")
if os.path.isfile("template/Dockerfile"):
    with open("template/Dockerfile", encoding="utf-8") as df:
        df_txt = df.read()
    from_images = re.findall(r"^\s*FROM\s+([^\s]+)(?:\s+AS\s+\S+)?\s*$", df_txt, re.M | re.I)
    if len(from_images) >= 2 and len(set(from_images)) != 1:
        errs.append(f"template/Dockerfile builder/runtime base images differ ({', '.join(from_images)}); align them to avoid glibc mismatch")
    m_bv = re.search(r"^\s*ARG\s+BLOOD_VERSION=([0-9]+\.[0-9]+\.[0-9]+)\s*$", df_txt, re.M)
    if not m_bv or m_bv.group(1) != pin:
        errs.append(f"template/Dockerfile ARG BLOOD_VERSION does not match workspace.blood ({pin})")
if os.environ.get("POST_RELEASE") == "1":
    with open("packages/aortix/package.blood", encoding="utf-8") as pf:
        vm = re.search(r'^\s*version:\s*"([^"]+)"', pf.read(), re.M)
    want_tag = f"v{vm.group(1)}" if vm else ""
    if want_tag and os.path.isfile("template/package.blood"):
        with open("template/package.blood", encoding="utf-8") as tf:
            t_txt = tf.read()
        if f'tag: "{want_tag}"' not in t_txt:
            errs.append(f"template/package.blood does not pin tag: \"{want_tag}\"")
        if not os.path.isfile("template/package.lock"):
            errs.append("template/package.lock is missing")
if errs:
    for e in errs:
        print(f"FAIL: {e}", file=sys.stderr)
    sys.exit(1)
PY
then
  fail=1
fi

# 8. README Quick start and docs/getting-started.md Minimal server snippets must compile and pass blood lint verbatim
if command -v blood >/dev/null 2>&1; then
  QS_TMP="$(mktemp -d)"
  trap 'rm -rf "$QS_TMP"' EXIT
  if ! python3 - "$QS_TMP" "$ROOT" <<'PY'
import os, re, shutil, subprocess, sys

qs_tmp, root = sys.argv[1], sys.argv[2]
with open(os.path.join(root, "workspace.blood"), encoding="utf-8") as f:
    ws_txt = f.read()
tm = re.search(r'^\s*toolchain:\s*"([^"]+)"', ws_txt, re.M)
tc = tm.group(1) if tm else "0.0.30"

shutil.copytree(os.path.join(root, "packages", "aortix"), os.path.join(qs_tmp, "packages", "aortix"))
demo_dir = os.path.join(qs_tmp, "demo")
os.makedirs(demo_dir, exist_ok=True)
with open(os.path.join(qs_tmp, "workspace.blood"), "w", encoding="utf-8") as f:
    f.write(f'Workspace {{\n    toolchain: "{tc}"\n    members: [\n        "packages/aortix"\n        "demo"\n    ]\n}}\n')
with open(os.path.join(demo_dir, "package.blood"), "w", encoding="utf-8") as f:
    f.write('Package {\n    name: "demo"\n    version: "0.1.0"\n    entry: "demo.main"\n    deps: [\n        Dep { name: "aortix", caps: [.Fs, .Net, .Clock, .Stdio, .Scheduler, .Process] }\n    ]\n}\n')

snippets = [
    ("README.md ## Quick start", "README.md", r'## Quick start\s+```blood\n(.*?)\n```'),
    ("docs/getting-started.md ## Minimal server", os.path.join("docs", "getting-started.md"), r'## Minimal server[^\n]*\s+```blood\n(.*?)\n```'),
]

for label, rel_path, pattern in snippets:
    full_path = os.path.join(root, rel_path)
    if not os.path.isfile(full_path):
        continue
    with open(full_path, encoding="utf-8") as f:
        md = f.read()
    m = re.search(pattern, md, re.S)
    if not m:
        print(f"FAIL: {label} is missing a fenced ```blood block", file=sys.stderr)
        sys.exit(1)
    with open(os.path.join(demo_dir, "main.blood"), "w", encoding="utf-8") as f:
        f.write(m.group(1) + "\n")
    for cmd in (["blood", "check", "--all-errors"], ["blood", "lint"]):
        proc = subprocess.run(cmd, cwd=qs_tmp, capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"FAIL: {label} failed {' '.join(cmd)}:", file=sys.stderr)
            if proc.stdout:
                print(proc.stdout, file=sys.stderr)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr)
            sys.exit(1)
PY
  then
    fail=1
  fi
  rm -rf "$QS_TMP"
  trap - EXIT
fi

# 9. GitHub Actions workflow hygiene: job-level timeout-minutes and unbuffered python3 (-u)
if [ -d .github/workflows ]; then
  if ! python3 - <<'PY'
import glob, re, sys

errs = []
for wf in sorted(glob.glob(".github/workflows/*.yml") + glob.glob(".github/workflows/*.yaml")):
    with open(wf, encoding="utf-8") as f:
        lines = f.readlines()
    in_jobs = False
    cur_job = None
    cur_job_has_timeout = False
    for idx, line in enumerate(lines, 1):
        stripped = line.rstrip("\n")
        if re.match(r"^jobs:\s*$", stripped):
            in_jobs = True
            continue
        if in_jobs and re.match(r"^[A-Za-z0-9_-]+:\s*", stripped):
            if cur_job and not cur_job_has_timeout:
                errs.append(f"{wf}: job '{cur_job}' is missing top-level timeout-minutes")
            in_jobs = False
            cur_job = None
            continue
        if in_jobs:
            m_job = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", stripped)
            if m_job:
                if cur_job and not cur_job_has_timeout:
                    errs.append(f"{wf}: job '{cur_job}' is missing top-level timeout-minutes")
                cur_job = m_job.group(1)
                cur_job_has_timeout = False
            elif cur_job and re.match(r"^    timeout-minutes:\s*\d+", stripped):
                cur_job_has_timeout = True
        if re.search(r"\bpython3\s+(?!-[^\s]*u\b)[^\s]*\.py\b", stripped):
            errs.append(f"{wf}:{idx}: python3 script invocation must pass -u for unbuffered CI logs")
    if cur_job and not cur_job_has_timeout:
        errs.append(f"{wf}: job '{cur_job}' is missing top-level timeout-minutes")

if errs:
    for e in errs:
        print(f"FAIL: {e}", file=sys.stderr)
    sys.exit(1)
PY
  then
    fail=1
  fi
fi

if [ "$fail" -ne 0 ]; then
  exit 1
fi

# 10. Docs site build, llms.txt parity, and internal link check
if [ -f website/build.py ]; then
  if ! (python3 -u website/build.py --check-llms && python3 -u website/check_links.py) >/dev/null 2>&1; then
    echo "FAIL: docs site build or link check failed:" >&2
    python3 -u website/build.py --check-llms >&2 || true
    python3 -u website/check_links.py >&2 || true
    fail=1
  fi
fi

if [ "$fail" -ne 0 ]; then
  exit 1
fi

echo "PASS: release hygiene checks succeeded"
