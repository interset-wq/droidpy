# Typed bindings

`droidpy bind` can generate a typed Java API for selected Python functions
and classes in addition to the loopback HTTP service bridge. The API is
generated from the project's Python source with `ast` only: droidpy never
imports project code while binding.

## Configuration

Add a `[bind]` table to `droidpy.toml`:

```toml
[bind]
exports = [
  "hello_core.api.greet",
  "hello_core.api.echo_bytes",
  "hello_core.api.fail_demo",
]
client_class = "HelloClient"
language = "java"            # "java" (default), "kotlin" or "both"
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
`DroidpyBridge.wrapCallback` through the `DroidpyObject` bridge. A
`Callable` return type generates the same kind of interface, and the returned
Java value is a proxy that invokes the Python callable and converts arguments
and results.

### Host callbacks from Python

For app services that a Python core needs to invoke directly (with an
explicit allowlist instead of arbitrary class lookup), register a named host
handler on `DroidpyPlatform` and call it through `droidpy_android`:

```java
DroidpyPlatform.registerHost("app", (method, args) -> {
    switch (method) {
        case "add":
            return ((Number) args[0]).longValue() + ((Number) args[1]).longValue();
        default:
            throw new IllegalArgumentException("unknown method: " + method);
    }
});
```

```python
import droidpy_android as android

android.call_host("app", "add", 20, 22)  # 42
```

- The handler receives the method name and an `Object[]` of converted
  arguments; it decides which method names are allowed. Python cannot look up
  arbitrary Java classes or obtain Java object handles.
- Supported values are `None`, `bool`, 64-bit `int`/`Long`, `float`/`Double`,
  `str`, `bytes`/`byte[]`, `list`/`tuple`/`List` and `dict`/`Map`; other
  values raise `TypeError`.
- Register with `registerHost(name, handler, true)` to run on the Android main
  thread (inline if already on the main thread, otherwise posted with a 30 s
  wait). The GIL is released while Java runs, so handlers can re-enter Python
  through generated bindings.
- The registry holds the handler strongly until `unregisterHost(name)` or
  `clearHosts()`; duplicate names are rejected. Unknown hosts/empty names and
  invalid methods follow the normal exception mapping (`ValueError`,
  `RuntimeError`).
- `DroidpyDiagnostics` reports `hostCallbacks` and `javaCallbackRefs` (JNI
  global references held by wrapped callbacks) to help check lifecycle
  cleanup; `DroidpyBridge.liveCallbackRefCount()` is also available in tests.

`generate_bindings` uses the droidpy JNI runtime by default (the M6.3 name
`runtime="jni"` is still accepted as an alias). Generated code imports only
`io.github.intersetwq.droidpy.runtime.DroidpyBridge`,
`DroidpyObject`, `DroidpyScope` and `PyException`; no third-party Java
bridge is required.

## Exceptions

Generated calls catch the runtime `io.github.intersetwq.droidpy.runtime.PyException`
and throw the generated `DroidpyException` (a `RuntimeException`). It exposes:

- `getPythonType()` - exception class name, for example `ValueError`;
- `getPythonMessage()` - exception message text;
- `getPythonTraceback()` - Python traceback trimmed to 40 lines / 6000
  characters;
- the original runtime `PyException` as the cause.

For app UI and logging use `DroidpyDebug.format(context, error)` from
`io.github.intersetwq.droidpy.runtime`: debuggable builds include the Python
traceback, while release builds return only the concise type/message head.
See [scaffolding.md](scaffolding.md#debug-tracebacks).

## Runtime diagnostics

Generated bridge classes expose `diagnostics()`, which returns a JSON runtime
health/version report including the core version. The same data is available
from `DroidpyDiagnostics.report()` / `formatReport()` in
`io.github.intersetwq.droidpy.runtime`:

```kotlin
HelloClient.initialize(applicationContext)
val report = DroidpyDiagnostics.formatReport(HelloCore.version())
val json = HelloCore.diagnostics()
```

It reports runtime/droidpy version, core version, payload id and install
timing, Python version, `sys.path`, wheel mode/list/count, loaded and available
native extension modules, preloaded shared libraries and live handle count.
It does not start Python on its own; it returns `started: false` before
initialization.

## Threading rules

- Every generated call enters Python synchronously on the calling thread and
  holds the GIL for the duration of the Python call. Temporary handles are
  released deterministically through a thread-local `DroidpyScope`.
- Kotlin `suspend fun <name>Await(...)` wrappers execute the blocking Python
  call on the shared daemon `droidpy-call` pool and resume from that worker; a
  `viewModelScope` coroutine resumes on the main dispatcher for UI updates.
- Do not run blocking or long-running Python calls on the Android main
  thread. Every exported function and bound method also gets a
  `<name>Async(...)` wrapper returning `CompletableFuture<BoxedResult>` (or
  `CompletableFuture<Void>` for `None`), executed on a shared daemon worker
  pool. Exceptions complete the future exceptionally.
- Callbacks run synchronously on the Python thread that invokes them. Keep
  callback implementations fast and post UI work to the main thread.
- Python objects, including handles, are not made thread-safe by droidpy;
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

## Kotlin bindings

Set `language = "kotlin"` to generate Kotlin-only bindings in the configured
Android namespace, or `language = "both"` to keep the Java API and add the
Kotlin API in the `<namespace>.kt` subpackage. The default remains `"java"`.
AGP 9's built-in Kotlin compilation handles `src/main/kotlin`; generated
Gradle projects still apply only `com.android.library` and need no extra
Kotlin Gradle plugin.

Kotlin output is idiomatic and does not wrap the generated Java classes:

- The typed client is a Kotlin `object` (`HelloClient`) with `@JvmStatic`
  methods, synchronous calls (`greet`), `CompletableFuture` wrappers
  (`greetAsync`) and `suspend fun` wrappers (`greetAwait`).
- Dataclasses become `data class` types with nullable Kotlin types
  (`String?`, `Item?`), read-only `List`/`Map` types and default arguments
  for Python defaults, optional fields, empty lists and empty maps.
- Bound Python classes become Kotlin classes implementing `AutoCloseable`
  with constructors, methods, properties (`val size`, `var label`), async and
  suspend wrappers, and deterministic `use { }` support.
- `Callable` parameters/returns become `fun interface` types whose single
  `call` method accepts Kotlin lambdas.
- `DroidpyException` becomes a Kotlin exception with `pythonType`,
  `pythonMessage` and `pythonTraceback` properties (in addition to the Java
  getters for Java callers).

| Python annotation | Kotlin type |
| --- | --- |
| `None` (return only) | `Unit` |
| `bool` | `Boolean` |
| `int` | `Long` |
| `float` | `Double` |
| `str` | `String` |
| `bytes` | `ByteArray` |
| `list[T]` | `List<T>` |
| `dict[str, T]` | `Map<String, T>` |
| `Optional[T]` | `T?` |
| `@dataclass` class | `data class` |
| `enum` class | `enum class` |
| exported regular class | class implementing `AutoCloseable` |
| `Callable[[...], R]` | `fun interface` (Kotlin lambdas work) |

The golden fixture covers the Kotlin output in
`tests/golden/bindings_demo_kotlin`, and `apps/readlater` consumes the
Kotlin-generated `ReadClient` (including `extractAwait`/`extractHtmlAwait`
suspend calls) from `examples/trafilatura_core`.

## Call profiling

Generated Java and Kotlin clients can optionally time every bridge entry
point (exported functions, bound methods and handle properties) without
changing the API:

```kotlin
DroidpyDiagnostics.setProfilingEnabled(true)
DroidpyDiagnostics.resetProfiling()
HelloClient.greet("profile")
HelloClient.echoBytes(byteArrayOf(1, 2))
val stats = DroidpyDiagnostics.profilingReport()
val entries = stats.getJSONObject("entries")
val greet = entries.getJSONObject("hello_core.api.greet")
println("${greet.getLong("calls")} calls, ${greet.getLong("avgNanos")} ns avg")
DroidpyDiagnostics.setProfilingEnabled(false)
```

- Profiling is disabled by default; the disabled path skips `System.nanoTime()`
  and does not create or update stats entries.
- `DroidpyDiagnostics.report()` always includes a `profiling` object with
  `enabled`, aggregate `calls`, `errors`, `totalNanos`, `totalMs`, and
  `entries` keyed by `module.function`, `module.Class.method` or
  `module.Class.property`. Each entry reports `calls`, `errors`, `totalNanos`,
  `avgNanos` and `maxNanos`.
- `formatReport()` adds a `profiling: enabled=... calls=... errors=...
  totalMs=...` line. `resetProfiling()` clears counters while preserving the
  enabled flag; `profilingReport()` returns just the profiling object.
- `Async`/`Await` wrappers call the same generated method, so they are counted
  once. Failures include `DroidpyException` and other runtime errors.
  Constructors, `close()` and internal callback conversions are not counted.
- The counters and timings are process-local and reset when the process
  exits. `DroidpyProfiler` exposes the same low-level `setEnabled`,
  `isEnabled`, `reset`, `measure` and `snapshot` API used by generated code.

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

- `droidpy bind --abis arm64-v8a` built a 9,438,951 B AAR and
  `--abis x86_64` built a 9,694,920 B AAR, each containing `HelloCore`,
  `HelloClient`, `DroidpyException`, the generated extras and the embedded
  CPython runtime/platform layer.
- The x86_64 API 36 emulator and the physical arm64-v8a Huawei DIO-AN00
  (Android 12) both passed the HTTP service checks (`/health`, auth,
  greetings create/list), typed checks (`greet`, `echoBytes`, async greeting,
  `ValueError`/`TypeError` mapping) and extras checks (`DroidpyFiles`,
  `DroidpyMedia`, `DroidpyPermissions`, `DroidpyForegroundService`). Both
  logged `DROIDPY_TYPED_RESULT: PASS`, `DROIDPY_EXTRAS_RESULT: PASS` and
  `DROIDPY_TEST_RESULT: PASS`.
- Host tests cover the full generated binding surface through the golden
  fixture: dataclass/enum/list/map/bytes/Optional conversions, callbacks in
  both directions, `CompletableFuture` wrappers, exception mapping, handle
  properties, leak report, idempotent close and use-after-close rejection.
- Kotlin bindings (2026-12-31): the golden Kotlin fixture compiles through
  `droidpy bind` with AGP 9 built-in Kotlin support (`language = "kotlin"`
  and `language = "both"` both built successfully for `x86_64`; the new
  `build-aar` job compiles the Kotlin fixture in CI). `examples/trafilatura_core`
  was rebuilt with `language = "kotlin"`; ReadLater's generated `ReadClient`
  uses `extractAwait` / `extractHtmlAwait` and passed the offline sample on
  the arm64 Huawei DIO-AN00 (Android 12, release APK 20,826,429 B) with
  `READLATER_SAMPLE_RESULT: PASS title=The Quiet Craft of Reading on Paper
  chars=1959`.
- Call profiling (2026-12-31): Java and Kotlin golden output covers the
  `DroidpyRuntime.profile` wrappers and `DroidpyProfiler` runtime, and the
  Kotlin fixture built an `x86_64` AAR. `tests/android-consumer` logged
  `DROIDPY_PROFILE_RESULT: PASS calls=3 errors=1 entries=2` and
  `DROIDPY_TEST_RESULT: PASS` on both the arm64 Huawei DIO-AN00 (Android 12)
  and the `x86_64` API 36 `notes_test` emulator. The consumer checks disabled
  profiling records nothing, enabled profiling counts greet/echo/failing
  fail_demo plus per-entry timings, `formatReport()` includes the summary,
  `resetProfiling()` clears counters, and disabling stops recording. Offline
  suite: 209 passed, 5 skipped.
- Not compiled/verified in this pass: Flow-based progress callbacks (Kotlin
  `fun interface` lambdas are generated); binding constructs outside the
  supported subset above; concurrent use of the same Python object without
  its own synchronization.
