#!/usr/bin/env python3
import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(ROOT, "aortix")
DATE_RE = re.compile(rb"Date: [A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT\r\n")


def start_aortix(port: int, workers: int = 1, mode: str = "static") -> subprocess.Popen:
    env = os.environ.copy()
    env["BLOOD_THREADS"] = str(max(workers + 2, 4))
    p = subprocess.Popen(
        [BIN, f"127.0.0.1:{port}", str(workers), mode],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    t0 = time.time()
    while time.time() - t0 < 5.0:
        if p.poll() is not None:
            raise RuntimeError(f"aortix exited early: {p.stderr.read().decode()}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return p
        except OSError:
            time.sleep(0.05)
    p.terminate()
    raise RuntimeError(f"aortix failed to open port {port}")


def start_cmd(cmd: list, port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["BLOOD_THREADS"] = "4"
    p = subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    t0 = time.time()
    while time.time() - t0 < 5.0:
        if p.poll() is not None:
            raise RuntimeError(f"{cmd[0]} exited early: {p.stderr.read().decode()}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return p
        except OSError:
            time.sleep(0.05)
    p.terminate()
    raise RuntimeError(f"{cmd[0]} failed to open port {port}")


def resolve_example_bin(env_key: str, default_path: str, entry: str, tmp_dir: str) -> str:
    cand = os.environ.get(env_key, default_path)
    if os.path.isfile(cand) and os.access(cand, os.X_OK):
        return cand
    out = os.path.join(tmp_dir, entry.replace(".", "_"))
    subprocess.run(["blood", "build", entry, "--opt", "2", "-o", out], cwd=ROOT, check=True)
    return out


def stop_aortix(p: subprocess.Popen) -> None:
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    if p.stderr is not None:
        p.stderr.close()


def probe(port: int, payload: bytes, timeout: float = 0.25) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=1.0) as s:
        s.settimeout(timeout)
        s.sendall(payload)
        out = b""
        try:
            while True:
                c = s.recv(65536)
                if not c:
                    out += b"<EOF>"
                    break
                out += c
        except socket.timeout:
            out += b"<OPEN>"
        return out


def parse_json_no_dup_keys(raw_bytes: bytes):
    def reject_dups(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise AssertionError(f"Duplicate JSON object key in OpenAPI output: {k!r}")
            obj[k] = v
        return obj

    return json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=reject_dups)


def validate_openapi_31_and_scalar(oa_raw: bytes, docs_raw: bytes) -> None:
    hdr_end = oa_raw.find(b"\r\n\r\n")
    assert hdr_end > 0, f"Malformed OpenAPI HTTP response: {oa_raw[:120]!r}"
    body = oa_raw[hdr_end + 4 :]
    if body.endswith(b"<OPEN>"):
        body = body[:-6]
    elif body.endswith(b"<EOF>"):
        body = body[:-5]
    spec = parse_json_no_dup_keys(body)

    assert spec.get("openapi") == "3.1.0", f"Expected openapi 3.1.0, got {spec.get('openapi')!r}"
    info = spec.get("info")
    assert isinstance(info, dict) and info.get("title") and info.get("version"), f"Invalid info: {info!r}"

    components = spec.get("components", {})
    comp_schemas = components.get("schemas", {}) if isinstance(components, dict) else {}
    sec_schemes = components.get("securitySchemes", {}) if isinstance(components, dict) else {}

    def check_schema(node, loc: str) -> None:
        if not isinstance(node, dict):
            return
        assert "nullable" not in node, f"OpenAPI 3.0 'nullable' keyword forbidden in 3.1 at {loc}: {node!r}"
        assert "example" not in node, f"Deprecated singular 'example' keyword at {loc}: {node!r}"
        if "$ref" in node:
            ref = node["$ref"]
            assert isinstance(ref, str) and ref.startswith("#/components/schemas/"), f"Bad $ref at {loc}: {ref!r}"
            target = ref[len("#/components/schemas/") :]
            assert target in comp_schemas, f"Unresolved $ref {ref!r} at {loc}"
        if "examples" in node:
            exs = node["examples"]
            assert isinstance(exs, list) and len(exs) > 0, f"Invalid examples at {loc}: {exs!r}"
            t = node.get("type")
            types = t if isinstance(t, list) else ([t] if isinstance(t, str) else [])
            if types:
                for ex in exs:
                    ok = False
                    for ty in types:
                        if ty == "null" and ex is None:
                            ok = True
                        elif ty == "boolean" and isinstance(ex, bool):
                            ok = True
                        elif ty == "integer" and isinstance(ex, int) and not isinstance(ex, bool):
                            ok = True
                        elif ty == "number" and isinstance(ex, (int, float)) and not isinstance(ex, bool):
                            ok = True
                        elif ty == "string" and isinstance(ex, str):
                            ok = True
                        elif ty == "array" and isinstance(ex, list):
                            ok = True
                        elif ty == "object" and isinstance(ex, dict):
                            ok = True
                    assert ok, f"Example {ex!r} does not match schema type {types!r} at {loc}"
        if "properties" in node and isinstance(node["properties"], dict):
            for k, v in node["properties"].items():
                check_schema(v, f"{loc}.properties.{k}")
        if "items" in node:
            check_schema(node["items"], f"{loc}.items")
        for comb in ("anyOf", "oneOf", "allOf"):
            if comb in node and isinstance(node[comb], list):
                for idx, sub in enumerate(node[comb]):
                    check_schema(sub, f"{loc}.{comb}[{idx}]")

    for name, s in comp_schemas.items():
        check_schema(s, f"components.schemas.{name}")

    paths = spec.get("paths")
    assert isinstance(paths, dict) and len(paths) > 0, f"Expected non-empty paths: {paths!r}"
    valid_methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    canonical_paths = {}
    for path_key, path_item in paths.items():
        assert isinstance(path_key, str) and path_key.startswith("/"), f"Invalid path key: {path_key!r}"
        canon = re.sub(r"\{[^}]+\}", "{}", path_key)
        assert canon not in canonical_paths, f"Duplicate canonical path template: {path_key!r} vs {canonical_paths[canon]!r}"
        canonical_paths[canon] = path_key
        assert isinstance(path_item, dict)
        for method, op in path_item.items():
            assert method in valid_methods, f"Invalid OpenAPI operation method {method!r} on {path_key}"
            assert isinstance(op, dict)
            resps = op.get("responses")
            assert isinstance(resps, dict) and len(resps) > 0, f"Missing responses on {method} {path_key}"
            for status_code, resp_obj in resps.items():
                content = resp_obj.get("content", {}) if isinstance(resp_obj, dict) else {}
                for ct, media in content.items():
                    if isinstance(media, dict) and "schema" in media:
                        check_schema(media["schema"], f"paths.{path_key}.{method}.responses.{status_code}.{ct}")
            req_body = op.get("requestBody")
            if isinstance(req_body, dict):
                for ct, media in req_body.get("content", {}).items():
                    if isinstance(media, dict) and "schema" in media:
                        check_schema(media["schema"], f"paths.{path_key}.{method}.requestBody.{ct}")
            for sec_req in op.get("security", []):
                if isinstance(sec_req, dict):
                    for scheme_name in sec_req:
                        assert scheme_name in sec_schemes, f"Undefined securityScheme {scheme_name!r} on {method} {path_key}"

    docs_hdr_end = docs_raw.find(b"\r\n\r\n")
    assert docs_hdr_end > 0, "Malformed Scalar docs HTTP response"
    docs_html = docs_raw[docs_hdr_end + 4 :].decode("utf-8")
    assert "Scalar.createApiReference('#app'" in docs_html, "Scalar docs must use modern Scalar.createApiReference mount"
    assert 'id="api-reference"' not in docs_html, "Scalar docs must not use legacy script#api-reference mount"
    assert "javascript:" not in docs_html.lower() and "data:" not in docs_html.lower(), "Unsafe URL scheme in Scalar docs HTML"


def main() -> None:
    # 1. Static mode: full API + HostHandler + HTTP/1.1 hardening
    p = start_aortix(18501, 1, "static")
    try:
        # Static /plaintext (exact 126B)
        r = probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        raw = r[:-6]
        assert len(raw) == 126, f"Expected 126B, got {len(raw)}: {raw!r}"
        assert raw.startswith(b"HTTP/1.1 200 OK\r\nServer: A\r\n")
        assert DATE_RE.search(raw)
        assert b"Content-Length: 13\r\nContent-Type: text/plain\r\n\r\nHello, World!" in raw
        print("PASS 1: static /plaintext (126B exact parity)")

        # Static JSON /health
        rh = probe(18501, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert b"Content-Type: application/json\r\n" in rh and b'{"ok":true,"framework":"aortix"}' in rh

        # Dynamic :param + ?query
        ru = probe(18501, b"GET /users/42?page=7 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert b'"id":42' in ru and b'"page":"7"' in ru and b'"framework":"aortix"' in ru
        assert probe(18501, b"GET /users/abc HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 400 ")

        # POST JSON /echo
        body = b'{"message":"hello aortix"}'
        recho = probe(18501, f"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        assert recho.startswith(b"HTTP/1.1 200 OK\r\n") and b'"echoed":"hello aortix"' in recho

        # Group + *wildcard + plugin percent-decoded param & query
        rf = probe(18501, b"GET /api/v1/files/a/b/c.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rf.startswith(b"HTTP/1.1 200 OK\r\n") and rf.endswith(b"\r\n\r\na/b/c.txt<OPEN>")
        rg = probe(18501, b"GET /api/v1/greet/John%20Doe?msg=hello+aortix%21 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rg.startswith(b"HTTP/1.1 200 OK\r\n") and rg.endswith(b"\r\n\r\nJohn Doe:hello aortix!<OPEN>")

        # HostHandler: Clock + Fs + traversal block + 404
        rt = probe(18501, b"GET /api/v1/time HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rt.startswith(b"HTTP/1.1 200 OK\r\n") and b'"unix_ns":' in rt
        rpkg = probe(18501, b"GET /api/v1/read/packages/aortix/package.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rpkg.startswith(b"HTTP/1.1 200 OK\r\n") and b'name: "aortix"' in rpkg
        assert probe(18501, b"GET /api/v1/read/../secret HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")
        assert probe(18501, b"GET /api/v1/read/does_not_exist.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
        print("PASS 2: dynamic params, query, url decode, plugin, JSON echo, groups, wildcard, and HostHandler (Clock + Fs)")

        # HTTP/1.1 RFC compliance & smuggling defense
        smuggle = (
            b"POST /other HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 44\r\n\r\n"
            b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        )
        rsm = probe(18501, smuggle)
        assert rsm.count(b"HTTP/1.1") == 1 and rsm.startswith(b"HTTP/1.1 404 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost:\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: evil host\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost : a\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /users/42/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
        assert probe(18501, b"GET /users///42 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
        rhead = probe(18501, b"HEAD /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rhead.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Length: 13\r\n" in rhead and rhead.endswith(b"\r\n\r\n<OPEN>")
        r405 = probe(18501, b"POST /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")
        assert r405.startswith(b"HTTP/1.1 405 ") and b"Allow: GET, HEAD\r\n" in r405
        rcl = probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: keep-alive, close\r\n\r\n")
        assert b"Connection: close\r\n" in rcl and rcl.endswith(b"<EOF>")
        rvb = probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\nGARBAGE\r\n\r\n")
        assert rvb.startswith(b"HTTP/1.1 200 OK\r\n") and b"HTTP/1.1 400 Bad Request\r\n" in rvb and rvb.endswith(b"<EOF>")
        print("PASS 3: RFC 9110/9112 smuggling, Host, HEAD, 405 Allow, Connection list, pipeline flush")

        # Oversized >128KiB -> 431 + 0% CPU
        s = socket.create_connection(("127.0.0.1", 18501), timeout=2.0)
        s.settimeout(1.5)
        s.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Pad: " + b"A" * 140000 + b"\r\n\r\n")
        resp431 = b""
        while True:
            try:
                c = s.recv(4096)
                if not c:
                    break
                resp431 += c
            except socket.timeout:
                break
        s.close()
        time.sleep(1.5)
        cpu = float(subprocess.check_output(["ps", "-p", str(p.pid), "-o", "%cpu="], text=True).strip())
        assert resp431.startswith(b"HTTP/1.1 431 ") and cpu < 5.0, f"431 failed: {resp431!r} cpu={cpu}"
        print(f"PASS 4: oversized >128KiB -> 431 ({len(resp431)}B), cpu_after={cpu:.1f}%")

        # Backpressure 7500 pipelined
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.connect(("127.0.0.1", 18501))
        s.settimeout(2.0)
        N = 7500
        pay = b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" * N
        t = threading.Thread(target=lambda: s.sendall(pay))
        t.start()
        time.sleep(0.15)
        tot = 0
        while tot < N * 126:
            d = s.recv(65536)
            if not d:
                break
            tot += len(d)
        t.join(timeout=2.0)
        s.close()
        assert tot == N * 126, f"Backpressure: {tot}/{N*126}"
        print(f"PASS 5: backpressure 7500/7500 ({tot}B)")

        # Half-close SHUT_WR 5000 pipelined
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.connect(("127.0.0.1", 18501))
        s.settimeout(2.0)
        N2 = 5000
        pay2 = b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" * N2
        t = threading.Thread(target=lambda: (s.sendall(pay2), s.shutdown(socket.SHUT_WR)))
        t.start()
        time.sleep(0.1)
        tot2 = 0
        while True:
            d = s.recv(65536)
            if not d:
                break
            tot2 += len(d)
        t.join(timeout=2.0)
        s.close()
        assert tot2 == N2 * 126, f"Half-close: {tot2}/{N2*126}"
        print(f"PASS 6: half-close SHUT_WR 5000/5000 ({tot2}B)")
    finally:
        stop_aortix(p)

    # 2. Demo mode: before auth short-circuit, locals, cookies, CORS, static_dir, idle timeout, custom 404
    pd = start_aortix(18502, 2, "demo")
    try:
        r_deny = probe(18502, b"GET /private/me HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_deny.startswith(b"HTTP/1.1 401 ") and b"X-Powered-By: aortix\r\n" in r_deny
        assert b"Access-Control-Allow-Origin: https://example.com\r\n" in r_deny

        r_ok = probe(18502, b"GET /private/me HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Api-Key: secret\r\nCookie: a=1\r\nCookie: sid=tok99\r\n\r\n")
        assert r_ok.startswith(b"HTTP/1.1 200 OK\r\n")
        assert b"X-Auth-Checked: 1\r\n" in r_ok
        assert b"X-Powered-By: aortix\r\n" in r_ok
        assert b"Set-Cookie: checked=1; Path=/\r\n" in r_ok
        assert b"Access-Control-Allow-Credentials: true\r\n" in r_ok
        assert b"Vary: Origin, Accept-Encoding\r\n" in r_ok
        assert b"X-Content-Type-Options: nosniff\r\n" in r_ok
        assert b"X-Frame-Options: DENY\r\n" in r_ok
        assert b"\r\n\r\nrole=admin sid=tok99" in r_ok

        # Binary non-UTF-8 POST preserved in /echo-bytes
        bin_body = b"\xff\xfe\x00\x80ABCD"
        r_bin = probe(18502, f"POST /echo-bytes HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(bin_body)}\r\n\r\n".encode() + bin_body)
        assert r_bin.startswith(b"HTTP/1.1 200 OK\r\n") and r_bin.endswith(b"\r\n\r\n" + bin_body + b"<OPEN>")

        r_opt = probe(18502, b"OPTIONS /private/me HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: https://example.com\r\n\r\n")
        assert r_opt.startswith(b"HTTP/1.1 204 No Content\r\n")
        assert b"Access-Control-Allow-Methods: " in r_opt
        assert b"Vary: Origin\r\n" in r_opt
        assert b"Content-Length:" not in r_opt

        r_st = probe(18502, b"GET /static/package.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_st.startswith(b"HTTP/1.1 200 OK\r\n") and b'name: "aortix"' in r_st
        assert probe(18502, b"GET /static/..%2Fworkspace.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")
        assert probe(18502, b"GET /static/. HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")

        # Redirect CRLF protection
        r_red_ok = probe(18502, b"GET /redirect?to=%2Flogin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_red_ok.startswith(b"HTTP/1.1 302 Found\r\n") and b"Location: /login\r\n" in r_red_ok
        r_red_bad = probe(18502, b"GET /redirect?to=%2Flogin%0D%0ASet-Cookie%3A%20evil%3D1 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_red_bad.startswith(b"HTTP/1.1 400 ") and b"Set-Cookie: evil=1" not in r_red_bad and b"Location:" not in r_red_bad

        # Real OS symlink escape -> 403 and oversized static file (>16 KiB in demo) -> 413
        tmp_dir = os.path.join(ROOT, ".tmp_verify_static")
        shutil.rmtree(tmp_dir, ignore_errors=True)
        os.makedirs(tmp_dir, exist_ok=True)
        try:
            with open(os.path.join(tmp_dir, "ok.txt"), "w") as f:
                f.write("inside-root")
            with open(os.path.join(tmp_dir, "huge.bin"), "wb") as f:
                f.write(b"X" * 20000)
            os.symlink(os.path.join(ROOT, "workspace.blood"), os.path.join(tmp_dir, "escape.txt"))
            r_tok = probe(18502, b"GET /tmp-static/ok.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_tok.startswith(b"HTTP/1.1 200 OK\r\n") and b"\r\n\r\ninside-root" in r_tok
            m_et = re.search(rb'ETag: ("[^"]+")\r\n', r_tok)
            assert m_et, f"Missing ETag header on static_dir response: {r_tok!r}"
            etag_val = m_et.group(1)
            r_304 = probe(18502, b"GET /tmp-static/ok.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nIf-None-Match: " + etag_val + b"\r\n\r\n")
            assert r_304.startswith(b"HTTP/1.1 304 Not Modified\r\n"), f"Expected 304: {r_304!r}"
            assert b"Content-Length:" not in r_304 and r_304.endswith(b"\r\n\r\n<OPEN>"), f"Bad 304 wire framing: {r_304!r}"
            r_sym = probe(18502, b"GET /tmp-static/escape.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_sym.startswith(b"HTTP/1.1 403 "), f"Symlink escape not blocked: {r_sym!r}"
            r_huge = probe(18502, b"GET /tmp-static/huge.bin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_huge.startswith(b"HTTP/1.1 413 "), f"Oversized static file not blocked: {r_huge!r}"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        r_nf = probe(18502, b"GET /nope HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_nf.startswith(b"HTTP/1.1 404 ") and b"\r\n\r\nroute not found" in r_nf

        # OpenAPI 3.1 (/openapi.json), Scalar UI (/docs), and automatic Schema 422 validation
        r_oa = probe(18502, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_oa.startswith(b"HTTP/1.1 200 OK\r\n") and b'"openapi":"3.1.0"' in r_oa and b'"ValidatedInput"' in r_oa
        r_sc = probe(18502, b"GET /docs HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_sc.startswith(b"HTTP/1.1 200 OK\r\n") and b"@scalar/api-reference" in r_sc and b"Scalar.createApiReference('#app'" in r_sc
        validate_openapi_31_and_scalar(r_oa, r_sc)
        ok_body = b'{"name":"aortix","score":99}'
        r_vok = probe(18502, f"POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(ok_body)}\r\n\r\n".encode() + ok_body)
        assert r_vok.startswith(b"HTTP/1.1 201 Created\r\n") and ok_body in r_vok
        bad_body = b'{"name":"","score":200,"extra":1}'
        r_vbad = probe(18502, f"POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(bad_body)}\r\n\r\n".encode() + bad_body)
        assert r_vbad.startswith(b"HTTP/1.1 422 Unprocessable Entity\r\n") and b"validation_failed" in r_vbad
        dup_body = b'{"name":"","name":"ok","score":50}'
        r_vdup = probe(18502, f"POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(dup_body)}\r\n\r\n".encode() + dup_body)
        assert r_vdup.startswith(b"HTTP/1.1 422 Unprocessable Entity\r\n") and b"duplicate key" in r_vdup
        print("PASS 7: multi-worker (2w) demo mode hooks, auth, multi-Cookie, binary body, CORS Vary, static_dir, symlink/413/redirect guards, OpenAPI+Scalar+422+dup-key, custom 404")

        # Test 13 (v0.2): live chunked POST + anti-smuggling, full path/query/header 422 contract, gzip compression, security headers & on_error
        # 13a. Chunked POST + chunk ext + trailers + pipelined GET
        chunked_req = (
            b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n"
            b"5;ext=1\r\nHello\r\n7\r\n, Chunk\r\n0\r\nX-Trail: yes\r\n\r\n"
            b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        )
        r_chk = probe(18502, chunked_req)
        assert r_chk.count(b"HTTP/1.1 200 OK\r\n") == 2, f"Expected 2 pipelined 200s after chunked: {r_chk!r}"
        assert b"\r\n\r\nHello, Chunk" in r_chk and b"\r\n\r\nHello, World!" in r_chk
        # Chunked JSON through Schema 422 validator ('{"name":"chunk",' = 16B = 0x10, '"score":77}' = 11B = 0xb)
        r_chk_vok = probe(
            18502,
            b'POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n'
            b'10\r\n{"name":"chunk",\r\n'
            b'b\r\n"score":77}\r\n0\r\n\r\n',
        )
        assert r_chk_vok.startswith(b"HTTP/1.1 201 Created\r\n") and b'"score":77' in r_chk_vok, f"Chunked validated failed: {r_chk_vok!r}"
        # Chunked anti-smuggling & size limit (including huge hex -> 413, dup TE -> 400, empty chunked -> 200)
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\nContent-Length: 5\r\n\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: gzip, chunked\r\n\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18502, b"POST /echo HTTP/1.0\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n10001\r\n").startswith(b"HTTP/1.1 413 ")
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n100000000\r\n").startswith(b"HTTP/1.1 413 ")
        r_empty_chk = probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        assert r_empty_chk.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Length: 0\r\n" in r_empty_chk
        # Multi-recv > 32 KiB chunked body (40 KiB in two 20 KiB chunks)
        big_c = b"A" * 20480
        r_big_chk = probe(
            18502,
            b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n"
            + f"{len(big_c):x}\r\n".encode() + big_c + b"\r\n"
            + f"{len(big_c):x}\r\n".encode() + big_c + b"\r\n0\r\n\r\n",
        )
        assert r_big_chk.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Length: 40960\r\n" in r_big_chk

        # 13b. Full Request Contract Validation (path + query + header + duplicate rejection + %31 decoding)
        r_c_bad = probe(18502, b"GET /contract/0?mode=bad HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Trace-Id: nope\r\n\r\n")
        assert r_c_bad.startswith(b"HTTP/1.1 422 Unprocessable Entity\r\n")
        assert b"path.id" in r_c_bad and b"query.mode" in r_c_bad and b"header.X-Trace-Id" in r_c_bad
        r_c_dup = probe(18502, b"GET /contract/7?mode=fast&mode=evil HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Trace-Id: 550e8400-e29b-41d4-a716-446655440000\r\n\r\n")
        assert r_c_dup.startswith(b"HTTP/1.1 422 Unprocessable Entity\r\n") and b"query.mode" in r_c_dup
        r_c_ok = probe(18502, b"GET /contract/7?mode=fast HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Trace-Id: 550e8400-e29b-41d4-a716-446655440000\r\n\r\n")
        assert r_c_ok.startswith(b"HTTP/1.1 200 OK\r\n") and b"\r\n\r\n7:fast" in r_c_ok

        # 13c. Live gzip compression on /openapi.json + q=0 opt-out + OPTIONS/405 security headers
        r_gz = probe(18502, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n")
        assert r_gz.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Encoding: gzip\r\n" in r_gz
        assert b"Vary: Origin, Accept-Encoding\r\n" in r_gz
        gz_sep = r_gz.find(b"\r\n\r\n")
        gz_body = r_gz[gz_sep + 4 : -6] if r_gz.endswith(b"<OPEN>") else r_gz[gz_sep + 4 : -5]
        dec_oa = gzip.decompress(gz_body).decode("utf-8")
        assert '"openapi":"3.1.0"' in dec_oa and "/contract/{id}" in dec_oa
        r_gz_q0 = probe(18502, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip;q=0\r\n\r\n")
        assert r_gz_q0.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Encoding:" not in r_gz_q0 and b'"openapi":"3.1.0"' in r_gz_q0
        assert b"X-Content-Type-Options: nosniff\r\n" in r_opt
        assert b"X-Content-Type-Options: nosniff\r\n" in probe(18502, b"POST /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")

        # 13d. Security headers on 404 + custom on_error JSON response + wire error templates (400/413/431)
        assert b"X-Content-Type-Options: nosniff\r\n" in r_nf and b"Referrer-Policy: no-referrer\r\n" in r_nf
        r_err = probe(18502, b"GET /demo-err HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_err.startswith(b"HTTP/1.1 404 Not Found\r\n") and b"Content-Type: application/json\r\n" in r_err
        assert b'{"path":"/demo-err","error":"unknown host route"}' in r_err
        assert b"X-Content-Type-Options: nosniff\r\n" in probe(18502, b"GET /plaintext HTTP/1.1\r\n\r\n")
        assert b"X-Content-Type-Options: nosniff\r\n" in probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n10001\r\n")

        # 13e. Interrogate v0.2 live regressions:
        # - F1: malformed chunk-ext rejected with 400
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n5;foo=\"unterm\r\nhello\r\n0\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18502, b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0;===junk\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        # - F2: small-chunk valid <=64KiB body succeeds (200) and >64KiB chunked body returns 413 (not 431)
        chk_hdr = b"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n"
        r_f2_1b = probe(18502, chk_hdr + (b"1\r\na\r\n" * 25000) + b"0\r\n\r\n", timeout=2.0)
        assert r_f2_1b.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Length: 25000\r\n" in r_f2_1b
        r_f2_4b = probe(18502, chk_hdr + (b"4\r\nabcd\r\n" * 16384) + b"0\r\n\r\n", timeout=2.0)
        assert r_f2_4b.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Length: 65536\r\n" in r_f2_4b
        r_f2_over = probe(18502, chk_hdr + (b"4\r\nabcd\r\n" * 17500) + b"0\r\n\r\n", timeout=2.0)
        assert r_f2_over.startswith(b"HTTP/1.1 413 Payload Too Large\r\n")
        # - F3: bare-LF chunked terminators return 400 immediately (not 2s 408)
        t_lf = time.time()
        r_lf1 = probe(18502, chk_hdr + b"0\r\n\n", timeout=2.0)
        r_lf2 = probe(18502, chk_hdr + b"5\r\nhello\n", timeout=2.0)
        assert r_lf1.startswith(b"HTTP/1.1 400 ") and r_lf2.startswith(b"HTTP/1.1 400 ") and (time.time() - t_lf) < 1.0
        # - F4 & F13 & F17: percent-decoded /contract/%34%32?mode=%66ast, obs-text dup header 422, scalar HPP 422
        r_c_pct = probe(18502, b"GET /contract/%34%32?mode=%66ast HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Trace-Id: 550e8400-e29b-41d4-a716-446655440000\r\n\r\n")
        assert r_c_pct.startswith(b"HTTP/1.1 200 OK\r\n") and b"\r\n\r\n42:fast" in r_c_pct
        r_c_obs = probe(18502, b"GET /contract/7?mode=fast HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Trace-Id: 550e8400-e29b-41d4-a716-446655440000\r\nX-Trace-Id: bad-\xff\r\n\r\n")
        assert r_c_obs.startswith(b"HTTP/1.1 422 ")
        r_c_hpp = probe(18502, b"GET /contract/7?mode=fast&mode=safe HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Trace-Id: 550e8400-e29b-41d4-a716-446655440000\r\n\r\n")
        assert r_c_hpp.startswith(b"HTTP/1.1 422 ")
        # - F10: identity q-value preference beats lower-q gzip
        r_id_q = probe(18502, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: identity;q=1.0, gzip;q=0.1\r\n\r\n")
        assert r_id_q.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Encoding:" not in r_id_q
        # - F11: live static_dir 304 preserves weak ETag on compressible txt and omits Vary: Accept-Encoding on png
        tmp_304 = os.path.join(ROOT, ".tmp_verify_static")
        shutil.rmtree(tmp_304, ignore_errors=True)
        os.makedirs(tmp_304, exist_ok=True)
        try:
            with open(os.path.join(tmp_304, "doc.txt"), "w") as f:
                f.write("aortix-static-etag-consistency " * 80)
            with open(os.path.join(tmp_304, "pic.png"), "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"X" * 2000)
            r_d200 = probe(18502, b"GET /tmp-static/doc.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n")
            et_d = r_d200.split(b"ETag: ", 1)[1].split(b"\r\n", 1)[0]
            assert et_d.startswith(b'W/"')
            r_d304 = probe(18502, b"GET /tmp-static/doc.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\nIf-None-Match: " + et_d + b"\r\n\r\n")
            assert r_d304.startswith(b"HTTP/1.1 304 Not Modified\r\n") and (b"ETag: " + et_d + b"\r\n") in r_d304
            r_p200 = probe(18502, b"GET /tmp-static/pic.png HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n")
            et_p = r_p200.split(b"ETag: ", 1)[1].split(b"\r\n", 1)[0]
            r_p304 = probe(18502, b"GET /tmp-static/pic.png HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\nIf-None-Match: " + et_p + b"\r\n\r\n")
            assert r_p304.startswith(b"HTTP/1.1 304 Not Modified\r\n") and b"Accept-Encoding" not in r_p304
        finally:
            shutil.rmtree(tmp_304, ignore_errors=True)
        print("PASS 13: v0.2 live chunked POST + anti-smuggling + F1-F19 hardening, contract 422, gzip/304/identity-q, security headers, on_error")

        # Test 12 (F1 regression): pipelined burst > 2 * max_write_buf on both keep-alive and SHUT_WR
        for half_close in (False, True):
            s_burst = socket.create_connection(("127.0.0.1", 18502), timeout=2.0)
            s_burst.settimeout(1.0)
            req_burst = b"GET /static/router.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" * 80
            s_burst.sendall(req_burst)
            if half_close:
                s_burst.shutdown(socket.SHUT_WR)
            bdata = b""
            while True:
                try:
                    c = s_burst.recv(65536)
                    if not c:
                        break
                    bdata += c
                    if not half_close and bdata.count(b"HTTP/1.1 200 OK\r\n") >= 80:
                        break
                except socket.timeout:
                    break
            s_burst.close()
            got_200 = bdata.count(b"HTTP/1.1 200 OK\r\n")
            got_408 = bdata.count(b"HTTP/1.1 408 Request Timeout\r\n")
            assert got_200 == 80 and got_408 == 0, f"Burst (half_close={half_close}) failed: 200={got_200}, 408={got_408}"
        print("PASS 12: pipelined burst > 2*max_write_buf (80/80 on keep-alive and 80/80 on SHUT_WR, 0 stalls/drops)")

        # Idle timeout (demo sets idle_timeout_sec=2): silent socket must be closed within ~4s
        s_idle = socket.create_connection(("127.0.0.1", 18502), timeout=2.0)
        s_idle.settimeout(4.5)
        t_idle = time.time()
        chunk = s_idle.recv(16)
        dt_idle = time.time() - t_idle
        s_idle.close()
        assert chunk == b"", f"Expected EOF on idle timeout, got {chunk!r}"
        print(f"PASS 8: idle connection timeout closed silent socket in {dt_idle:.2f}s")

        # Slowloris defense (header_timeout_sec=2): 1-byte/sec trickle must receive 408 Request Timeout & close
        s_slow = socket.create_connection(("127.0.0.1", 18502), timeout=2.0)
        s_slow.settimeout(0.2)
        t_slow = time.time()
        slow_resp = b""
        for ch in [b"G", b"E", b"T", b" ", b"/"]:
            try:
                s_slow.sendall(ch)
            except OSError:
                break
            time.sleep(0.8)
            try:
                c = s_slow.recv(4096)
                if c:
                    slow_resp += c
                if c == b"" or b"408 Request Timeout" in slow_resp:
                    break
            except socket.timeout:
                pass
        if b"408 Request Timeout" not in slow_resp:
            s_slow.settimeout(2.0)
            try:
                slow_resp += s_slow.recv(4096)
            except (socket.timeout, OSError):
                pass
        dt_slow = time.time() - t_slow
        s_slow.close()
        assert slow_resp.startswith(b"HTTP/1.1 408 Request Timeout\r\n"), f"Slowloris not rejected: {slow_resp!r}"
        print(f"PASS 9: slowloris trickle rejected with 408 Request Timeout in {dt_slow:.2f}s")
    finally:
        stop_aortix(pd)

    # 3. Connection limit (cap mode: max_connections=2 on 1 worker)
    def open_ready_keepalive(port: int, timeout: float = 1.5) -> socket.socket:
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            s = None
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                s.settimeout(1.0)
                s.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                resp = s.recv(4096)
                if resp.startswith(b"HTTP/1.1 200 OK\r\n"):
                    return s
                s.close()
            except OSError as exc:
                last_err = exc
                if s is not None:
                    s.close()
            time.sleep(0.01)
        raise AssertionError(f"Failed to acquire live keep-alive slot on port {port} (last_err={last_err!r})")

    pc = start_aortix(18503, 1, "cap")
    try:
        # Deterministically acquire both allowed slots even if wait_port's probe FIN is still closing
        s1 = open_ready_keepalive(18503)
        s2 = open_ready_keepalive(18503)
        # 3rd concurrent socket must be closed immediately by max_connections=2
        s3 = socket.create_connection(("127.0.0.1", 18503), timeout=2.0)
        s3.settimeout(1.0)
        try:
            s3.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            r3 = s3.recv(4096)
        except OSError:
            r3 = b""
        s3.close()
        assert r3 == b"", f"Expected 3rd connection rejected, got {r3!r}"
        # Closing 1 active connection frees a slot deterministically
        s1.close()
        s4 = open_ready_keepalive(18503)
        s4.close()
        s2.close()
        print("PASS 10: max_connections=2 rejects 3rd socket and reclaims slot cleanly")
    finally:
        stop_aortix(pc)

    # 4. Graceful shutdown on SIGTERM (both 1-worker App.listen and 2-worker serve)
    for w_cnt, port in [(1, 18504), (2, 18505)]:
        pg = start_aortix(port, w_cnt, "static")
        try:
            idle_sock = socket.create_connection(("127.0.0.1", port), timeout=2.0)
            idle_sock.settimeout(2.0)
            idle_sock.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert idle_sock.recv(4096).startswith(b"HTTP/1.1 200 OK\r\n")
            # In-flight request (headers + half body) received before SIGTERM is finished, not dropped
            body = b'{"message":"bye"}'
            inflight = socket.create_connection(("127.0.0.1", port), timeout=3.0)
            inflight.sendall(
                f"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body[:5]
            )
            time.sleep(0.2)
            t0 = time.time()
            pg.terminate()
            time.sleep(0.3)
            inflight.sendall(body[5:])
            r_inflight = b""
            while True:
                c = inflight.recv(4096)
                if not c:
                    break
                r_inflight += c
            inflight.close()
            assert r_inflight.startswith(b"HTTP/1.1 200 OK\r\n") and b'"echoed":"bye"' in r_inflight, f"In-flight request dropped on {w_cnt}w SIGTERM: {r_inflight!r}"
            rc = pg.wait(timeout=3.0)
            dt = time.time() - t0
            idle_sock.close()
            assert rc == 0, f"Expected graceful exit code 0 for {w_cnt}w SIGTERM, got {rc}"
            assert dt < 2.0, f"Shutdown waited {dt:.2f}s after the in-flight request finished"
            print(f"PASS 11 ({w_cnt}w): graceful SIGTERM finished the in-flight request and exited rc=0 in {dt:.2f}s")
        finally:
            stop_aortix(pg)

    # 5. Live showcase examples smoke check (tasks_api + url_shortener)
    ex_tmp = tempfile.mkdtemp(prefix="aortix_ex_verify_")
    try:
        tasks_bin = resolve_example_bin("AORTIX_TASKS_BIN", "/tmp/aortix_tasks_api", "aortix_tasks_api.main", ex_tmp)
        url_bin = resolve_example_bin("AORTIX_URL_BIN", "/tmp/aortix_url_shortener", "aortix_url_shortener.main", ex_tmp)

        db_path = os.path.join(ex_tmp, "tasks.json")
        pt = start_cmd([tasks_bin, "127.0.0.1:18506", db_path], 18506)
        try:
            cb = b'{"title":"ship v0.2"}'
            r_cr = probe(18506, f"POST /api/v1/tasks HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(cb)}\r\n\r\n".encode() + cb)
            assert r_cr.startswith(b"HTTP/1.1 201 Created\r\n") and b'"title":"ship v0.2"' in r_cr
            assert probe(18506, b"GET /api/v1/tasks/1 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 200 OK\r\n")
            assert probe(18506, b"GET /api/v1/tasks/18446744073709551616 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 422 ")
            assert probe(18506, b"GET /api/v1/tasks/18446744073709551615 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
            assert probe(18506, b"GET /api/v1/tasks?done=true&done=false HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 422 ")
            r_oa = probe(18506, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n")
            assert r_oa.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Encoding: gzip\r\n" in r_oa and b"X-Content-Type-Options: nosniff\r\n" in r_oa
            pt.terminate()
            assert pt.wait(timeout=3.0) == 0
        finally:
            stop_aortix(pt)

        pu = start_cmd([url_bin, "127.0.0.1:18507"], 18507)
        try:
            lb = b'{"url":"https://example.com","code":"home"}'
            r_lb = probe(18507, f"POST /api/links HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(lb)}\r\n\r\n".encode() + lb)
            assert r_lb.startswith(b"HTTP/1.1 201 Created\r\n")
            r_red = probe(18507, b"GET /%68ome HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_red.startswith(b"HTTP/1.1 302 Found\r\n") and b"Location: https://example.com\r\n" in r_red
            r_st = probe(18507, b"GET /api/links/%68ome HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_st.startswith(b"HTTP/1.1 200 OK\r\n") and b'"clicks":1' in r_st
            pu.terminate()
            assert pu.wait(timeout=3.0) == 0
        finally:
            stop_aortix(pu)
        print("PASS 14: live showcase examples (tasks_api 422/HPP/gzip/SIGTERM + url_shortener %68ome redirect/stats/SIGTERM)")

        # 6. Live v0.3 Chunked Response Streaming & Native SSE Pub/Sub (PASS 15 & PASS 16)
        def decode_http_chunked(body: bytes) -> tuple[bytes, bool]:
            out = bytearray()
            pos = 0
            n = len(body)
            while pos < n:
                crlf = body.find(b"\r\n", pos)
                if crlf < 0:
                    return bytes(out), False
                size = int(body[pos:crlf].split(b";", 1)[0].strip(), 16)
                pos = crlf + 2
                if size == 0:
                    return bytes(out), body[pos : pos + 2] == b"\r\n"
                if pos + size + 2 > n:
                    return bytes(out), False
                out.extend(body[pos : pos + size])
                assert body[pos + size : pos + size + 2] == b"\r\n", f"Missing chunk CRLF at {pos + size}"
                pos += size + 2
            return bytes(out), False

        def recv_until(sock: socket.socket, needle: bytes, timeout: float = 3.0) -> bytes:
            sock.settimeout(timeout)
            buf = b""
            deadline = time.time() + timeout
            while needle not in buf and time.time() < deadline:
                try:
                    c = sock.recv(65536)
                    if not c:
                        break
                    buf += c
                except socket.timeout:
                    break
            return buf

        def recv_to_eof(sock: socket.socket, timeout: float = 3.0) -> tuple[bytes, bool]:
            buf = bytearray()
            deadline = time.time() + timeout
            while True:
                rem = deadline - time.time()
                if rem <= 0:
                    return bytes(buf), False
                sock.settimeout(min(rem, 0.5))
                try:
                    c = sock.recv(65536)
                    if not c:
                        return bytes(buf), True
                    buf.extend(c)
                except (ConnectionResetError, BrokenPipeError):
                    return bytes(buf), True
                except socket.timeout:
                    if time.time() >= deadline:
                        return bytes(buf), False

        # PASS 15: Chunked streaming, incremental pull generator, pipelined keep-alive reuse, HTTP/1.0 fallback, HEAD, gzip guard
        ps15 = start_aortix(18508, 2, "demo")
        try:
            # 15a. Pre-chunked NDJSON + keep-alive reuse with follow-up GET on same socket
            with socket.create_connection(("127.0.0.1", 18508), timeout=2.0) as s:
                s.sendall(
                    b"GET /stream/chunks HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n"
                    b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                )
                data = recv_until(s, b"Hello, World!", timeout=2.0)
            sep1 = data.find(b"\r\n\r\n")
            assert sep1 > 0
            hdr1 = data[:sep1]
            assert hdr1.startswith(b"HTTP/1.1 200 OK\r\n")
            assert b"Transfer-Encoding: chunked" in hdr1
            assert b"Content-Length:" not in hdr1 and b"Content-Encoding:" not in hdr1
            term_idx = data.find(b"0\r\n\r\n", sep1 + 4)
            assert term_idx > 0
            dec1, done1 = decode_http_chunked(data[sep1 + 4 : term_idx + 5])
            assert done1 and dec1 == b'{"seq":1}\n{"seq":2}\n{"seq":3}\n', f"Bad chunked body: {dec1!r}"
            second_resp = data[term_idx + 5 :]
            assert second_resp.startswith(b"HTTP/1.1 200 OK\r\n") and b"Hello, World!" in second_resp

            # 15b. HTTP/1.0 fallback: NO Transfer-Encoding, raw body, Connection: close + EOF
            r10 = probe(18508, b"GET /stream/chunks HTTP/1.0\r\nConnection: keep-alive\r\n\r\n")
            assert r10.startswith(b"HTTP/1.1 200 OK\r\n") and b"Transfer-Encoding:" not in r10
            assert b"Connection: close\r\n" in r10 and r10.endswith(b'\r\n\r\n{"seq":1}\n{"seq":2}\n{"seq":3}\n<EOF>')

            # 15c. Large incremental pull generator (1200 lines > 1 batch) + pipelined keep-alive follow-up + HEAD
            with socket.create_connection(("127.0.0.1", 18508), timeout=2.0) as s:
                s.sendall(
                    b"GET /stream/pull/1200 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                    b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                )
                pdata = recv_until(s, b"Hello, World!", timeout=3.0)
            psep = pdata.find(b"\r\n\r\n")
            pterm = pdata.find(b"0\r\n\r\n", psep + 4)
            assert psep > 0 and pterm > 0
            pdec, pdone = decode_http_chunked(pdata[psep + 4 : pterm + 5])
            assert pdone and pdec.startswith(b"line-0\n") and pdec.endswith(b"line-1199\n")
            assert pdec.count(b"\n") == 1200 and b"Hello, World!" in pdata[pterm + 5 :]

            r_phead = probe(18508, b"HEAD /stream/pull/10 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_phead.startswith(b"HTTP/1.1 200 OK\r\n") and r_phead.endswith(b"\r\n\r\n<OPEN>")

            # 15d. Generated finite SSE stream
            rsg = probe(18508, b"GET /stream/sse-gen/3 HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n")
            ssep = rsg.find(b"\r\n\r\n")
            assert ssep > 0 and b"Content-Type: text/event-stream\r\n" in rsg[:ssep] and b"Content-Encoding:" not in rsg[:ssep]
            sg_body = rsg[ssep + 4 : -6] if rsg.endswith(b"<OPEN>") else rsg[ssep + 4 : -5]
            sg_dec, sg_done = decode_http_chunked(sg_body)
            assert sg_done and b"event: token\nid: 3\ndata: tok-2\n\n" in sg_dec
            print("PASS 15: live chunked streaming, 1200-chunk pull generator + keep-alive reuse, HTTP/1.0 fallback, HEAD, finite SSE gen")

            # PASS 16a: Live 2-worker SSE pub/sub, Last-Event-ID replay, 1s heartbeat, auth 401, slow-consumer eviction, clean SIGTERM 0\r\n\r\n
            # Unauthorized /private/events -> 401 (never opens SSE)
            assert probe(18508, b"GET /private/events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 401 ")

            # Open 2 live SSE subscribers on topic "chat" across 2 workers (round-robin puts one on worker 0 and one on worker 1)
            sub1 = socket.create_connection(("127.0.0.1", 18508), timeout=2.0)
            sub2 = socket.create_connection(("127.0.0.1", 18508), timeout=2.0)
            try:
                sub1.sendall(b"GET /events/chat HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                sub2.sendall(b"GET /events/chat HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                init1 = recv_until(sub1, b"event: connected\ndata: chat\n\n", timeout=2.0)
                init2 = recv_until(sub2, b"event: connected\ndata: chat\n\n", timeout=2.0)
                assert b"Content-Type: text/event-stream\r\n" in init1 and b"retry: 1500\n\n" in init1
                assert b"event: connected\ndata: chat\n\n" in init2

                # Publish 2 live events over separate HTTP requests (hitting different workers!)
                for msg in [b"hello-w1", b"hello-w2"]:
                    rpub = probe(
                        18508,
                        f"POST /events/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(msg)}\r\n\r\n".encode() + msg,
                    )
                    assert rpub.startswith(b"HTTP/1.1 202 ")

                got1 = recv_until(sub1, b"hello-w2", timeout=2.0)
                got2 = recv_until(sub2, b"hello-w2", timeout=2.0)
                assert b"data: hello-w1\n\n" in got1 and b"data: hello-w2\n\n" in got1, f"sub1 missed cross-worker events: {got1!r}"
                assert b"data: hello-w1\n\n" in got2 and b"data: hello-w2\n\n" in got2, f"sub2 missed cross-worker events: {got2!r}"

                # Heartbeat (: keepalive\n\n) arrives within ~2.5s when stream is quiet (demo sets sse_heartbeat_sec=1)
                hb = recv_until(sub1, b": keepalive\n\n", timeout=2.8)
                assert b": keepalive\n\n" in hb, f"Missing SSE heartbeat: {hb!r}"

                # Extract id of first event and verify Last-Event-ID replay on a fresh subscriber
                m_id = re.search(rb"id: (\d+)\ndata: hello-w1\n\n", got1)
                assert m_id, f"Missing monotonic id in SSE event: {got1!r}"
                first_id = m_id.group(1)
                sub_rep = socket.create_connection(("127.0.0.1", 18508), timeout=2.0)
                try:
                    sub_rep.sendall(
                        b"GET /events/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nLast-Event-ID: " + first_id + b"\r\n\r\n"
                    )
                    rep_data = recv_until(sub_rep, b"hello-w2", timeout=2.0)
                    assert b"data: hello-w2\n\n" in rep_data and b"hello-w1" not in rep_data, f"Bad Last-Event-ID replay: {rep_data!r}"
                finally:
                    sub_rep.close()

                # Slow-consumer backpressure eviction (demo sets max_sse_write_buf=16384):
                # open subscriber with tiny SO_RCVBUF and never read; flood > 9 MiB (exceeds Linux loopback autotuned wmem/rmem too)
                slow_s = socket.socket()
                slow_s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                slow_s.settimeout(2.0)
                slow_s.connect(("127.0.0.1", 18508))
                try:
                    slow_s.sendall(b"GET /events/flood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                    time.sleep(0.1)
                    chunk_payload = b"X" * 16000
                    flood_req = f"POST /events/flood HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(chunk_payload)}\r\n\r\n".encode() + chunk_payload
                    with socket.create_connection(("127.0.0.1", 18508), timeout=2.0) as pub_s:
                        pub_s.settimeout(2.0)
                        for _ in range(600):
                            pub_s.sendall(flood_req)
                            assert pub_s.recv(4096).startswith(b"HTTP/1.1 202 ")
                    # Drain slow_s kernel buffer with a hard wall-clock deadline and verify server closed it (EOF/RST)
                    _, got_eof = recv_to_eof(slow_s, timeout=3.0)
                    assert got_eof, "Slow SSE consumer was not evicted by backpressure cap"
                finally:
                    slow_s.close()

                # Graceful SIGTERM on 2-worker server with active open SSE streams sends clean 0\r\n\r\n and exits rc=0
                t_sig = time.time()
                ps15.terminate()
                tail1, eof1 = recv_to_eof(sub1, timeout=3.0)
                rc15 = ps15.wait(timeout=3.0)
                assert eof1, f"sub1 did not reach EOF on 2w SIGTERM: {tail1[-80:]!r}"
                assert rc15 == 0, f"Expected rc=0 on 2w SIGTERM with open SSE, got {rc15}"
                assert tail1.endswith(b"0\r\n\r\n"), f"Expected clean RFC 9112 chunk terminator on SSE SIGTERM, got {tail1!r}"
                assert (time.time() - t_sig) < 2.5
            finally:
                sub1.close()
                sub2.close()
        finally:
            stop_aortix(ps15)

        # PASS 16b: Live showcase example aortix_live_events (1-worker + background fork ticker + OpenAPI SSE + clean SIGTERM 0\r\n\r\n)
        live_bin = resolve_example_bin("AORTIX_LIVE_EVENTS_BIN", "/tmp/aortix_live_events", "aortix_live_events.main", ex_tmp)
        pl = start_cmd([live_bin, "127.0.0.1:18509", "120"], 18509)
        try:
            r_loa = probe(18509, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            r_ldocs = probe(18509, b"GET /docs HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            validate_openapi_31_and_scalar(r_loa, r_ldocs)
            assert b"text/event-stream" in r_loa

            # Subscribe to background-ticker topic "ticks" and receive live events pushed from forked Blood task
            st_sock = socket.create_connection(("127.0.0.1", 18509), timeout=2.0)
            try:
                st_sock.sendall(b"GET /api/rooms/ticks/events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                tdata = recv_until(st_sock, b"event: tick\n", timeout=2.5)
                assert b"event: connected\ndata: ticks\n\n" in tdata and b"event: tick\n" in tdata, f"Background ticker missing: {tdata!r}"

                # Verify /api/rooms/ticks/stats reports subscribers=1
                rst = probe(18509, b"GET /api/rooms/ticks/stats HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                assert b'"subscribers":1' in rst, f"Expected 1 live subscriber: {rst!r}"

                # Graceful SIGTERM closes open SSE stream with 0\r\n\r\n and joins background fork cleanly (rc=0)
                pl.terminate()
                ttail, teof = recv_to_eof(st_sock, timeout=3.0)
                assert teof, f"live_events SSE did not reach EOF on SIGTERM: {ttail[-80:]!r}"
                assert ttail.endswith(b"0\r\n\r\n"), f"Expected clean 0\\r\\n\\r\\n on 1w SIGTERM, got {ttail!r}"
                assert pl.wait(timeout=3.0) == 0
            finally:
                st_sock.close()
        finally:
            stop_aortix(pl)
        print("PASS 16: live SSE 2w cross-worker pub/sub, Last-Event-ID replay, heartbeat, slow-consumer eviction, clean SIGTERM 0\\r\\n\\r\\n, and live_events background fork ticker")

        # PASS 17: v0.3 interrogate hardening — newline-bomb protection, SSE SHUT_WR clean 0\r\n\r\n + zero replay drop,
        # HTTP/1.0/close pipelining isolation, chunked POST->SSE, and mid-stream pull SIGTERM clean termination
        ps17 = start_aortix(18510, 2, "demo")
        try:
            # 17a. Single valid 40KB newline-only POST (202 Accepted) does not kill healthy SSE subscribers
            sub_h = socket.create_connection(("127.0.0.1", 18510), timeout=2.0)
            try:
                sub_h.sendall(b"GET /events/bomb HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                init_h = recv_until(sub_h, b"event: connected\ndata: bomb\n\n", timeout=2.0)
                assert b"event: connected\ndata: bomb\n\n" in init_h
                with socket.create_connection(("127.0.0.1", 18510), timeout=2.0) as pub_h:
                    pub_h.settimeout(2.0)
                    nl40 = b"\n" * 40000
                    pub_h.sendall(
                        f"POST /events/bomb HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(nl40)}\r\n\r\n".encode()
                        + nl40
                    )
                    r_bomb = pub_h.recv(4096)
                    assert r_bomb.startswith(b"HTTP/1.1 202 Accepted\r\n"), f"Expected 202 Accepted, got {r_bomb!r}"
                    pub_h.sendall(b"POST /events/bomb HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 11\r\n\r\nstill-alive")
                    assert pub_h.recv(4096).startswith(b"HTTP/1.1 202 Accepted\r\n")
                got_h = recv_until(sub_h, b"data: still-alive\n\n", timeout=2.0)
                assert b"data: still-alive\n\n" in got_h, f"Healthy subscriber killed by newline bomb: {got_h!r}"
            finally:
                sub_h.close()

            # 17b. HTTP/1.1 SSE + SHUT_WR half-close drains all queued Last-Event-ID replay events and terminates with 0\r\n\r\n
            with socket.create_connection(("127.0.0.1", 18510), timeout=2.0) as pub_r:
                pub_r.settimeout(2.0)
                pub_r.sendall(b"POST /events/half HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 6\r\n\r\nanchor")
                assert pub_r.recv(4096).startswith(b"HTTP/1.1 202 Accepted\r\n")
                chunk1k = b"H" * 1000
                r1k = f"POST /events/half HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(chunk1k)}\r\n\r\n".encode() + chunk1k
                for _ in range(10):
                    pub_r.sendall(r1k)
                    assert pub_r.recv(4096).startswith(b"HTTP/1.1 202 Accepted\r\n")
            sub_anchor = socket.create_connection(("127.0.0.1", 18510), timeout=2.0)
            try:
                sub_anchor.sendall(b"GET /events/half HTTP/1.1\r\nHost: 127.0.0.1\r\nLast-Event-ID: 2\r\n\r\n")
                sub_anchor.shutdown(socket.SHUT_WR)
                sub_anchor.settimeout(2.0)
                hdata = b""
                while True:
                    c = sub_anchor.recv(65536)
                    if not c:
                        break
                    hdata += c
            finally:
                sub_anchor.close()
            assert hdata.endswith(b"0\r\n\r\n"), f"SSE SHUT_WR missing 0\\r\\n\\r\\n: {hdata[-40:]!r}"
            ev_cnt = hdata.count(b"event: message\n")
            assert ev_cnt == 10, f"SSE SHUT_WR dropped replay events: count={ev_cnt}"

            # 17c. HTTP/1.0 pull + Connection: keep-alive + pipeline closes after stream; chunked POST -> live SSE
            with socket.create_connection(("127.0.0.1", 18510), timeout=2.0) as s10:
                s10.sendall(
                    b"GET /stream/pull/10 HTTP/1.0\r\nConnection: keep-alive\r\n\r\n"
                    b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                )
                s10.settimeout(1.5)
                d10 = b""
                while True:
                    c = s10.recv(4096)
                    if not c:
                        break
                    d10 += c
            assert b"Transfer-Encoding:" not in d10 and b"Connection: close\r\n" in d10 and b"Hello, World!" not in d10

            sub_cp = socket.create_connection(("127.0.0.1", 18510), timeout=2.0)
            try:
                sub_cp.sendall(b"GET /events/chkpub HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept-Encoding: gzip\r\n\r\n")
                init_cp = recv_until(sub_cp, b"event: connected", timeout=2.0)
                assert b"Content-Encoding:" not in init_cp
                with socket.create_connection(("127.0.0.1", 18510), timeout=2.0) as pub_cp:
                    pub_cp.sendall(
                        b"POST /events/chkpub HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n"
                        b"5\r\nchunk\r\n6\r\n-hello\r\n0\r\n\r\n"
                    )
                    assert pub_cp.recv(4096).startswith(b"HTTP/1.1 202 Accepted\r\n")
                got_cp = recv_until(sub_cp, b"data: chunk-hello\n\n", timeout=2.0)
                assert b"data: chunk-hello\n\n" in got_cp
            finally:
                sub_cp.close()

            # 17d. Mid-stream paused pull generator + SIGTERM sends clean 0\r\n\r\n and exits rc=0
            s_pull = socket.socket()
            s_pull.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            s_pull.settimeout(2.5)
            s_pull.connect(("127.0.0.1", 18510))
            try:
                s_pull.sendall(b"GET /stream/pull/4000 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                tail_p = s_pull.recv(128)
                ps17.terminate()
                rest_p, eof_p = recv_to_eof(s_pull, timeout=3.0)
                tail_p += rest_p
                assert eof_p, f"Pull stream did not reach EOF on SIGTERM: {tail_p[-40:]!r}"
                assert ps17.wait(timeout=3.0) == 0
                assert tail_p.endswith(b"0\r\n\r\n"), f"Pull mid-stream SIGTERM missing 0\\r\\n\\r\\n: {tail_p[-40:]!r}"
            finally:
                s_pull.close()
        finally:
            stop_aortix(ps17)
        print("PASS 17: v0.3 interrogate hardening (newline-bomb survival, SSE SHUT_WR 0\\r\\n\\r\\n + replay integrity, HTTP/1.0 isolation, chunked POST->SSE, pull SIGTERM)")

        # 18. v0.4 live Production API & Uploads suite: Request-Id, per-conn RateLimit 429, Auth/Cookie/IP, Multipart upload, Range 206/416
        ps18 = start_aortix(18518, 1, "demo")
        try:
            def send_close(payload: bytes) -> bytes:
                with socket.create_connection(("127.0.0.1", 18518), timeout=2.0) as sc:
                    sc.settimeout(2.0)
                    sc.sendall(payload)
                    chunks = []
                    while True:
                        c = sc.recv(65536)
                        if not c:
                            break
                        chunks.append(c)
                    return b"".join(chunks)

            # 18a. X-Request-Id echo & anti-injection + Auth + Client-IP + __Host- Cookie
            r_auth = send_close(
                b"GET /v4/auth HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Authorization: Bearer tok_live_1\r\n"
                b"X-Forwarded-For: 1.2.3.4, 203.0.113.9\r\n"
                b"X-Request-Id: req-live-99\r\n"
                b"Connection: close\r\n\r\n",
            )
            assert r_auth.startswith(b"HTTP/1.1 200 OK\r\n"), r_auth
            assert b"x-request-id: req-live-99\r\n" in r_auth, r_auth
            assert b"Set-Cookie: __Host-demo=ok; Path=/; Secure; HttpOnly; SameSite=Lax\r\n" in r_auth, r_auth
            assert b"tok=tok_live_1" in r_auth and b"ip=203.0.113.9" in r_auth and b"rid=req-live-99" in r_auth, r_auth

            # 18b. Live per-connection GCRA rate limiter (2 allowed on conn 1 -> 3rd gets 429; conn 2 gets fresh bucket)
            with socket.create_connection(("127.0.0.1", 18518), timeout=2.0) as srl1:
                def req_one(sock):
                    sock.sendall(b"GET /v4-limited/ping HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                    buf = b""
                    while b"\r\n\r\n" not in buf:
                        buf += sock.recv(4096)
                    h, b_part = buf.split(b"\r\n\r\n", 1)
                    cl = 0
                    for ln in h.split(b"\r\n"):
                        if ln.lower().startswith(b"content-length:"):
                            cl = int(ln.split(b":", 1)[1].strip())
                    while len(b_part) < cl:
                        b_part += sock.recv(4096)
                    return h, b_part[:cl]

                h1, _ = req_one(srl1)
                h2, _ = req_one(srl1)
                h3, _ = req_one(srl1)
                assert h1.startswith(b"HTTP/1.1 200 OK") and b"RateLimit-Remaining: 1" in h1, h1
                assert h2.startswith(b"HTTP/1.1 200 OK") and b"RateLimit-Remaining: 0" in h2, h2
                assert h3.startswith(b"HTTP/1.1 429 Too Many Requests") and b"Retry-After:" in h3, h3
            r_rl_conn2 = send_close(b"GET /v4-limited/ping HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            assert r_rl_conn2.startswith(b"HTTP/1.1 200 OK\r\n") and b"RateLimit-Remaining: 1" in r_rl_conn2, r_rl_conn2

            # 18c. Live multipart/form-data binary upload + filename sanitization + 413 cap
            mp_payload = (
                b"--aortixBnd\r\n"
                b"Content-Disposition: form-data; name=\"note\"\r\n\r\nhello-v4\r\n"
                b"--aortixBnd\r\n"
                b"Content-Disposition: form-data; name=\"file\"; filename=\"../../evil/pic.bin\"\r\n"
                b"Content-Type: application/octet-stream\r\n\r\n"
                b"\x00\x01\x02\xfe\xff\r\n"
                b"--aortixBnd--\r\n"
            )
            r_mp = send_close(
                f"POST /v4/upload HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: multipart/form-data; boundary=aortixBnd\r\nContent-Length: {len(mp_payload)}\r\nConnection: close\r\n\r\n".encode()
                + mp_payload,
            )
            assert r_mp.startswith(b"HTTP/1.1 200 OK\r\n") and r_mp.endswith(b"note=hello-v4 file=pic.bin:5"), r_mp

            big_mp = (
                b"--aortixBnd\r\n"
                b"Content-Disposition: form-data; name=\"file\"; filename=\"big.bin\"\r\n\r\n"
                + (b"X" * 1500)
                + b"\r\n--aortixBnd--\r\n"
            )
            r_mp_big = send_close(
                f"POST /v4/upload HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: multipart/form-data; boundary=aortixBnd\r\nContent-Length: {len(big_mp)}\r\nConnection: close\r\n\r\n".encode()
                + big_mp,
            )
            assert r_mp_big.startswith(b"HTTP/1.1 413 Payload Too Large\r\n"), r_mp_big

            # 18d. Live Range (206 / 416 / If-Range / multi-range fallback / gzip skip on 206) on /pkg-file (workspace.blood)
            with open(os.path.join(ROOT, "workspace.blood"), "rb") as wsf:
                ws_bytes = wsf.read()
            r_full = send_close(b"GET /pkg-file HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            assert r_full.startswith(b"HTTP/1.1 200 OK\r\n") and b"Accept-Ranges: bytes\r\n" in r_full
            etag_line = [ln for ln in r_full.split(b"\r\n\r\n", 1)[0].split(b"\r\n") if ln.lower().startswith(b"etag:")][0]
            strong_etag = etag_line.split(b":", 1)[1].strip()

            r_rng = send_close(
                b"GET /pkg-file HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=0-8\r\nAccept-Encoding: gzip\r\nConnection: close\r\n\r\n",
            )
            assert r_rng.startswith(b"HTTP/1.1 206 Partial Content\r\n"), r_rng
            assert f"Content-Range: bytes 0-8/{len(ws_bytes)}\r\n".encode() in r_rng, r_rng
            assert b"Content-Encoding: gzip" not in r_rng
            assert r_rng.split(b"\r\n\r\n", 1)[1] == ws_bytes[:9]

            r_weak = send_close(
                b"GET /pkg-file HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=0-8\r\nIf-Range: W/" + strong_etag + b"\r\nConnection: close\r\n\r\n",
            )
            assert r_weak.startswith(b"HTTP/1.1 200 OK\r\n"), r_weak

            r_416 = send_close(
                b"GET /pkg-file HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=999999-\r\nConnection: close\r\n\r\n",
            )
            assert r_416.startswith(b"HTTP/1.1 416 Range Not Satisfiable\r\n"), r_416
            assert f"Content-Range: bytes */{len(ws_bytes)}\r\n".encode() in r_416, r_416
        finally:
            stop_aortix(ps18)

        # 18e. Multi-worker (2w) shared global rate limit enforces exact burst=2 across all workers (not 2*workers)
        ps18_2w = start_aortix(18519, 2, "demo")
        try:
            statuses_2w = []
            for _ in range(5):
                with socket.create_connection(("127.0.0.1", 18519), timeout=2.0) as sc2:
                    sc2.settimeout(2.0)
                    sc2.sendall(b"GET /v4-global-rl/ping HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                    resp = sc2.recv(4096)
                    statuses_2w.append(int(resp.split(b" ", 2)[1]))
            assert statuses_2w == [200, 200, 429, 429, 429], f"2w global rate limit mismatch: {statuses_2w}"
        finally:
            stop_aortix(ps18_2w)
        print("PASS 18: v0.4 live Production API & Uploads (X-Request-Id, Bearer/IP/__Host- Cookie, 1w/2w shared GCRA 429, multipart upload + 413, Range 206/416 + If-Range)")

        # 19. Live showcase example: notes_sqlite (bsqlite disk persistence + FTS5 search + Schema 422 + SIGTERM)
        notes_bin = resolve_example_bin("AORTIX_NOTES_BIN", "/tmp/aortix_notes_sqlite", "aortix_notes_sqlite.main", ex_tmp)
        notes_db = os.path.join(ex_tmp, "notes.db")
        pn1 = start_cmd([notes_bin, "127.0.0.1:18520", notes_db], 18520)
        try:
            assert probe(18520, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 200 OK\r\n")
            nb_bad = b'{"title":"","body":"x"}'
            assert probe(
                18520,
                f"POST /api/v1/notes HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: {len(nb_bad)}\r\n\r\n".encode() + nb_bad,
            ).startswith(b"HTTP/1.1 422 ")
            nb = b'{"title":"Zero-FFI SQLite","body":"Full text search powered by bsqlite FTS5","tag":"db"}'
            r_nc = probe(
                18520,
                f"POST /api/v1/notes HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: {len(nb)}\r\n\r\n".encode() + nb,
            )
            assert r_nc.startswith(b"HTTP/1.1 201 Created\r\n") and b"Zero-FFI SQLite" in r_nc, r_nc
            r_ns = probe(18520, b"GET /api/v1/notes/search?q=bsqlite HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_ns.startswith(b"HTTP/1.1 200 OK\r\n") and b'"count":1' in r_ns and b"Zero-FFI SQLite" in r_ns, r_ns
            pn1.terminate()
            assert pn1.wait(timeout=3.0) == 0
        finally:
            stop_aortix(pn1)
        # Re-open persisted disk database and confirm note + FTS5 index survived restart
        pn2 = start_cmd([notes_bin, "127.0.0.1:18520", notes_db], 18520)
        try:
            r_ns2 = probe(18520, b"GET /api/v1/notes/search?q=bsqlite HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_ns2.startswith(b"HTTP/1.1 200 OK\r\n") and b'"count":1' in r_ns2 and b"Zero-FFI SQLite" in r_ns2, r_ns2
            pn2.terminate()
            assert pn2.wait(timeout=3.0) == 0
        finally:
            stop_aortix(pn2)
        print("PASS 19: live notes_sqlite (bsqlite disk persistence across restart, FTS5 search, Schema 422, graceful SIGTERM)")

        # 20. Live v0.5 RFC 6455 Native WebSockets (1w protocol compliance + 2w cross-worker room pub/sub + SIGTERM 1001)
        chat_bin = resolve_example_bin("AORTIX_LIVE_CHAT_BIN", "/tmp/aortix_live_chat", "aortix_live_chat.main", ex_tmp)

        def ws_mask_frame(opcode: int, payload: bytes, fin: bool = True, masked: bool = True, mask_key: bytes = b"\x37\xfa\x21\x3d") -> bytes:
            b0 = (0x80 if fin else 0) | (opcode & 0x0F)
            n = len(payload)
            mbit = 0x80 if masked else 0
            if n < 126:
                hdr = bytes([b0, mbit | n])
            elif n <= 65535:
                hdr = bytes([b0, mbit | 126]) + struct.pack("!H", n)
            else:
                hdr = bytes([b0, mbit | 127]) + struct.pack("!Q", n)
            if not masked:
                return hdr + payload
            body = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
            return hdr + mask_key + body

        def ws_recv_exact(sock: socket.socket, buf: bytearray, n: int) -> bytes:
            while len(buf) < n:
                chunk = sock.recv(65536)
                if not chunk:
                    raise EOFError(f"unexpected EOF waiting for {n} bytes (have {len(buf)})")
                buf.extend(chunk)
            out = bytes(buf[:n])
            del buf[:n]
            return out

        def ws_recv_frame(sock: socket.socket, buf: bytearray):
            h = ws_recv_exact(sock, buf, 2)
            fin = (h[0] & 0x80) != 0
            opcode = h[0] & 0x0F
            masked = (h[1] & 0x80) != 0
            assert not masked, f"server frame MUST NOT be masked: {h!r}"
            ln = h[1] & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", ws_recv_exact(sock, buf, 2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", ws_recv_exact(sock, buf, 8))[0]
            payload = ws_recv_exact(sock, buf, ln) if ln else b""
            return fin, opcode, payload

        def ws_connect(port: int, path: str, extra_headers: str = "", pipelined: bytes = b""):
            key = "dGhlIHNhbXBsZSBub25jZQ=="
            expected_accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            req = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"{extra_headers}\r\n"
            ).encode() + pipelined
            s = socket.create_connection(("127.0.0.1", port), timeout=3.0)
            s.settimeout(3.0)
            s.sendall(req)
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    raise EOFError(f"EOF during WS handshake: {bytes(buf)!r}")
                buf.extend(chunk)
            idx = buf.index(b"\r\n\r\n")
            head = bytes(buf[:idx + 4])
            del buf[:idx + 4]
            return s, head, buf, expected_accept

        # 20a. 1-worker RFC 6455 protocol compliance: auth, 426, pipelined frame, binary, fragmentation + interleaved ping, 1002/1007/1009, server close
        pw1 = start_cmd([chat_bin, "18521", "1"], 18521)
        try:
            # Unauthorized upgrade blocked by .before guard
            s401, h401, _, _ = ws_connect(18521, "/secure/ws")
            s401.close()
            assert h401.startswith(b"HTTP/1.1 401 Unauthorized\r\n"), h401

            # Wrong version -> 426 Upgrade Required with Sec-WebSocket-Version: 13
            r426 = probe(
                18521,
                b"GET /ws/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 8\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n",
            )
            assert r426.startswith(b"HTTP/1.1 426 ") and b"Sec-WebSocket-Version: 13\r\n" in r426, r426

            # Authorized upgrade with subprotocol + initial on_open frame
            sa, ha, ba, acc = ws_connect(18521, "/secure/ws", "X-Ws-Token: secret\r\n")
            try:
                assert ha.startswith(b"HTTP/1.1 101 Switching Protocols\r\n"), ha
                assert f"Sec-WebSocket-Accept: {acc}\r\n".encode() in ha, ha
                assert b"Sec-WebSocket-Protocol: aortix.v1\r\n" in ha, ha
                assert ws_recv_frame(sa, ba) == (True, 1, b"ready:echo")
            finally:
                sa.close()

            # Pipelined text frame in upgrade packet + 300B binary + fragmented text with interleaved Ping + /close (1000)
            pipe_frame = ws_mask_frame(1, b"pipe-hello")
            se, he, be, _ = ws_connect(18521, "/ws/echo", pipelined=pipe_frame)
            try:
                assert he.startswith(b"HTTP/1.1 101 Switching Protocols\r\n"), he
                assert ws_recv_frame(se, be) == (True, 1, b"ready:echo")
                assert ws_recv_frame(se, be) == (True, 1, b"echo:pipe-hello")

                bin300 = bytes((i * 7) & 0xFF for i in range(300))
                se.sendall(ws_mask_frame(2, bin300))
                assert ws_recv_frame(se, be) == (True, 2, bin300)

                se.sendall(
                    ws_mask_frame(1, b"frag1-", fin=False)
                    + ws_mask_frame(9, b"ping-mid", fin=True)
                    + ws_mask_frame(0, b"frag2-", fin=False)
                    + ws_mask_frame(0, b"frag3", fin=True)
                )
                assert ws_recv_frame(se, be) == (True, 10, b"ping-mid")
                assert ws_recv_frame(se, be) == (True, 1, b"echo:frag1-frag2-frag3")

                se.sendall(ws_mask_frame(1, b"/close"))
                fin, op, pl = ws_recv_frame(se, be)
                assert fin and op == 8 and struct.unpack("!H", pl[:2])[0] == 1000 and pl[2:] == b"bye", (fin, op, pl)
            finally:
                se.close()

            # Protocol error 1002: unmasked client frame
            s_unm, _, b_unm, _ = ws_connect(18521, "/ws/echo")
            try:
                assert ws_recv_frame(s_unm, b_unm) == (True, 1, b"ready:echo")
                s_unm.sendall(ws_mask_frame(1, b"bad", masked=False))
                fin, op, pl = ws_recv_frame(s_unm, b_unm)
                assert fin and op == 8 and struct.unpack("!H", pl[:2])[0] == 1002, (fin, op, pl)
            finally:
                s_unm.close()

            # Protocol error 1007: invalid UTF-8 text frame
            s_u7, _, b_u7, _ = ws_connect(18521, "/ws/echo")
            try:
                assert ws_recv_frame(s_u7, b_u7) == (True, 1, b"ready:echo")
                s_u7.sendall(ws_mask_frame(1, b"\xff\xfe"))
                fin, op, pl = ws_recv_frame(s_u7, b_u7)
                assert fin and op == 8 and struct.unpack("!H", pl[:2])[0] == 1007, (fin, op, pl)
            finally:
                s_u7.close()

            # Protocol error 1009: oversized frame (>16384B configured on live_chat)
            s_big, _, b_big, _ = ws_connect(18521, "/ws/echo")
            try:
                assert ws_recv_frame(s_big, b_big) == (True, 1, b"ready:echo")
                s_big.sendall(ws_mask_frame(2, b"x" * 20000))
                fin, op, pl = ws_recv_frame(s_big, b_big)
                assert fin and op == 8 and struct.unpack("!H", pl[:2])[0] == 1009, (fin, op, pl)
            finally:
                s_big.close()

            # v0.6 regression: TCP SHUT_WR after WS Text / Ping flushes reply before close
            s_hc, _, b_hc, _ = ws_connect(18521, "/ws/echo")
            try:
                assert ws_recv_frame(s_hc, b_hc) == (True, 1, b"ready:echo")
                s_hc.sendall(ws_mask_frame(1, b"half-close-msg"))
                s_hc.shutdown(socket.SHUT_WR)
                assert ws_recv_frame(s_hc, b_hc) == (True, 1, b"echo:half-close-msg")
            finally:
                s_hc.close()

            s_hp, _, b_hp, _ = ws_connect(18521, "/ws/echo")
            try:
                assert ws_recv_frame(s_hp, b_hp) == (True, 1, b"ready:echo")
                s_hp.sendall(ws_mask_frame(9, b"hc-ping"))
                s_hp.shutdown(socket.SHUT_WR)
                assert ws_recv_frame(s_hp, b_hp) == (True, 10, b"hc-ping")
            finally:
                s_hp.close()

            # v0.6 regression: partial HTTP WS upgrade completed after SIGTERM immediately receives 1001 Going Away and exits fast
            s_part = socket.create_connection(("127.0.0.1", 18521), timeout=2.0)
            s_part.settimeout(2.5)
            try:
                s_part.sendall(b"GET /ws/echo HTTP/1.1\r\nHost: 127.0.0.1\r\n")
                time.sleep(0.08)
                t_part = time.time()
                pw1.terminate()
                time.sleep(0.08)
                s_part.sendall(
                    b"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                    b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
                )
                pbuf = bytearray()
                while b"\r\n\r\n" not in pbuf:
                    ch = s_part.recv(4096)
                    assert ch, f"EOF during post-SIGTERM WS upgrade: {pbuf!r}"
                    pbuf.extend(ch)
                hdr_end = pbuf.index(b"\r\n\r\n") + 4
                assert bytes(pbuf[:hdr_end]).startswith(b"HTTP/1.1 101 Switching Protocols\r\n"), pbuf[:hdr_end]
                del pbuf[:hdr_end]
                assert ws_recv_frame(s_part, pbuf) == (True, 1, b"ready:echo")
                fin_p, op_p, pl_p = ws_recv_frame(s_part, pbuf)
                assert fin_p and op_p == 8 and struct.unpack("!H", pl_p[:2])[0] == 1001, (fin_p, op_p, pl_p)
                assert pw1.wait(timeout=3.0) == 0
                assert time.time() - t_part < 2.0
            finally:
                s_part.close()
        finally:
            stop_aortix(pw1)

        # 20b. 2-worker cross-worker room pub/sub + HTTP->WS broadcast + graceful SIGTERM 1001 Going Away
        pw2 = start_cmd([chat_bin, "18522", "2"], 18522)
        try:
            c1, h1, b1, _ = ws_connect(18522, "/ws/rooms/devs")
            c2, h2, b2, _ = ws_connect(18522, "/ws/rooms/devs")
            try:
                assert h1.startswith(b"HTTP/1.1 101 ") and h2.startswith(b"HTTP/1.1 101 ")
                assert ws_recv_frame(c1, b1) == (True, 1, b"joined:devs")
                assert ws_recv_frame(c2, b2) == (True, 1, b"joined:devs")

                # Client 1 (worker 0) publishes to room -> reaches both Client 1 and Client 2 (worker 1)
                c1.sendall(ws_mask_frame(1, b"cross-worker-hi"))
                assert ws_recv_frame(c1, b1) == (True, 1, b"[devs] cross-worker-hi")
                assert ws_recv_frame(c2, b2) == (True, 1, b"[devs] cross-worker-hi")

                # HTTP POST broadcast bridge -> reaches both WS clients across workers
                hb = b'{"text":"from-http-bridge"}'
                r_hb = probe(
                    18522,
                    f"POST /api/rooms/devs/broadcast HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: {len(hb)}\r\n\r\n".encode() + hb,
                )
                assert r_hb.startswith(b"HTTP/1.1 200 OK\r\n") and b'"delivered":2' in r_hb, r_hb
                assert ws_recv_frame(c1, b1) == (True, 1, b"from-http-bridge")
                assert ws_recv_frame(c2, b2) == (True, 1, b"from-http-bridge")

                r_st = probe(18522, b"GET /api/stats HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                assert b'"rooms":1' in r_st and b'"connections":2' in r_st, r_st

                # Graceful SIGTERM sends RFC 6455 1001 Going Away to every open WS connection and exits 0
                t_term = time.time()
                pw2.terminate()
                f1, op1, p1 = ws_recv_frame(c1, b1)
                f2, op2, p2 = ws_recv_frame(c2, b2)
                assert f1 and op1 == 8 and struct.unpack("!H", p1[:2])[0] == 1001, (f1, op1, p1)
                assert f2 and op2 == 8 and struct.unpack("!H", p2[:2])[0] == 1001, (f2, op2, p2)
                assert pw2.wait(timeout=3.0) == 0
                assert time.time() - t_term < 2.5
            finally:
                c1.close()
                c2.close()
        finally:
            stop_aortix(pw2)
        print("PASS 20: live v0.5 RFC 6455 WebSockets (1w auth/426/pipelined/binary/fragmented+ping/1002/1007/1009 + 2w cross-worker rooms/HTTP bridge/SIGTERM 1001)")
    finally:
        shutil.rmtree(ex_tmp, ignore_errors=True)

    print("\nALL AORTIX LIVE COMPLIANCE & FEATURE CHECKS PASSED!")


if __name__ == "__main__":
    main()
