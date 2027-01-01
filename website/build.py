#!/usr/bin/env python3
"""Zero-dependency static site & llms.txt generator for aortix.

Single source of truth:
  - Version & Blood toolchain pin: packages/aortix/package.blood, workspace.blood
  - Benchmarks & interactive bars: bench_results.json
  - Guides:                        docs/*.md
  - Standalone starter manifest:   template/package.blood
  - Theme & interactions:          website/static/{style.css,app.js}

Usage:
  python3 -u website/build.py
  SITE_URL=https://pichxyaponn.github.io SITE_BASE=/aortix python3 -u website/build.py
  python3 -u website/build.py --check-llms
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"
WEBSITE_DIR = ROOT / "website"
STATIC_DIR = WEBSITE_DIR / "static"
DIST_DIR = WEBSITE_DIR / "dist"
REPO_URL = "https://github.com/pichxyaponn/aortix"
RAW_BASE = "https://raw.githubusercontent.com/pichxyaponn/aortix/main"

DOC_PAGES = [
    ("getting-started", "Getting Started", "Install aortix (1 Dep, 0 Grants), copy template/, and run your first server."),
    ("routing-and-middleware", "Routing & Middleware", "Static AOT fast paths, :param/*wildcard, scoped groups, plugins, CORS, gzip, and security headers."),
    ("validation-and-openapi", "Validation & OpenAPI 3.1", "Single-source Schema 422 validation across path, query, header, cookie, and body plus Scalar /docs."),
    ("streaming-and-sse", "Streaming, SSE & WebSockets", "RFC 9112 chunked streaming, lock-safe SseHub pub/sub, and zero-dep RFC 6455 WebSockets."),
    ("host-io-and-testing", "Host I/O, Multi-Worker & Testing", "Declarative files, HostHandler services, N-worker serving, and fast in-memory blood test suites."),
    ("benchmarks", "Benchmarks", "Head-to-head Blood framework benchmarks with 126B exact parity and 0-spill hot paths."),
    ("deployment-and-security", "Deployment & Security", "Reverse-proxy TLS architecture, AppConfig limits, and anti-smuggling/DoS guarantees."),
]

DOC_FILE_TO_SLUG = {f"{slug}.md": slug for slug, _, _ in DOC_PAGES}


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def read_meta() -> dict:
    pkg_txt = read_text(ROOT / "packages" / "aortix" / "package.blood")
    ws_txt = read_text(ROOT / "workspace.blood")
    m_ver = re.search(r'^\s*version:\s*"([^"]+)"', pkg_txt, re.M)
    m_tc = re.search(r'^\s*toolchain:\s*"([^"]+)"', ws_txt, re.M)
    bench = json.loads(read_text(ROOT / "bench_results.json"))
    bench_blood_raw = bench.get("meta", {}).get("versions", {}).get("blood", "")
    m_btc = re.search(r"0\.0\.\d+", bench_blood_raw)
    return {
        "version": m_ver.group(1) if m_ver else "0.6.0",
        "toolchain": m_tc.group(1) if m_tc else "0.0.30",
        "bench_toolchain": m_btc.group(0) if m_btc else (m_tc.group(1) if m_tc else "0.0.30"),
        "bench": bench,
    }


def slugify(text: str) -> str:
    plain = re.sub(r"`([^`]+)`", r"\1", text)
    plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
    plain = re.sub(r"[^a-zA-Z0-9\s-]", "", plain).strip().lower()
    slug = re.sub(r"[-\s]+", "-", plain)
    return slug or "section"


BLOOD_KEYWORDS = {
    "namespace", "pub", "priv", "fn", "struct", "enum", "layer", "service", "trait", "impl",
    "let", "mut", "move", "view", "const", "type", "linear", "shareable", "provide", "needs",
    "fails", "from", "try", "catch", "fail", "match", "if", "else", "while", "for", "in",
    "loop", "break", "continue", "return", "defer", "errdefer", "scope", "fork", "assert",
    "test", "is", "true", "false",
}
BLOOD_TYPES = {
    "u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "f32", "f64", "bool", "str",
    "Vec", "Option", "Result", "Map", "Set", "Box", "App", "Ctx", "Res", "Schema",
    "RouteDoc", "AppConfig", "CorsConfig", "OpenApiConfig", "SseHub", "SseEvent",
    "SseConfig", "HostCtx", "HostHandler", "HttpError", "AccessLogger", "Package", "Dep",
    "Cookie", "SameSite", "BasicCreds", "RequestIdConfig", "RateLimiter", "RateLimitConfig",
    "RateLimitDecision", "ClientKeySource", "MultipartConfig", "MultipartForm", "MultipartPart",
    "MultipartError", "ToSchema", "Model", "WsHub", "WsHandler", "WsConn", "WsFrame",
    "WsAction", "WsConfig", "HostCall", "SharedRateLimitStore",
}
BLOOD_TOKEN_RE = re.compile(
    r"(?P<comment>///?[^\n]*)"
    r'|(?P<rawstr>r#"[\s\S]*?"#)'
    r'|(?P<str>"(?:\\.|[^"\\])*")'
    r"|(?P<attr>@[a-zA-Z_][a-zA-Z0-9_]*)"
    r"|(?P<variant>\.[A-Z][a-zA-Z0-9_]*)"
    r"|(?P<num>\b\d[\d_]*(?:\.\d+)?(?:u8|u16|u32|u64|i8|i16|i32|i64|f32|f64)?\b)"
    r"|(?P<ident>\b[a-zA-Z_][a-zA-Z0-9_]*\b)"
)
SH_TOKEN_RE = re.compile(
    r"(?P<comment>#[^\n]*)"
    r"|(?P<str>'[^']*'|\"(?:\\.|[^\"\\])*\")"
    r"|(?P<flag>(?<!\S)--?[a-zA-Z0-9_-]+)"
    r"|(?P<cmd>^\s*(?:blood|git|cp|rm|cd|curl|open|python3|\./[a-zA-Z0-9_./-]+)\b)",
    re.M,
)


def highlight_code(code: str, lang: str) -> str:
    lang = (lang or "").strip().lower()
    if lang == "blood":
        out = []
        pos = 0
        for m in BLOOD_TOKEN_RE.finditer(code):
            if m.start() > pos:
                out.append(html.escape(code[pos : m.start()]))
            tok = m.group(0)
            esc = html.escape(tok)
            kind = m.lastgroup
            if kind == "comment":
                out.append(f'<span class="tok-c">{esc}</span>')
            elif kind in ("str", "rawstr"):
                out.append(f'<span class="tok-s">{esc}</span>')
            elif kind == "attr":
                out.append(f'<span class="tok-a">{esc}</span>')
            elif kind == "variant":
                out.append(f'<span class="tok-v">{esc}</span>')
            elif kind == "num":
                out.append(f'<span class="tok-n">{esc}</span>')
            elif kind == "ident":
                if tok in BLOOD_KEYWORDS:
                    out.append(f'<span class="tok-k">{esc}</span>')
                elif tok in BLOOD_TYPES:
                    out.append(f'<span class="tok-t">{esc}</span>')
                else:
                    out.append(esc)
            else:
                out.append(esc)
            pos = m.end()
        if pos < len(code):
            out.append(html.escape(code[pos:]))
        return "".join(out)
    if lang in ("sh", "bash", "shell"):
        out = []
        pos = 0
        for m in SH_TOKEN_RE.finditer(code):
            if m.start() > pos:
                out.append(html.escape(code[pos : m.start()]))
            tok = m.group(0)
            esc = html.escape(tok)
            kind = m.lastgroup
            if kind == "comment":
                out.append(f'<span class="tok-c">{esc}</span>')
            elif kind == "str":
                out.append(f'<span class="tok-s">{esc}</span>')
            elif kind == "flag":
                out.append(f'<span class="tok-a">{esc}</span>')
            elif kind == "cmd":
                out.append(f'<span class="tok-k">{esc}</span>')
            else:
                out.append(esc)
            pos = m.end()
        if pos < len(code):
            out.append(html.escape(code[pos:]))
        return "".join(out)
    return html.escape(code)


def render_inline_plain(text: str) -> str:
    out = []
    pos = 0
    for m in re.finditer(r"`([^`]+)`", text):
        if m.start() > pos:
            out.append(html.escape(text[pos : m.start()]))
        out.append(f"<code>{html.escape(m.group(1))}</code>")
        pos = m.end()
    if pos < len(text):
        out.append(html.escape(text[pos:]))
    return "".join(out)


def render_inline(text: str, base: str) -> str:
    tokens: list[str] = []

    def stash(fragment: str) -> str:
        idx = len(tokens)
        tokens.append(fragment)
        return f"\x00TOK{idx}\x00"

    def repl_code(m: re.Match) -> str:
        return stash(f"<code>{html.escape(m.group(1))}</code>")

    text = re.sub(r"`([^`]+)`", repl_code, text)

    def repl_link(m: re.Match) -> str:
        label = render_inline_plain(m.group(1))
        href = m.group(2).strip()
        target, _, frag = href.partition("#")
        if target in DOC_FILE_TO_SLUG:
            slug = DOC_FILE_TO_SLUG[target]
            href = f"{base}/docs/{slug}/" + (f"#{frag}" if frag else "")
        return stash(f'<a href="{html.escape(href, quote=True)}">{label}</a>')

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", repl_link, text)
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    for idx in range(len(tokens) - 1, -1, -1):
        escaped = escaped.replace(f"\x00TOK{idx}\x00", tokens[idx])
    return escaped


def strip_md_inline(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[`*_#]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def render_bench_panel(bench: dict) -> str:
    scenarios = bench["scenarios"]
    vers = bench.get("meta", {}).get("versions", {})
    blust_ver = vers.get("blust", "v0.6.0")
    ntex_ver = vers.get("ntex", "4")
    axum_ver = vers.get("axum", "0.8")
    elysia_ver = vers.get("elysia", "1.4")
    hono_ver = vers.get("hono", "5")
    blood_candidates = [
        ("aortix_static", "aortix static", True, "primary"),
        ("aortix_dynamic", "aortix dynamic", True, "secondary"),
        ("blood_pkg_http", "Blood pkg/http", False, "peer"),
        ("blood_blust", f"Blust {blust_ver}", False, "peer"),
    ]
    cross_candidates = [
        ("elysia_static", f"Elysia {elysia_ver} static", False, "cross"),
        ("rust_ntex", f"Rust ntex {ntex_ver}", False, "cross"),
        ("rust_axum", f"Rust axum {axum_ver}", False, "cross"),
        ("elysia_dynamic", f"Elysia {elysia_ver} dyn", False, "cross"),
        ("hono_bun", f"Hono {hono_ver} (Bun)", False, "cross"),
    ]
    scenario_specs = [
        ("pipe16_1w", "pipe16 · Plaintext", False, "64 conns · depth-16 pipelined · 1 worker saturated"),
        ("oha_ka_1w", "oha · Plaintext", True, "64 conns · non-pipelined keep-alive (oha) · 1 worker"),
        ("oha_json_1w", "oha · JSON", True, "GET /json · 146B exact parity · real per-request JSON encode"),
        ("oha_param_1w", "oha · :id + Query", True, "GET /users/42?lang=en · 140B exact parity · param + query + JSON"),
    ]
    active_specs = [spec for spec in scenario_specs if spec[0] in scenarios]
    tabs_html = []
    views = []
    for idx_sc, (sc_key, tab_label, show_p99, note) in enumerate(active_specs):
        sc = scenarios[sc_key]
        blood_rows = [r for r in blood_candidates if r[0] in sc]
        cross_rows = [r for r in cross_candidates if r[0] in sc]
        all_rows = blood_rows + cross_rows
        has_raw = "blood_raw" in sc
        raw_med = sc["blood_raw"]["median"] if has_raw else 0.0
        vals = [sc[k]["median"] for k, _, _, _ in all_rows]
        if has_raw:
            vals.append(raw_med)
        max_val = max(vals) * 1.04
        ceil_pct = min(98.0, (raw_med / max_val) * 100.0) if has_raw else 0.0
        rows_html = []
        for idx_r, (key, label, is_aortix, cls) in enumerate(all_rows):
            if cross_rows and idx_r == len(blood_rows):
                rows_html.append('<div class="bench-group-sep"><span>Cross-language peers (Rust &amp; Bun · 1 worker)</span></div>')
            st = sc[key]
            med = st["median"]
            pct = (med / max_val) * 100.0
            sub = (
                f"p50 {st['p50_ms_med']:.2f}ms · p99 {st['p99_ms_med']:.2f}ms · {st['resp_len']}B"
                if show_p99 and st.get("p99_ms_med") is not None
                else f"RSS {st['srv_rss_mb']:.1f} MB · {st['resp_len']}B · 0 err"
            )
            name_cls = "bench-name strong" if is_aortix else "bench-name"
            ceil_el = (
                f'<div class="bench-ceiling" style="left:{ceil_pct:.2f}%" title="raw TCP ceiling: {round(raw_med):,} req/s"></div>'
                if has_raw
                else ""
            )
            rows_html.append(
                f'<div class="bench-row">'
                f'<div class="{name_cls}">{html.escape(label)}</div>'
                f'<div class="bench-track">'
                f'<div class="bench-fill {cls} ready" style="--pct:{pct:.2f}%"></div>'
                f'{ceil_el}'
                f'</div>'
                f'<div class="bench-val">{round(med):,} req/s<small>{html.escape(sub)}</small></div>'
                f'</div>'
            )
        active = " active" if idx_sc == 0 else ""
        tabs_html.append(
            f'<button class="seg-btn{active}" type="button" data-bench-tab="{sc_key}">{html.escape(tab_label)}</button>'
        )
        foot_left = (
            f'<span>Dashed line = raw Blood TCP ceiling (no router): <strong>{round(raw_med):,} req/s</strong> ({sc["blood_raw"]["srv_rss_mb"]:.1f} MB RSS)</span>'
            if has_raw
            else f'<span>All {len(all_rows)} targets emit exact {sc[all_rows[0][0]]["resp_len"]}B JSON wire parity · 0 errors</span>'
        )
        views.append(
            f'<div class="bench-scenario{active}" data-bench-view="{sc_key}">'
            f'<div class="bench-bars">{"".join(rows_html)}</div>'
            f'<div class="bench-ceiling-foot">'
            f'{foot_left}'
            f'<span>{html.escape(note)}</span>'
            f'</div>'
            f'</div>'
        )
    td = bench.get("thermal_drift", {})
    if any(v.get("detected") for v in td.values()):
        drift_note = "thermal drift detected"
    elif td and all(v.get("affected_targets", 0) == 0 for v in td.values()):
        drift_note = "0 drift"
    else:
        drift_note = "no thermal drift"
    return (
        '<div class="bench-panel" data-bench-panel>'
        '<div class="bench-toolbar">'
        f'<div class="seg-tabs" role="tablist">{"".join(tabs_html)}</div>'
        f'<span class="bench-meta-note">Apple M2 · 5 interleaved rounds · {len(active_specs)} scenarios · {drift_note}</span>'
        '</div>'
        + "".join(views)
        + "</div>"
    )


def render_markdown(md: str, base: str, bench: dict) -> tuple[str, list[tuple[int, str, str]], str]:
    chart_marker = "__AORTIX_BENCH_CHARTS_BLOCK__"
    md = re.sub(r"<!--\s*BEGIN:BENCH_CHARTS\s*-->[\s\S]*?<!--\s*END:BENCH_CHARTS\s*-->", chart_marker, md)
    md = re.sub(r"<!--\s*(?:BEGIN|END):[A-Z0-9_]+\s*-->", "", md)

    lines = md.splitlines()
    out: list[str] = []
    toc: list[tuple[int, str, str]] = []
    used_ids: dict[str, int] = {}
    plain_chunks: list[str] = []

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        if stripped == chart_marker:
            out.append(render_bench_panel(bench))
            i += 1
            continue

        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            code_raw = "\n".join(code_lines)
            highlighted = highlight_code(code_raw, lang)
            lang_badge = f'<span class="code-lang">{html.escape(lang or "text")}</span>'
            out.append(
                f'<div class="code-block">'
                f'<div class="code-head">{lang_badge}<button class="copy-btn" type="button" data-copy>Copy</button></div>'
                f'<pre><code class="lang-{html.escape(lang or "text")}">{highlighted}</code></pre>'
                f'</div>'
            )
            continue

        m_h = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if m_h:
            level = len(m_h.group(1))
            raw_title = m_h.group(2).strip()
            base_id = slugify(raw_title)
            count = used_ids.get(base_id, 0)
            used_ids[base_id] = count + 1
            hid = base_id if count == 0 else f"{base_id}-{count}"
            title_html = render_inline(raw_title, base)
            plain_title = strip_md_inline(raw_title)
            plain_chunks.append(plain_title)
            if level in (2, 3):
                toc.append((level, hid, plain_title))
            if level == 1:
                out.append(f'<h1 id="{hid}">{title_html}</h1>')
            else:
                out.append(
                    f'<h{level} id="{hid}">{title_html}'
                    f'<a class="anchor" href="#{hid}" aria-label="Link to {html.escape(plain_title)}">#</a></h{level}>'
                )
            i += 1
            continue

        if stripped.startswith("> "):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            q_text = " ".join(q_lines)
            plain_chunks.append(strip_md_inline(q_text))
            out.append(f'<blockquote class="callout"><p>{render_inline(q_text, base)}</p></blockquote>')
            continue

        if "|" in stripped and i + 1 < n and re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", lines[i + 1].strip()):
            header_cells = [c.strip() for c in stripped.strip("|").split("|")]
            align_cells = [c.strip() for c in lines[i + 1].strip().strip("|").split("|")]
            aligns = []
            for ac in align_cells:
                if ac.endswith(":") and not ac.startswith(":"):
                    aligns.append(' style="text-align:right"')
                elif ac.startswith(":") and ac.endswith(":"):
                    aligns.append(' style="text-align:center"')
                else:
                    aligns.append("")
            i += 2
            body_rows = []
            while i < n and "|" in lines[i] and lines[i].strip():
                body_rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            thead = "".join(
                f"<th{aligns[idx] if idx < len(aligns) else ''}>{render_inline(c, base)}</th>"
                for idx, c in enumerate(header_cells)
            )
            tbody_rows = []
            for row in body_rows:
                tds = "".join(
                    f"<td{aligns[idx] if idx < len(aligns) else ''}>{render_inline(c, base)}</td>"
                    for idx, c in enumerate(row)
                )
                tbody_rows.append(f"<tr>{tds}</tr>")
                plain_chunks.append(" ".join(strip_md_inline(c) for c in row))
            out.append(f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead><tbody>{"".join(tbody_rows)}</tbody></table></div>')
            continue

        if re.match(r"^[-*]\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                item_text = re.sub(r"^\s*[-*]\s+", "", lines[i]).strip()
                i += 1
                while i < n and lines[i].startswith("  ") and not re.match(r"^\s*[-*]\s+", lines[i]) and lines[i].strip():
                    item_text += " " + lines[i].strip()
                    i += 1
                plain_chunks.append(strip_md_inline(item_text))
                items.append(f"<li>{render_inline(item_text, base)}</li>")
            out.append(f"<ul>{''.join(items)}</ul>")
            continue

        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                item_text = re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip()
                i += 1
                plain_chunks.append(strip_md_inline(item_text))
                items.append(f"<li>{render_inline(item_text, base)}</li>")
            out.append(f"<ol>{''.join(items)}</ol>")
            continue

        p_lines = [stripped]
        i += 1
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith(("#", "```", ">", "- ", "* ", "|"))
            and not re.match(r"^\d+\.\s+", lines[i].strip())
            and lines[i].strip() != chart_marker
        ):
            p_lines.append(lines[i].strip())
            i += 1
        p_text = " ".join(p_lines)
        plain_chunks.append(strip_md_inline(p_text))
        out.append(f"<p>{render_inline(p_text, base)}</p>")

    return "\n".join(out), toc, " ".join(plain_chunks)


def render_shell(
    *,
    title: str,
    description: str,
    body_html: str,
    base: str,
    version: str,
    toolchain: str,
    active_nav: str,
    has_sidebar: bool = False,
) -> str:
    menu_btn = (
        '<button class="icon-btn menu-btn" type="button" data-menu-toggle aria-label="Toggle navigation">Menu</button>'
        if has_sidebar
        else ""
    )
    og_site = os.environ.get("SITE_URL", "https://pichxyaponn.github.io").rstrip("/")
    og_img = f"{og_site}{base}/assets/social-preview.png"
    return f"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <meta name="description" content="{html.escape(description)}" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{html.escape(title)}" />
  <meta property="og:description" content="{html.escape(description)}" />
  <meta property="og:image" content="{html.escape(og_img, quote=True)}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{html.escape(title)}" />
  <meta name="twitter:description" content="{html.escape(description)}" />
  <meta name="twitter:image" content="{html.escape(og_img, quote=True)}" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600;700&family=Space+Grotesk:wght@600;700&display=swap" />
  <link rel="stylesheet" href="{base}/assets/style.css" />
</head>
<body>
  <div class="bg-stage" aria-hidden="true">
    <div class="bg-grid"></div>
    <div class="bg-aurora"></div>
  </div>
  <header class="topbar">
    <div class="topbar-inner">
      <div style="display:flex;align-items:center;gap:10px;">
        {menu_btn}
        <a class="brand" href="{base}/">
          <span class="brand-mark">a</span>
          <span>aortix</span>
          <span class="version-pill">v{html.escape(version)}</span>
        </a>
      </div>
      <nav class="top-nav" aria-label="Primary">
        <a href="{base}/docs/getting-started/" class="{'active' if active_nav == 'docs' else ''}">Docs</a>
        <a href="{base}/docs/streaming-and-sse/" class="{'active' if active_nav == 'sse' else ''}">SSE &amp; WebSockets</a>
        <a href="{base}/docs/benchmarks/" class="{'active' if active_nav == 'bench' else ''}">Benchmarks</a>
        <a href="{REPO_URL}/tree/main/template">Template</a>
        <a href="{base}/llms.txt">llms.txt</a>
        <a href="{REPO_URL}">GitHub</a>
      </nav>
      <div class="top-actions">
        <button class="icon-btn" type="button" data-search-open aria-label="Search docs">Search <kbd>/</kbd></button>
        <button class="icon-btn" type="button" data-theme-toggle aria-label="Toggle theme">Theme</button>
      </div>
    </div>
  </header>
  {body_html}
  <footer class="footer">
    <div class="footer-inner">
      <span>aortix v{html.escape(version)} · Blood {html.escape(toolchain)} · Zero external dependencies · MIT License</span>
      <span><a href="{base}/docs/getting-started/">Docs</a> · <a href="{base}/llms.txt">llms.txt</a> · <a href="{REPO_URL}">GitHub</a></span>
    </div>
  </footer>
  <div class="search-backdrop" data-search-backdrop data-index-url="{base}/search.json" role="dialog" aria-modal="true" aria-label="Search docs">
    <div class="search-dialog">
      <input class="search-input" type="search" data-search-input placeholder="Search docs (routes, ToSchema, 422, SSE, WebSockets, benchmarks...)" />
      <div class="search-results" data-search-results></div>
    </div>
  </div>
  <script src="{base}/assets/app.js"></script>
</body>
</html>
"""


def build_landing(meta: dict, base: str) -> str:
    bench = meta["bench"]
    pipe = bench["scenarios"]["pipe16_1w"]
    oha = bench["scenarios"]["oha_ka_1w"]
    st_pipe = pipe["aortix_static"]["median"]
    st_oha = oha["aortix_static"]["median"]
    st_rss = pipe["aortix_static"]["srv_rss_mb"]
    ratio_pkg = st_pipe / pipe["blood_pkg_http"]["median"]
    ratio_blust = st_pipe / pipe["blood_blust"]["median"]

    tpl_pkg = read_text(ROOT / "template" / "package.blood").strip()
    tab_minimal = """\
namespace demo

pub fn main() fails { std.sys.IoError, std.Malformed } {
    provide { std.sys.Host, aortix.HostHandler.None, aortix.AccessLogger.Stderr } {
        let app = aortix.App.new()
            .with_access_log()
            .static_text("/plaintext", "Hello, World!")
            .get("/hello/:name") { ctx =>
                let name = ctx.param_decoded("name") ?? "world"
                aortix.text("Hello, $name!")
            }
        app.listen("127.0.0.1:8080")?
    }
}"""
    tab_schema = """\
@derive(std.Json, aortix.ToSchema)
@aortix.ToSchema(strict: true)
struct CreateItem {
    @aortix.ToSchema(min_len: 1, max_len: 200)
    pub title: str
}

let app = aortix.App.new()
    .with_openapi(aortix.OpenApiConfig { title: "Items API", version: "0.1.0", ..aortix.OpenApiConfig {} })
    .with_model(aortix.model<CreateItem>())
    .post("/api/v1/items") { ctx =>
        aortix.json_raw(ctx.body_str()).with_status(201u16)
    }
    .doc(
        aortix.RouteDoc.new("Create item")
            .with_body_ref<CreateItem>()
            .with_response_ref<CreateItem>(201u16, "Created")
    )"""
    tab_sse = """\
let hub = aortix.SseHub.default()
defer hub.release()

let app = aortix.App.new()
    .get("/events") { ctx =>
        aortix.sse_subscribe("items")
            .with_last_event_id(ctx.header("last-event-id") ?? "")
            .with_retry_ms(3000u64)
            .with_sse_event(aortix.SseEvent.named("connected", "ready"))
    }
    .post("/items") { ctx =>
        aortix.text("queued").with_status(202u16)
            .with_sse_publish("items", aortix.SseEvent.named("item.created", ctx.body_str()))
    }

app.listen_with_hub("127.0.0.1:8080", hub)?"""

    install_cmd = (
        f"blood pkg add github:pichxyaponn/aortix@v{meta['version']} "
        "--path packages/aortix --caps Clock,Fs,Net,Process,Scheduler,Stdio"
    )

    body = f"""
  <main class="landing">
    <section class="hero">
      <div>
        <div class="eyebrow"><span class="pulse-dot"></span> Blood {html.escape(meta['toolchain'])} · Zero Deps · Blood Scan Grade A</div>
        <h1>Fast, zero-dependency, <span class="text-grad">contract-first</span> HTTP/1.1 for Blood.</h1>
        <p class="hero-sub">
          Explicit APIs, zero-alloc hot paths, <code>@derive(ToSchema)</code> OpenAPI 3.1 + <code>422</code>, native SSE &amp; WebSockets —
          <strong>1 dependency, 0 Grants</strong>, built for humans and coding agents.
        </p>
        <div class="cta-row">
          <a class="btn btn-primary" href="{base}/docs/getting-started/">Get Started</a>
          <a class="btn btn-ghost" href="{base}/docs/benchmarks/">Benchmarks</a>
          <a class="btn btn-ghost" href="{REPO_URL}/tree/main/template">Starter Template</a>
        </div>
        <div class="install-pill">
          <code>{highlight_code(install_cmd, "sh")}</code>
          <button class="copy-btn" type="button" data-copy data-copy-text="{html.escape(install_cmd, quote=True)}">Copy</button>
        </div>
      </div>

      <div class="showcase-window" data-tabs>
        <div class="win-bar">
          <div class="win-dots" aria-hidden="true"><span></span><span></span><span></span></div>
          <div class="code-tabs" role="tablist">
            <button class="code-tab active" type="button" data-tab="min" data-note="14 lines · compiles with 0 lint findings">Minimal</button>
            <button class="code-tab" type="button" data-tab="schema" data-note="Single RouteDoc -> runtime 422 + /openapi.json + /docs">Schema 422</button>
            <button class="code-tab" type="button" data-tab="sse" data-note="Multi-worker SseHub + Last-Event-ID + clean SIGTERM">Native SSE</button>
            <button class="code-tab" type="button" data-tab="pkg" data-note="1 Dep · 0 Grants · pure library package">package.blood</button>
          </div>
          <button class="copy-btn" type="button" data-copy>Copy</button>
        </div>
        <div class="tab-panel active" data-panel="min"><pre><code>{highlight_code(tab_minimal, "blood")}</code></pre></div>
        <div class="tab-panel" data-panel="schema"><pre><code>{highlight_code(tab_schema, "blood")}</code></pre></div>
        <div class="tab-panel" data-panel="sse"><pre><code>{highlight_code(tab_sse, "blood")}</code></pre></div>
        <div class="tab-panel" data-panel="pkg"><pre><code>{highlight_code(tpl_pkg, "blood")}</code></pre></div>
        <div class="win-foot">
          <span data-tab-note>14 lines · compiles with 0 lint findings</span>
          <span>aortix v{html.escape(meta['version'])}</span>
        </div>
      </div>
    </section>

    <section class="metrics-ribbon" aria-label="Measured highlights">
      <div class="metric-card">
        <div class="metric-num">{st_pipe / 1_000_000:.2f}M req/s</div>
        <div class="metric-label">pipe16_1w static median</div>
        <span class="metric-tag">{ratio_pkg:.2f}x pkg/http · {ratio_blust:.2f}x Blust</span>
      </div>
      <div class="metric-card">
        <div class="metric-num">{round(st_oha):,} req/s</div>
        <div class="metric-label">oha_ka_1w keep-alive</div>
        <span class="metric-tag">p50 {oha['aortix_static']['p50_ms_med']:.2f}ms · p99 {oha['aortix_static']['p99_ms_med']:.2f}ms</span>
      </div>
      <div class="metric-card">
        <div class="metric-num">1 Dep · 0 Grants</div>
        <div class="metric-label">Zero transitive boilerplate</div>
        <span class="metric-tag">{st_rss:.1f} MB RSS · 0 ext deps</span>
      </div>
      <div class="metric-card">
        <div class="metric-num">0 allocs · 0 spills</div>
        <div class="metric-label">Verified on every commit</div>
        <span class="metric-tag">@budget + arm64 spill gate</span>
      </div>
    </section>

    <section>
      <div class="section-head">
        <div class="section-kicker">Interactive Preview</div>
        <h2>Inspect the wire contract</h2>
        <p>Click a request to preview zero-alloc framing, automatic <code>422</code> errors, and SSE replay.</p>
      </div>
      <div class="sim-shell" data-simulator>
        <div class="sim-controls">
          <button class="sim-btn active" type="button" data-sim-key="plaintext"><span class="method-badge">GET</span> /plaintext</button>
          <button class="sim-btn" type="button" data-sim-key="create_ok"><span class="method-badge">POST</span> /api/v1/items (valid)</button>
          <button class="sim-btn" type="button" data-sim-key="create_422"><span class="method-badge">POST</span> /api/v1/items (422)</button>
          <button class="sim-btn" type="button" data-sim-key="sse_replay"><span class="method-badge">SSE</span> /events (Last-Event-ID)</button>
        </div>
        <div class="sim-grid">
          <div class="sim-pane">
            <div class="sim-pane-head"><span>Client Wire Request</span><span>HTTP/1.1</span></div>
            <pre data-sim-req></pre>
          </div>
          <div class="sim-pane">
            <div class="sim-pane-head"><span data-sim-meta>126B wire</span><span class="sim-status ok" data-sim-status>200 OK</span></div>
            <pre data-sim-res></pre>
          </div>
        </div>
      </div>
    </section>

    <section>
      <div class="section-head">
        <div class="section-kicker">Architecture</div>
        <h2>One cohesive, zero-dependency core</h2>
      </div>
      <div class="bento-grid">
        <div class="bento-card bento-span-2">
          <span class="bento-badge">Hot Path · 0 Heap Allocs</span>
          <h3>AOT templates &amp; reusable scratch</h3>
          <p>Static routes, OpenAPI, and gzip pre-render once; dynamic routes reuse <code>CtxScratch</code> with 0 allocs.</p>
          <div class="pipeline-flow">
            <span class="pipe-node">tchar bitmask</span><span class="pipe-arrow">&rarr;</span>
            <span class="pipe-node">O(1) ExactSlot</span><span class="pipe-arrow">&rarr;</span>
            <span class="pipe-node">StaticTemplate / CtxScratch</span><span class="pipe-arrow">&rarr;</span>
            <span class="pipe-node">0 allocs · 0 spills</span>
          </div>
          <a class="bento-link" href="{base}/docs/routing-and-middleware/">Routing &amp; middleware &rarr;</a>
        </div>

        <div class="bento-card">
          <span class="bento-badge">Zero Boilerplate</span>
          <h3>1 Dep, 0 Grants</h3>
          <p>Zero transitive <code>http</code>/<code>tls</code>/<code>schedule</code> grants.</p>
          <div class="manifest-vs">
            <div class="vs-row win"><span>aortix</span><span class="vs-pill-good">1 Dep · 0 Grants</span></div>
            <div class="vs-row"><span>Blust template</span><span class="vs-pill-dim">4 Deps · 3 Grants</span></div>
          </div>
          <a class="bento-link" href="{base}/docs/getting-started/">Use template/ &rarr;</a>
        </div>

        <div class="bento-card">
          <span class="bento-badge"><span class="pulse-dot"></span> Contract-First · v0.6.0</span>
          <h3><code>@derive(aortix.ToSchema)</code> + Scalar</h3>
          <p>Derive OpenAPI 3.1 schemas &amp; <code>422</code> validators directly from Blood types — zero duplicate builders, AOT <code>/openapi.json</code> + <code>/docs</code>.</p>
          <a class="bento-link" href="{base}/docs/validation-and-openapi/">Validation &amp; OpenAPI &rarr;</a>
        </div>

        <div class="bento-card bento-span-2">
          <span class="bento-badge">Realtime &amp; Production</span>
          <h3>WebSockets, SSE, Streaming &amp; Uploads</h3>
          <p>Zero-dep RFC 6455 WebSockets (<code>WsHub</code>), lock-safe <code>SseHub</code>, RFC 9112 pull streams, GCRA <code>429</code> rate limits, multipart uploads, and Range <code>206</code>.</p>
          <div class="chip-row">
            <span class="chip">RFC 6455 WebSockets</span>
            <span class="chip">Last-Event-ID replay</span>
            <span class="chip">GCRA 429 rate limits</span>
            <span class="chip">Multipart uploads</span>
            <span class="chip">Range 206/416</span>
          </div>
          <a class="bento-link" href="{base}/docs/streaming-and-sse/">SSE &amp; WebSockets &rarr;</a>
        </div>

        <div class="bento-card">
          <span class="bento-badge">Hardened HTTP/1.1</span>
          <h3>RFC 9110/9112 Defenses</h3>
          <p>Blocks <code>TE+CL</code>, CRLF/NUL, symlink escape, and Slowloris. 20 live suites · Blood Scan Grade A.</p>
          <a class="bento-link" href="{base}/docs/deployment-and-security/">Security &amp; deploy &rarr;</a>
        </div>

        <div class="bento-card bento-span-2">
          <span class="bento-badge">Humans &amp; Coding Agents</span>
          <h3>In-memory tests &amp; AI-ready docs</h3>
          <p>Test routes, <code>422</code> contracts, and SSE replay inside <code>blood test</code> without opening sockets.</p>
          <div class="chip-row">
            <span class="chip">app.test_get(...)</span>
            <span class="chip">handle_raw_with_hub(...)</span>
            <span class="chip">std.sys.MemFs</span>
            <span class="chip">llms.txt</span>
          </div>
          <a class="bento-link" href="{base}/docs/host-io-and-testing/">Host I/O &amp; testing &rarr;</a>
        </div>
      </div>
    </section>

    <section>
      <div class="section-head">
        <div class="section-kicker">Verified Numbers</div>
        <h2>Head-to-head on Blood {html.escape(meta['bench_toolchain'])}, Rust &amp; Bun</h2>
        <p>Single-worker interleaved runs on Apple M2 — generated straight from <code>bench_results.json</code>.</p>
      </div>
      {render_bench_panel(bench)}
    </section>
  </main>
"""
    return render_shell(
        title=f"aortix v{meta['version']} — Fast, zero-dependency, contract-first HTTP/1.1 for Blood",
        description="Fast, zero-dependency, contract-first HTTP/1.1 web framework for Blood with @derive(ToSchema) OpenAPI 3.1 + 422, zero-alloc hot paths, native SSE, and RFC 6455 WebSockets.",
        body_html=body,
        base=base,
        version=meta["version"],
        toolchain=meta["toolchain"],
        active_nav="home",
        has_sidebar=False,
    )


def build_doc_page(idx: int, meta: dict, base: str) -> tuple[str, dict]:
    slug, title, desc = DOC_PAGES[idx]
    src = DOCS_DIR / f"{slug}.md"
    md = read_text(src)
    content_html, toc, plain_text = render_markdown(md, base, meta["bench"])

    sidebar_links = [
        f'<a href="{base}/docs/{s}/" class="{"active" if s == slug else ""}">{html.escape(t)}</a>'
        for s, t, _ in DOC_PAGES
    ]

    if toc:
        toc_items = [
            f'<a href="#{hid}" class="toc-l{lvl}">{html.escape(txt)}</a>' for lvl, hid, txt in toc
        ]
        toc_html = f'<aside class="toc" aria-label="On this page"><div class="toc-title">On this page</div>{"".join(toc_items)}</aside>'
    else:
        toc_html = '<aside class="toc"></aside>'

    prev_html = "<div></div>"
    if idx > 0:
        ps, pt, _ = DOC_PAGES[idx - 1]
        prev_html = f'<a href="{base}/docs/{ps}/"><span class="pager-dir">&larr; Previous</span><span class="pager-name">{html.escape(pt)}</span></a>'
    next_html = "<div></div>"
    if idx + 1 < len(DOC_PAGES):
        ns, nt, _ = DOC_PAGES[idx + 1]
        next_html = f'<a class="pager-next" href="{base}/docs/{ns}/"><span class="pager-dir">Next &rarr;</span><span class="pager-name">{html.escape(nt)}</span></a>'

    body = f"""
  <div class="docs-shell">
    <aside class="sidebar" aria-label="Documentation">
      <div class="sidebar-title">Documentation</div>
      <nav>
        {"".join(sidebar_links)}
      </nav>
      <div class="sidebar-sep"></div>
      <div class="sidebar-title">Resources</div>
      <nav>
        <a href="{REPO_URL}/tree/main/template">Starter Template</a>
        <a href="{REPO_URL}/tree/main/examples">Showcase Examples</a>
        <a href="{base}/llms.txt">llms.txt (AI Index)</a>
        <a href="{REPO_URL}/blob/main/docs/{slug}.md">Edit on GitHub</a>
      </nav>
    </aside>
    <article class="doc-article">
      {content_html}
      <nav class="pager" aria-label="Pagination">
        {prev_html}
        {next_html}
      </nav>
    </article>
    {toc_html}
  </div>
"""
    active = "bench" if slug == "benchmarks" else ("sse" if slug == "streaming-and-sse" else "docs")
    page_html = render_shell(
        title=f"{title} — aortix",
        description=desc,
        body_html=body,
        base=base,
        version=meta["version"],
        toolchain=meta["toolchain"],
        active_nav=active,
        has_sidebar=True,
    )
    search_entry = {
        "title": title,
        "description": desc,
        "url": f"{base}/docs/{slug}/",
        "text": plain_text[:2500],
    }
    return page_html, search_entry


def build_404(meta: dict, base: str) -> str:
    body = f"""
  <main class="landing" style="text-align:center;padding:104px 20px;">
    <h1>404 — Page Not Found</h1>
    <p class="hero-sub" style="margin:12px auto 28px;">That documentation path does not exist.</p>
    <div class="cta-row" style="justify-content:center;">
      <a class="btn btn-primary" href="{base}/">Back to Home</a>
      <a class="btn btn-ghost" href="{base}/docs/getting-started/">Getting Started</a>
    </div>
  </main>
"""
    return render_shell(
        title="404 — aortix",
        description="Page not found",
        body_html=body,
        base=base,
        version=meta["version"],
        toolchain=meta["toolchain"],
        active_nav="",
        has_sidebar=False,
    )


def generate_llms_txt(meta: dict) -> str:
    lines = [
        f"# aortix (v{meta['version']})",
        "",
        f"> Fast, zero-dependency, contract-first HTTP/1.1 web framework for Blood ({meta['toolchain']}) — explicit APIs, zero-allocation hot paths, @derive(aortix.ToSchema) OpenAPI 3.1 + 422 + Scalar, chunked streaming, native SSE, RFC 6455 WebSockets, and microsecond in-memory tests. Predictable for humans and coding agents.",
        "",
        "## Start here",
        f"- [Coding Agent Skill (SKILL.md)]({RAW_BASE}/skills/aortix/SKILL.md): drop-in skill for Claude Code, Codex, and Antigravity.",
        f"- [Starter template AGENTS.md]({RAW_BASE}/template/AGENTS.md): concise API rules and patterns for apps built on aortix.",
        f"- [Standalone starter template]({REPO_URL}/tree/main/template): 1 dependency, 0 Grants, REST + Schema 422 + Scalar /docs + SSE + Dockerfile + unit tests.",
        f"- [Repository README]({RAW_BASE}/README.md): overview, install command, Quick Start, and verified benchmarks.",
        "",
        "## Guides",
    ]
    for slug, title, desc in DOC_PAGES:
        lines.append(f"- [{title}]({RAW_BASE}/docs/{slug}.md): {desc}")
    lines.extend(
        [
            "",
            "## Examples & verification",
            f"- [URL Shortener]({REPO_URL}/tree/main/examples/url_shortener): Web UI, ETag/304, scoped admin auth, OpenAPI/Scalar.",
            f"- [Tasks REST CRUD API]({REPO_URL}/tree/main/examples/tasks_api): full CRUD + Schema 422 validation + atomic JSON store.",
            f"- [Live Events (SSE)]({REPO_URL}/tree/main/examples/live_events): SSE rooms, Last-Event-ID replay, background fork ticker, token pull stream.",
            f"- [Notes SQLite (`bsqlite` + FTS5)]({REPO_URL}/tree/main/examples/notes_sqlite): pure-Blood SQLite CRUD, FTS5 full-text search, Schema 422, SSE broadcast, Scalar /docs.",
            f"- [Live Chat (WebSockets)]({REPO_URL}/tree/main/examples/live_chat): native RFC 6455 WebSocket rooms, cross-worker WsHub, HTTP broadcast bridge, Schema 422, Scalar /docs.",
            f"- [Security policy]({RAW_BASE}/SECURITY.md)",
            f"- [Raw benchmark results JSON]({RAW_BASE}/bench_results.json)",
            "",
        ]
    )
    return "\n".join(lines)


def verify_docs_bench_parity(bench: dict) -> None:
    bench_md = read_text(DOCS_DIR / "benchmarks.md")
    errs = []
    for sc_name, targets in bench.get("scenarios", {}).items():
        for tgt, stats in targets.items():
            med = stats.get("median")
            if med is not None:
                formatted = f"{round(med):,}"
                if formatted not in bench_md:
                    errs.append(f"docs/benchmarks.md missing {sc_name}.{tgt} median {formatted}")
    if errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build aortix zero-dep docs site and llms.txt")
    parser.add_argument("--check-llms", action="store_true", help="Fail if root llms.txt is out of sync")
    args = parser.parse_args()

    base = os.environ.get("SITE_BASE", "").rstrip("/")
    meta = read_meta()
    verify_docs_bench_parity(meta["bench"])

    llms_content = generate_llms_txt(meta)
    llms_path = ROOT / "llms.txt"
    if args.check_llms:
        if not llms_path.is_file() or read_text(llms_path) != llms_content:
            print("FAIL: root llms.txt is missing or out of sync; run python3 -u website/build.py", file=sys.stderr)
            sys.exit(1)
    else:
        llms_path.write_text(llms_content, encoding="utf-8")

    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    (DIST_DIR / "assets").mkdir(parents=True, exist_ok=True)

    (DIST_DIR / ".nojekyll").write_text("", encoding="utf-8")
    shutil.copy2(STATIC_DIR / "style.css", DIST_DIR / "assets" / "style.css")
    shutil.copy2(STATIC_DIR / "app.js", DIST_DIR / "assets" / "app.js")
    social_preview = DOCS_DIR / "assets" / "social-preview.png"
    if social_preview.is_file():
        shutil.copy2(social_preview, DIST_DIR / "assets" / "social-preview.png")
    (DIST_DIR / "llms.txt").write_text(llms_content, encoding="utf-8")
    (DIST_DIR / "index.html").write_text(build_landing(meta, base), encoding="utf-8")
    (DIST_DIR / "404.html").write_text(build_404(meta, base), encoding="utf-8")

    search_index = []
    for idx, (slug, _, _) in enumerate(DOC_PAGES):
        page_html, entry = build_doc_page(idx, meta, base)
        out_dir = DIST_DIR / "docs" / slug
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.html").write_text(page_html, encoding="utf-8")
        search_index.append(entry)

    (DIST_DIR / "search.json").write_text(json.dumps(search_index, indent=2), encoding="utf-8")
    print(f"Built aortix v{meta['version']} docs site ({len(DOC_PAGES) + 2} HTML pages) -> {DIST_DIR} (base={base!r})")


if __name__ == "__main__":
    main()
