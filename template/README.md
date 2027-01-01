# Aortix Starter Template

A standalone Blood (`0.0.30`) web service powered by [`aortix`](https://github.com/pichxyaponn/aortix) — **1 dependency, 0 `Grant` blocks**.

Includes:
- Zero-allocation static routes (`/`, `/health`)
- Scoped `/api/v1` REST routes with `@derive(std.Json, aortix.ToSchema)` and automatic `422` validation (`path`, `query`, `body`)
- Built-in OpenAPI 3.1 (`/openapi.json`) and Scalar API Reference (`/docs`)
- Native Server-Sent Events (`/events`) with `SseHub` pub/sub and `Last-Event-ID` replay
- `HostHandler` example (`/api/v1/time`) and fast in-memory tests (`main_tests.blood`)

## Quick start

Copy this folder into a new directory, lock dependencies, test, and run:

```sh
blood pkg lock
blood test
blood run -- 127.0.0.1:8080
```

Build an optimized native binary:

```sh
BLOOD_CPU=native blood build my_app.main --opt 3 --lto thin -o my_app
./my_app 127.0.0.1:8080
```

Or build and run via Docker (multi-stage, non-root, `SIGTERM` graceful shutdown):

```sh
docker build -t my-aortix-app .
docker run --rm -p 8080:8080 my-aortix-app
```

## Try it

```sh
# Open interactive Scalar API docs in your browser
open http://127.0.0.1:8080/docs

# Subscribe to live SSE events in terminal 1
curl -N http://127.0.0.1:8080/events

# Create an item in terminal 2 (triggers a live SSE event)
curl -X POST http://127.0.0.1:8080/api/v1/items \
  -H 'Content-Type: application/json' \
  -d '{"title":"Hello from aortix"}'

# Trigger automatic 422 Schema validation
curl -i -X POST http://127.0.0.1:8080/api/v1/items \
  -H 'Content-Type: application/json' \
  -d '{"title":""}'
```
