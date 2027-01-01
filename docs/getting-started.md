# Getting Started

Zero-dependency HTTP/1.1 web framework for [Blood](https://blood-lang.org) (`0.0.30`) — **1 dependency, 0 `Grant` blocks**.

## Requirements

- **Blood `0.0.30`** (`blood --version`)
- **Clang 16+** on Linux x86-64-v3 / Windows, **Clang 18+** on Linux arm64, or **Apple Clang 17+** on macOS arm64 (`$BLOOD_CC`)

## Option 1: Copy `template/` (fastest)

Includes REST routes, `@derive(std.Json, aortix.ToSchema)` + `422` validation, Scalar `/docs`, native SSE (`/events`), `HostHandler`, multi-stage `Dockerfile`, and unit tests.

```sh
git clone --depth 1 https://github.com/pichxyaponn/aortix.git /tmp/aortix-src
cp -R /tmp/aortix-src/template ./my_app
rm -rf /tmp/aortix-src
cd my_app

blood pkg lock
blood test
blood run -- 127.0.0.1:8080
```

Open `http://127.0.0.1:8080/docs` for the interactive Scalar API UI.

## Option 2: Add to an existing project

```sh
blood pkg add github:pichxyaponn/aortix@v0.6.0 --path packages/aortix --caps Clock,Fs,Net,Process,Scheduler,Stdio
```

Or add directly in `package.blood` (no `grants:` needed):

```blood
Package {
    name: "my_app"
    version: "0.1.0"
    entry: "my_app.main"
    toolchain: "0.0.30"
    deps: [
        Dep {
            name: "aortix"
            source: .Git { url: "https://github.com/pichxyaponn/aortix.git", tag: "v0.6.0", path: "packages/aortix" }
            caps: [.Clock, .Fs, .Net, .Process, .Scheduler, .Stdio]
        }
    ]
}
```

## Minimal server (`main.blood`)

```blood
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
}
```

## Production build

```sh
BLOOD_CPU=native blood build my_app.main --opt 3 --lto thin -o my_app
./my_app 127.0.0.1:8080
```

## Next

- [Routing & Middleware](routing-and-middleware.md)
- [Validation & OpenAPI 3.1](validation-and-openapi.md)
- [Streaming, SSE & WebSockets](streaming-and-sse.md)
