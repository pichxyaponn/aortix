# Validation & OpenAPI 3.1

Derive `aortix.ToSchema` on your request/response structs and attach `.doc(RouteDoc...)` once to get **automatic `422` validation**, **AOT `/openapi.json` (3.1.0)**, and **Scalar UI on `/docs`**.

## Derive schemas (`@derive(aortix.ToSchema)`)

```blood
/// Payload for creating a task.
@derive(std.Json, aortix.ToSchema)
@aortix.ToSchema(strict: true)
pub struct CreateTask {
    /// Short task title.
    @aortix.ToSchema(min_len: 1, max_len: 200, example: "Ship v0.6")
    pub title: str
    @aortix.ToSchema(min: 1, max: 5)
    pub priority: i64 = 1i64
    @aortix.ToSchema(format: "email")
    pub email: Option<str>
    @aortix.ToSchema(max_items: 10)
    pub tags: Vec<str> = []
}
```

- **Structs & unit enums:** `Option<T>` and fields with `= default` become optional automatically; `///` doc comments populate OpenAPI `description`; narrow integers (`u8`/`u16`/`u32`/`i8`/`i16`/`i32`) and numeric refined types (`type Port = u16 where 1 <= self && self <= 65535`) carry bounds automatically; schema names default to module-qualified names (e.g. `my_app.CreateTask`, overridable with `name: "..."`).
- **Attributes (`@aortix.ToSchema(...)`):** Header supports `name`, `strict`, `rename_all`, `description`, `example`, `nullable`. Fields support `rename`, `min_len`, `max_len`, `min`, `max`, `min_f64`, `max_f64`, `min_items`, `max_items`, `format`, `values`, `example`, `description`, `nullable`, `optional`, `skip`.
- **One-liner decode + validate:** `aortix.parse_json_validated<CreateTask>(ctx.body_str())` validates and decodes into `Result<CreateTask, Res>`.

## Attach `RouteDoc`

```blood
let app = aortix.App.new()
    .with_openapi(aortix.OpenApiConfig { title: "Tasks API", version: "1.0.0", ..aortix.OpenApiConfig {} })
    .with_api_key_auth("apiKey", "X-Api-Key")
    .with_model(aortix.model<CreateTask>())
    .post("/api/v1/tasks/:org") { ctx =>
        aortix.json_raw(ctx.body_str()).with_status(201u16)
    }
    .doc(
        aortix.RouteDoc.new("Create task")
            .with_tag("tasks")
            .with_security("apiKey")
            .with_path_param("org", "Org slug", aortix.Schema.string().min_len(2u64))
            .with_query_param("mode", "Mode", false, aortix.Schema.string().enum_values(["fast", "safe"]))
            .with_header_param("X-Trace-Id", "Trace UUID", true, aortix.Schema.string().format("uuid"))
            .with_body_ref<CreateTask>()
            .with_response_ref<CreateTask>(201u16, "Created")
    )
```

Typed `RouteDoc` helpers: `.with_body_of<T>()`, `.with_body_ref<T>()`, `.with_body_doc_only_of<T>()`, `.with_response_of<T>(status, desc)`, `.with_response_ref<T>(status, desc)`, `.with_path_of<T>()`, `.with_query_of<T>()`, `.with_header_of<T>()`, and `.with_cookie_of<T>()`.

## Manual Schema DSL

Need dynamic schemas at runtime? The explicit `Schema` builder API works side by side:

| Builder | Constraints |
|---|---|
| `Schema.string()` | `.min_len`, `.max_len` (Unicode code points), `.format("email" \| "uri" \| "uuid")`, `.enum_values` |
| `Schema.integer()` | `.min_i64`, `.max_i64` (exact 64-bit JSON int; rejects `-0` and overflow) |
| `Schema.number()` | `.min_f64`, `.max_f64` (finite numbers only) |
| `Schema.array(item)` | `.min_items`, `.max_items` |
| `Schema.object()` | `.prop`, `.optional`, `.strict()` (reject unknown fields) |
| `Schema.ref_name("Name")` | Resolves `.with_schema("Name", ...)` or `.with_model(aortix.model<T>())` |

## Built-in validation guards

- **All 5 surfaces:** Validates `path`, `query`, `header`, `cookie`, and JSON `body` (including chunked bodies).
- **Deep duplicate keys (`O(n log n)`):** Rejects duplicate JSON keys at every depth, including `Schema.any()`.
- **Bounded `422`:** Stops on `max_items` overflow and caps errors at 64 issues + 1 truncation note.
- **Strict params:** Blocks duplicate scalar params (HPP), bad `%XX` encoding, and non-UTF-8 `obs-text`.
- **Opt-out:** `.with_params_doc_only()`, `.with_body_doc_only()`, or `.hide_doc()`.

## OpenAPI 3.1 & Scalar `/docs`

- Compiled once AOT in `App.compile()` as zero-alloc `StaticTemplate`s (with AOT gzip when enabled).
- Auth helpers: `.with_api_key_auth(name, header)` and `.with_bearer_auth(name, format)`.
- Document SSE endpoints with `.with_response_sse(200u16, "Event stream")` and file uploads with `.with_multipart_body(schema)` (parsed lazily via `ctx.multipart(cfg)`).
