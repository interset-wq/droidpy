# Typed bindings

`pymobile bind` can generate a typed Java API for selected Python functions
and classes in addition to the loopback HTTP service bridge. The API is
generated from the project's Python source with `ast` only: pymobile never
imports project code while binding.

## Configuration

Add a `[bind]` table to `pymobile.toml`:

```toml
[bind]
exports = [
  "hello_core.api.greet",
  "hello_core.api.echo_bytes",
  "hello_core.api.fail_demo",
]
client_class = "HelloClient"
```

- `exports` lists `<module>.<function-or-class>` entry points. The module path
  is resolved under `src/` (for example `hello_core.api` is
  `src/hello_core/api.py`); a path relative to the configured package is also
  accepted when unambiguous.
- `client_class` is optional; it defaults to `<android.java_class>Client`.
- Dataclasses, enums and other classes referenced by exported signatures are
  generated automatically. Only listed functions and classes are entry points.
- Invalid exports, unsupported annotations and Java name collisions fail at
  bind time with `path:line` errors, before Gradle runs.

The AAR keeps the existing service bridge class (`HelloCore` for
`examples/hello_core`) and adds the generated client, wrapper classes and
support classes in the same Android namespace.

## Supported type subset

| Python annotation | Java type | Notes |
| --- | --- | --- |
| `None` (return only) | `void` | |
| `bool` | `boolean` / `Boolean` | boxed for `Optional` and generics |
| `int` | `long` / `Long` | 64-bit; values outside the range fail |
| `float` | `double` / `Double` | |
| `str` | `String` | |
| `bytes` | `byte[]` | copied across the boundary |
| `list[T]` | `List<T>` | `T` is boxed when primitive |
| `dict[str, T]` | `Map<String, T>` | string keys only |
| `Optional[T]` | nullable Java type | `None` maps to `null` |
| `@dataclass` class | final POJO class | constructor, getters, `equals`, `hashCode`, `toString` |
| `enum` class | Java `enum` | members keep their Python names |
| exported regular class | wrapper implementing `AutoCloseable` | handle registry, methods and properties |
| `Callable[[A, ...], R]` | generated `@FunctionalInterface` | method `call(A...) -> R` |

Annotations may come from `typing` (`List`, `Dict`, `Optional`, `Callable`)
or built-in generics (`list`, `dict`), and `X | None` is accepted as
`Optional[X]`.

### Dataclasses

Dataclass fields become final fields with a matching constructor and
`getX()` getters. Field order follows the Python class body. Defaults and
`field(...)` declarations are not reflected in the Java constructor; pass every
field explicitly. Private fields (`_name`) and dataclass inheritance or
recursive dataclass types are rejected.

### Class handles

An exported regular class generates a wrapper with the same name that
implements `AutoCloseable`:

```java
try (Store store = new Store(dataDir)) {
    store.add("Hello");
    long count = store.getSize();    // Python @property size
    store.setLabel("main");          // Python @label.setter
}
```

- Constructors map to `__init__`; public methods map to camelCase Java
  methods; `@property` maps to `getX()` and its setter to `setX(value)`.
- A Python `close()` method with no arguments is called by the wrapper's
  `close()`; `close()` is idempotent and releases the handle.
- Calls on a closed wrapper throw `IllegalStateException`.
- Handles are kept in a process-wide registry. The wrapper does not rely on
  garbage collection or finalizers, so deterministic release means calling
  `close()`.
- Debug builds (when initialized from a debuggable app) record the allocation
  stack of each handle. `HelloClient.openHandleCount()` and
  `HelloClient.dumpOpenHandles()` report live handles; use
  `HelloClient.setHandleDebug(true/false)` to override the automatic setting.

### Callbacks

A `Callable[[...], R]` parameter generates a Java interface whose name comes
from the parameter (for example `on_progress` becomes `OnProgressCallback`, a
parameter named `callback` becomes `<FunctionName>Callback` unless it already
ends in `Callback`). The interface has a single method `call(...)`, so Java
lambdas work:

```java
// For a Python export run_with_progress(steps, on_progress: Callable[[int, str], None]):
client.runWithProgress(3, (percent, message) -> {
    Log.i(TAG, percent + " " + message);
});
```

Java implementations are wrapped as a Python callable by
`PymobileBridge.wrapCallback` through the `PymobileObject` bridge. A
`Callable` return type generates the same kind of interface, and the returned
Java value is a proxy that invokes the Python callable and converts arguments
and results.

`generate_bindings` uses the pymobile JNI runtime by default (the M6.3 name
`runtime="jni"` is still accepted as an alias). Generated code imports only
`io.github.intersetwq.pymobile.runtime.PymobileBridge`,
`PymobileObject`, `PymobileScope` and `PyException`; no third-party Java
bridge is required.

## Exceptions

Generated calls catch the runtime `io.github.intersetwq.pymobile.runtime.PyException`
and throw the generated `PymobileException` (a `RuntimeException`). It exposes:

- `getPythonType()` - exception class name, for example `ValueError`;
- `getPythonMessage()` - exception message text;
- `getPythonTraceback()` - Python traceback trimmed to 40 lines / 6000
  characters;
- the original runtime `PyException` as the cause.

## Threading rules

- Every generated call enters Python synchronously on the calling thread and
  holds the GIL for the duration of the Python call. Temporary handles are
  released deterministically through a thread-local `PymobileScope`.
- Do not run blocking or long-running Python calls on the Android main
  thread. Every exported function and bound method also gets a
  `<name>Async(...)` wrapper returning `CompletableFuture<BoxedResult>` (or
  `CompletableFuture<Void>` for `None`), executed on a shared daemon worker
  pool. Exceptions complete the future exceptionally.
- Callbacks run synchronously on the Python thread that invokes them. Keep
  callback implementations fast and post UI work to the main thread.
- Python objects, including handles, are not made thread-safe by pymobile;
  serialize access when needed. Handle closing is thread-safe enough to
  reject use after close, but callers should not race close with active calls.
- Async wrappers run on a worker thread. If a bound class is thread-affine
  (for example a `sqlite3` connection with the default
  `check_same_thread=True`), calling its async wrapper will fail on the
  worker thread unless the Python class makes itself thread-safe.
- Call `HelloClient.initialize(context)` once (for example from `Application`
  or an Activity/Service) before direct calls, or use `HelloCore.start(...)`
  first; Python must be started with an Android context.

## Service mode vs direct calls

Both modes live in the same AAR and share one Python runtime.

- **Service mode (`HelloCore.start` + loopback HTTP/JSON)** is best when
  Python owns a long-running server or background jobs, when the caller is
  Flutter or another process-like boundary, or when you want a stable
  language-neutral contract. It requires token handling and HTTP plumbing.
- **Typed direct calls (`HelloClient`)** are best for in-process Java/Kotlin
  code that wants typed data, callbacks and immediate exceptions without
  JSON or sockets. They avoid serialization and server lifecycle overhead but
  couple the caller to the generated API.
- You can use both: the examples use the HTTP contract for the existing
  service paths and the typed client for direct CRUD/callback paths.

## Limits

The following are rejected at bind time with file/line errors:

- unannotated parameters or returns, `Any`, `object`, tuples, sets, unions
  other than `Optional[X]`, and nested callbacks;
- `*args`, `**kwargs`, keyword-only parameters, positional-only layout
  differences, and default values (Java callers must pass every parameter);
- `async def`, decorators (except `@property` / `@x.setter`), static and class
  methods on bound classes, inherited bound classes, enum methods, `field(...)`
  dataclass fields and private dataclass fields;
- recursive dataclasses, callables inside containers or `Optional`, and
  callback interface name collisions with different signatures;
- Java class or method name collisions, including with generated async
  methods and `Object` methods.

Out of scope for v1: arbitrary Python object graphs, keyword arguments,
decorators that wrap functions, generators, and dynamic FFI.

## Verification

The generated Java API is covered by golden tests for the
`tests/fixtures/bindings_demo` fixture (dataclasses, enums, callbacks,
`Optional`/containers and an `AutoCloseable` class handle) plus
`hello_core` generated output tests in `tests/test_bindings.py`.

Verified on 2026-12-30 with the `hello_core` example and
`tests/android-consumer` on the M6.5 self-hosted runtime:

- `pymobile bind --abis arm64-v8a` built a 9,438,951 B AAR and
  `--abis x86_64` built a 9,694,920 B AAR, each containing `HelloCore`,
  `HelloClient`, `PymobileException`, the generated extras and the embedded
  CPython runtime/platform layer.
- The x86_64 API 36 emulator and the physical arm64-v8a Huawei DIO-AN00
  (Android 12) both passed the HTTP service checks (`/health`, auth,
  greetings create/list), typed checks (`greet`, `echoBytes`, async greeting,
  `ValueError`/`TypeError` mapping) and extras checks (`PymobileFiles`,
  `PymobileMedia`, `PymobilePermissions`, `PymobileForegroundService`). Both
  logged `PYMOBILE_TYPED_RESULT: PASS`, `PYMOBILE_EXTRAS_RESULT: PASS` and
  `PYMOBILE_TEST_RESULT: PASS`.
- Host tests cover the full generated binding surface through the golden
  fixture: dataclass/enum/list/map/bytes/Optional conversions, callbacks in
  both directions, `CompletableFuture` wrappers, exception mapping, handle
  properties, leak report, idempotent close and use-after-close rejection.
- Not compiled/verified in this pass: Kotlin-specific snippets (the consumer
  is Java); binding constructs outside the supported subset above; concurrent
  use of the same Python object without its own synchronization.
