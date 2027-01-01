#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SNAPSHOT=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --snapshot)
            SNAPSHOT=1
            shift
            ;;
        -h|--help)
            echo "Usage: $0 [--snapshot]"
            echo "  --snapshot  Test uncommitted working tree via a temporary git snapshot commit"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1 (expected --snapshot or --help)" >&2
            exit 2
            ;;
    esac
done

TMP_DIR="$(mktemp -d)"

cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT

if [ "$SNAPSHOT" -eq 1 ]; then
    SRC_REPO="$TMP_DIR/repo_snapshot"
    mkdir -p "$SRC_REPO/packages"
    cp "$REPO_ROOT/workspace.blood" "$SRC_REPO/"
    cp -R "$REPO_ROOT/packages/aortix" "$SRC_REPO/packages/aortix"
    (
        cd "$SRC_REPO"
        git init -q
        git add -A
        git -c user.name="aortix-check" -c user.email="check@local" commit -q -m "snapshot"
    )
    REV="$(git -C "$SRC_REPO" rev-parse HEAD)"
    SOURCE_LABEL="$REPO_ROOT (working-tree snapshot @ $REV)"
else
    SRC_REPO="$REPO_ROOT"
    REV="$(git -C "$REPO_ROOT" rev-parse HEAD)"
    SOURCE_LABEL="$REPO_ROOT @ $REV"
fi

mkdir -p "$TMP_DIR/consumer"

cat > "$TMP_DIR/consumer/package.blood" <<EOF
Package {
    name: "aortix_consumer_smoke"
    entry: "aortix_consumer_smoke.main"
    toolchain: "0.0.30"
    deps: [
        Dep {
            name: "aortix"
            source: .Git { url: "file://$SRC_REPO", rev: "$REV", path: "packages/aortix" }
            caps: [.Fs, .Net, .Clock, .Stdio, .Scheduler, .Process]
        }
    ]
}
EOF

cat > "$TMP_DIR/consumer/main.blood" <<'EOF'
namespace aortix_consumer_smoke

@derive(std.Json, aortix.ToSchema)
@aortix.ToSchema(strict: true)
struct DerivedOrderReq {
    @aortix.ToSchema(min_len: 1, max_len: 64)
    pub sku: str
    @aortix.ToSchema(min: 1, max: 99)
    pub qty: u16 = 1u16
}

@derive(std.Json, aortix.ToSchema)
struct DerivedOrderResp {
    pub sku: str
    pub qty: u16
}

@derive(std.Json)
struct PingResp {
    pub ok: bool
    pub size: u64
}

@derive(std.Json)
struct ConsumerErr {
    pub status: u16
    pub msg: str
}

struct ConsumerState {
    pub tag: str
}

layer ConsumerHost: aortix.HostHandler {
    fn handle(tag: u64, _ctx: aortix.HostCtx) -> aortix.Res fails { aortix.HttpError } {
        if tag == 1u64 {
            fail .Custom { status: 418u16, msg: "teapot" }
        }
        aortix.text("host-ok")
    }
}

pub fn main() -> u8 {
    provide { std.sys.Host, ConsumerHost, aortix.AccessLogger.None } {
        let app = aortix.App.with_state(ConsumerState { tag: "v02" })
            .static_text("/plaintext", "Hello, World!")
        if false {
            let _: Option<()> = try app.listen_mut("127.0.0.1:0")
        }
        let st = app.into_state()
        if st.tag != "v02" {
            return 1u8
        }
    }
    0u8
}

test "external aortix package consumer smoke (v0.1 + v0.2 + v0.3 + v0.4 + v0.5 public API)" {
    let hub = aortix.SseHub.default()
    defer hub.release()
    let ws_hub = aortix.WsHub.default()
    defer ws_hub.release()
    let lim = aortix.RateLimiter.new(aortix.RateLimitConfig { requests: 2u64, window_sec: 10u64, burst: 2u64, ..aortix.RateLimitConfig {} })
    defer lim.release()
    provide { std.sys.MemFs, std.sys.Clock.Fixed, ConsumerHost, aortix.AccessLogger.None } {
        std.sys.write_text("ext_range.txt", "0123456789")?
        let app = aortix.App.with_state(ConsumerState { tag: "ext" })
            .static_text("/plaintext", "Hello, World!")
            .with_config(aortix.AppConfig { server_name: "Consumer", ..aortix.AppConfig {} })
            .with_cors(aortix.CorsConfig { allow_origin: "https://example.com", ..aortix.CorsConfig {} })
            .with_compression(aortix.CompressionConfig { min_bytes: 32u64, ..aortix.CompressionConfig {} })
            .with_security_headers()
            .with_default_header("X-Consumer", "ok")
            .with_request_id(aortix.RequestIdConfig {})
            .with_openapi(aortix.OpenApiConfig { title: "Consumer API", version: "0.6.0", ..aortix.OpenApiConfig {} })
            .with_model(aortix.model<DerivedOrderReq>())
            .with_model(aortix.model<DerivedOrderResp>())
            .post("/v6/orders") { ctx =>
                match aortix.parse_json_validated<DerivedOrderReq>(ctx.body_str()) {
                    .Ok(ord) => aortix.json(DerivedOrderResp { sku: ord.sku, qty: ord.qty }).with_status(201u16)
                    .Err(res) => res
                }
            }
            .doc(
                aortix.RouteDoc.new("Create order")
                    .with_body_ref<DerivedOrderReq>()
                    .with_response_ref<DerivedOrderResp>(201u16, "Order created")
            )
            .post("/ping") { ctx =>
                aortix.json(PingResp { ok: true, size: ctx.body_len() })
            }
            .get("/items/:id") { ctx =>
                let id = ctx.param_decoded("id") ?? ""
                let tags = ctx.query_all_decoded("tag")
                let cks = ctx.cookies_all("theme")
                let q = ctx.query_decoded("q") ?? ""
                aortix.text("${ctx.state.tag}:$id:$q:${tags.len()}:${cks.len()}")
            }
            .doc(
                aortix.RouteDoc.new("Get item")
                    .with_path_param("id", "ID", aortix.Schema.string().min_len(1u64))
                    .with_query_param("tag", "Tags", false, aortix.Schema.array(aortix.Schema.string()))
                    .with_cookie_param("theme", "Theme", false, aortix.Schema.string().enum_values(["dark", "light"]))
            )
            .get("/doc-only/:id") { ctx => aortix.text(ctx.param_decoded("id") ?? "") }
            .doc(aortix.RouteDoc.new("Doc only").with_path_param("id", "ID", aortix.Schema.integer()).with_params_doc_only())
            .get("/big") { _ =>
                aortix.text("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
            }
            .get("/chunks") { _ =>
                aortix.chunked("text/plain").with_chunk("hi-").with_chunk("stream")
            }
            .get("/events") { ctx =>
                aortix.sse_subscribe("news")
                    .with_last_event_id(ctx.header("last-event-id") ?? "")
                    .with_sse_event(aortix.SseEvent.named("ready", "ok"))
            }
            .doc(aortix.RouteDoc.new("Live events").with_response_sse(200u16, "SSE"))
            .post("/events") { ctx =>
                aortix.text("ok").with_status(202u16).with_sse_publish("news", aortix.SseEvent.named("msg", ctx.body_str()))
            }
            .get("/v4/auth") { ctx =>
                let tok = ctx.bearer_token() ?? ""
                let ip = ctx.client_ip(1u64) ?? ""
                let ok_eq = aortix.const_eq_str(tok, "tok1")
                aortix.text("$ok_eq:$ip:${ctx.request_id()}")
                    .with_set_cookie(aortix.Cookie.new("__Host-s", "v1").path("/").secure().http_only())
            }
            .post("/v4/up") { ctx =>
                match ctx.multipart_default() {
                    .Ok(f) => aortix.text(f.field("k") ?? "")
                    .Err(e) => e.into_res()
                }
            }
            .doc(aortix.RouteDoc.new("Upload").with_multipart_body(aortix.Schema.object().prop("k", aortix.Schema.string())))
            .get("/v4/range") { _ => aortix.file("ext_range.txt", "text/plain") }
            .get("/v5/ws") { _ => aortix.ws_upgrade(1u64).with_ws_subprotocol("chat.v1").with_ws_room("lobby") }
            .host_get("/err", 1u64)
            .on_error { _ctx, err =>
                aortix.json(ConsumerErr { status: err.status_code(), msg: err.message() }).with_status(err.status_code())
            }

        let r1 = app.test_get("/plaintext")
        assert r1.status == 200u16 && r1.body == "Hello, World!"
        assert r1.raw.contains("Server: Consumer\r\n")
        assert r1.raw.contains("Vary: Origin, Accept-Encoding\r\n")
        assert r1.raw.contains("X-Content-Type-Options: nosniff\r\n")
        assert r1.raw.contains("X-Consumer: ok\r\n")
        assert r1.raw.contains("x-request-id: ")

        let r2 = app.handle_raw("POST /ping HTTP/1.1\r\nHost: localhost\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n")
        assert r2.status == 200u16 && r2.body == r#"{"ok":true,"size":5}"#

        let r3 = app.handle_raw("GET /items/hello%20world?q=a+b&tag=x&tag=y HTTP/1.1\r\nHost: localhost\r\nCookie: theme=dark\r\n\r\n")
        assert r3.status == 200u16 && r3.body == "ext:hello world:a b:2:1"

        let r3_bad = app.handle_raw("GET /items/ok HTTP/1.1\r\nHost: localhost\r\nCookie: theme=neon\r\n\r\n")
        assert r3_bad.status == 422u16

        assert app.test_get("/doc-only/abc").status == 200u16

        let r_gz = app.handle_raw("GET /big HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: gzip\r\n\r\n")
        assert r_gz.status == 200u16 && r_gz.raw.contains("Content-Encoding: gzip\r\n")

        let r_chk = app.test_get("/chunks")
        assert r_chk.status == 200u16 && r_chk.raw.contains("Transfer-Encoding: chunked\r\n") && r_chk.decoded_chunked_body() == "hi-stream"

        assert app.test_post_with_hub("/events", "v03-hello", hub).status == 202u16
        assert app.test_post_with_hub("/events", "v03-replay", hub).status == 202u16
        let r_sse = app.handle_raw_with_hub("GET /events HTTP/1.1\r\nHost: localhost\r\nLast-Event-ID: 1\r\n\r\n", hub)
        assert r_sse.status == 200u16 && r_sse.raw.contains("Content-Type: text/event-stream\r\n")
        assert r_sse.decoded_chunked_body().contains("v03-replay")

        assert lim.check("k", 1000u64).allowed && lim.check("k", 1000u64).allowed && !lim.check("k", 1000u64).allowed
        let r_v4a = app.handle_raw("GET /v4/auth HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer tok1\r\nX-Forwarded-For: 203.0.113.1\r\nX-Request-Id: ext-rid\r\n\r\n")
        assert r_v4a.status == 200u16 && r_v4a.body == "true:203.0.113.1:ext-rid" && r_v4a.raw.contains("Set-Cookie: __Host-s=v1; Path=/; Secure; HttpOnly\r\n")
        let mp = "--b\r\nContent-Disposition: form-data; name=\"k\"\r\n\r\nval\r\n--b--"
        let r_v4u = app.handle_raw("POST /v4/up HTTP/1.1\r\nHost: localhost\r\nContent-Type: multipart/form-data; boundary=b\r\nContent-Length: ${mp.len()}\r\n\r\n$mp")
        assert r_v4u.status == 200u16 && r_v4u.body == "val"
        let r_v4r = app.handle_raw("GET /v4/range HTTP/1.1\r\nHost: localhost\r\nRange: bytes=0-3\r\n\r\n")
        assert r_v4r.status == 206u16 && r_v4r.body == "0123" && r_v4r.raw.contains("Content-Range: bytes 0-3/10\r\n")

        assert aortix.ws_compute_accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
        let r_v5 = app.handle_raw("GET /v5/ws HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
        assert r_v5.status == 101u16 && r_v5.raw.contains("Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n") && r_v5.raw.contains("Sec-WebSocket-Protocol: chat.v1\r\n")
        assert ws_hub.conn_count() == 0u64 && ws_hub.room_count() == 0u64
        let cid = aortix.SseConnId { worker_id: 0u64, slot_idx: 1u64, gen: 1u64 }
        let wconn = aortix.WsConn { id: cid, tag: 1u64, meta: "ext" }
        assert wconn.id == cid && wconn.meta == "ext"

        // Exercise v0.5.1+ split host dispatch seam (HostCall/CtxScratch @sealed external usage)
        let raw_err: [u8] = "GET /err HTTP/1.1\r\nHost: localhost\r\n\r\n"
        let pbuf: Vec<aortix.ParamSpan> = []
        let scratch = aortix.CtxScratch.new()
        let split_out = std.bytes.Bytes.new()
        if aortix.parse_wire_request(raw_err, 0u64, app.config.max_body_bytes) is .Ready { req } {
            let call = provide { aortix.RateLimitStore.Local } {
                app.dispatch_until_host(req, raw_err, mut pbuf, mut scratch, mut split_out)
            }
            assert call.is_some()
            if call is .Some(c) {
                assert c.tag == 1u64 && c.host_ctx().path == "/err"
                app.finish_host(c, .Ok(aortix.text("split-ok")), mut scratch, mut split_out)
            }
            let split_raw = split_out.to_str() ?? ""
            assert split_raw.starts_with("HTTP/1.1 200 OK\r\n") && split_raw.ends_with("\r\n\r\nsplit-ok")
        } else {
            assert false
        }

        let r_v6_ok = app.test_post("/v6/orders", r#"{"sku":"A-1","qty":3}"#)
        assert r_v6_ok.status == 201u16 && r_v6_ok.body == r#"{"sku":"A-1","qty":3}"#
        let r_v6_bad = app.test_post("/v6/orders", r#"{"sku":"","qty":500,"extra":1}"#)
        assert r_v6_bad.status == 422u16 && r_v6_bad.body.contains("validation_failed")
        let r_v6_spec = app.test_get("/openapi.json")
        assert r_v6_spec.status == 200u16 && r_v6_spec.body.contains(r#""DerivedOrderReq""#)

        let r_err = app.test_get("/err")
        assert r_err.status == 418u16 && r_err.body == r#"{"status":418,"msg":"teapot"}"#

        let st = app.into_state()
        assert st.tag == "ext"
    }
}
EOF

echo "Checking external blood pkg consumer against $SOURCE_LABEL ..."
(
    cd "$TMP_DIR/consumer"
    blood pkg lock
    blood check
    blood test
)
echo "PASS: external blood pkg consumer check succeeded"
