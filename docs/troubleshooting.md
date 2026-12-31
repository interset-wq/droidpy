# Troubleshooting

## Build and tooling

### `droidpy` is not found

Install the tool (`pip install -e .` for a checkout) or run it from the
repository root with `PYTHONPATH=.:` (`python3 -m droidpy ...`).

### No matching build-machine Python

Payload packaging and preflight run under a build-machine Python whose
major.minor matches `[android] python_version`. Install one (for example
`uv python install 3.14`) or set `[android] build_python` or
`DROIDPY_BUILD_PYTHON`.

### `missing CPython runtime library: .../libssl_python.so`

The local CPython prefix is incomplete. CPython 3.14 downloads the official
PEP 738 prefix automatically under
`~/.cache/droidpy/wheel-build/pythons/`; CPython 3.13 has no official Android
tarball and needs a complete source-built prefix pointed to by
`DROIDPY_PYTHON_PREFIX_3_13` (see [wheel-recipes.md](wheel-recipes.md)).
The prefix must contain the runtime libraries (`libpython*`, `libssl*`,
`libcrypto*`, `libsqlite3*`) and `lib-dynload` modules for the target ABI.

### Preflight reports no usable wheel

Native dependencies need an Android wheel matching the target Python
(`cp3XX-cpXX-android_<minSdk>_<abi>`). Provide one through `[python]
wheelhouse`, a local `.whl` path in `requirements`, or an `index_url` serving
the wheel. `droidpy wheel verify <file>.whl --python 3.14 --abis arm64-v8a`
checks the tag, ELF machine, 16 KB page alignment, `PyInit_*` export and
dynamic dependencies. Desktop (`manylinux`, `macosx`, `win_amd64`) and sdist
files are not accepted during `bind`.

### Preflight is slow or offline build fails

Preflight caches results for 24 hours in
`<project>/.droidpy/cache/preflight/`. `bind` needs a resolved wheel list;
for offline builds place all wheels in a local `wheelhouse` or local PEP 503
`index_url`. Only run one Gradle/NDK build at a time on memory-constrained
machines.

### GPL/AGPL dependency rejected

Packaging rejects GPL/AGPL classifiers and SPDX terms. Replace the dependency
or remove it from the bundle; the license rows for accepted packages are
recorded in the artifact metadata JSON and summarized in `NOTICE`.

### Gradle runs out of memory or builds are killed

Build one ABI per invocation (`--abis arm64-v8a` or `--abis x86_64`), never
run Gradle/Flutter builds in parallel, and keep the documented Gradle/Kotlin
daemon memory settings for small machines (`-Xmx1536m`, Kotlin daemon
`-Xmx768m`, parallel off, max workers 2).

## Runtime and consumer apps

### Checking app integration and runtime diagnostics

Run `droidpy inspect --app <app-dir> --abi <arm64-v8a|x86_64>` (or
`droidpy doctor` from a scaffolded app root) to check the Gradle module,
`useLegacyPackaging`, `minSdk`, ABI filters, AAR references and runtime
layout. At runtime call the generated `<Pascal>Core.diagnostics()` or
`DroidpyDiagnostics.formatReport()` to print droidpy/Python/core versions,
payload id, wheel list/mode, loaded native modules, live handles, wrapped
callback references, host callback count and the optional bridge profiling
summary (`DroidpyDiagnostics.setProfilingEnabled(true)`). Use
`DroidpyDebug.format(context, error)` to include `DroidpyException` Python
tracebacks in debug builds while keeping release UI concise. See
[scaffolding.md](scaffolding.md).

### Starting a new Kotlin Compose app

Use `droidpy new <name> --template compose`. The generated project includes a
stdlib-only core, `droidpy.toml`, a Kotlin Compose activity using generated
`suspend` bindings, a diagnostics card, `gradle.properties` tuned for
low-memory hosts, and `scripts/build-android.sh` (one ABI per invocation).

### Missing native modules or `UnsatisfiedLinkError`

Set `packaging.jniLibs.useLegacyPackaging = true` in the app module (Expo:
`"expo": { "useLegacyPackaging": true }`). Without it Android may not extract
native modules to `nativeLibraryDir`, which the droidpy loader requires.
Also check that `abiFilters` in the app matches an ABI inside the AAR; the APK
should contain `lib/<abi>/libpython3.*.so` and `libdroidpy_bridge.so`.

### Release build fails with `Failed to import encodings module`, `No module named 'math'`, or `NoSuchMethodError` for `DroidpyPlatform`

Rebuild the AARs and app with droidpy 0.2.0 or newer. Android extracts only
`lib*.so` entries from APK `lib/<abi>/` for release (non-debuggable) installs,
so droidpy stores Python extension modules as
`libdroidpy_ext_<module><EXT_SUFFIX>.so` and preloads `zlib` during Python
startup. AARs also include `consumer-rules.pro` rules that keep the runtime JNI
classes and generated API names. Debug installs extract every `.so`, which is
why the problem may only appear in release builds. Do not remove those AAR
consumer rules from custom app ProGuard configurations.

### A pure-Python library cannot find its package data file

By default pure wheels are imported directly from `.whl` zip archives on
`sys.path`. Package data reads via `open(Path(__file__).parent / "file")` or
`configparser.read()` fail inside a zip, even though `importlib.resources`
works. Either read the resource with `importlib.resources.files(package)` and
pass the parsed object explicitly, or opt into extracted pure wheels:

```toml
[python]
wheel_files = "extract"
```

With `extract`, first start after an install or upgrade atomically unpacks the
payload wheels into a versioned
`filesDir/droidpy/payloads/<payload_id>/site-packages` directory (temp tree +
rename) and adds that directory to `sys.path` instead of the `.whl` archives.
Complete trees are reused on later starts; interrupted temp trees are rebuilt
and stale payload directories are removed by the existing payload cleanup.
Native `.so` modules are skipped during extraction and still load from
`nativeLibraryDir`. The trade-off is one-time extraction time and uncompressed
wheel storage (~7.35 MB extracted `site-packages` for the `trafilatura_core` example); the default
remains `"zip"`. Shared-runtime feature cores ship an `.imy` asset that
`DroidpyRuntimeHost` already extracts, so their package data works in both
modes.

### AAR is larger than needed / optional stdlib trimming

The runtime already omits stdlib test suites, `idlelib`, `tkinter`, `venv`,
`ensurepip`, `curses`, `lib2to3` and similar build-time modules. For smaller
artifacts, opt into omitting additional stdlib modules with a relative path
list in `droidpy.toml`:

```toml
[python]
stdlib_exclude = ["unittest", "xmlrpc", "pydoc.py"]
```

Entries match a top-level module/directory or a nested path; `droidpy_loader.py`
and `_droidpy_runtime.py` cannot be removed. Only exclude modules you know the
app and all dependencies never import; missing modules fail at runtime with
`ImportError`. The payload id changes with the trimmed stdlib, so upgrades
replace stale payloads cleanly. See [benchmarks.md](benchmarks.md) for measured
size and startup trade-offs.

### `No usable temporary directory` or temp-file failures

Android has no writable `/tmp`. Since M6.5 the loader points `TMPDIR` and
`tempfile.tempdir` at a writable directory under `filesDir/tmp`, which fixes
packages such as `certifi` and `importlib.resources`. Python code in a core
should use `tempfile` rather than hard-coding `/tmp`.

### Loopback HTTP request fails with `Cleartext HTTP traffic not permitted`

The AAR manifest merges `INTERNET`, but cleartext policy belongs to the app:
set `android:usesCleartextTraffic="true"` on the app's `<application>` (or a
network security config allowing `127.0.0.1`).

### Authenticated calls return 401 after activity recreation

The Python service keeps its bearer token in process-global state. If the
Android activity is recreated without a process restart, generating a new
token in the new activity instance produces mismatches. Keep the port and
token in process-wide (static/companion) state, as both example apps do.

### Only one runtime per app

Embed either one self-contained AAR or one shared runtime AAR plus feature
AARs. Do not put two self-contained runtime AARs in the same app. In split
mode, the runtime and every feature must use the same Python version and ABI;
`--shared-runtime` builds require exactly one ABI.

### Split-mode feature build rejects a wheel

Feature AARs carry pure-Python files in `.imy` assets and native extension
modules in `jni/<abi>/`. Native wheels that also bundle additional shared
libraries are rejected in split mode; link those libraries statically into
the extension wheel or use a full (self-contained) AAR.

## Emulator and CI

### Emulator smoke is skipped in GitHub Actions

GitHub-hosted Linux runners do not expose KVM, and the API 36 `x86_64`
emulator refuses software CPU emulation, so `emulator-smoke.yml` records a
notice and skips its emulator steps. Set the repository variable
`DROIDPY_EMULATOR_RUNNER_JSON` to a self-hosted Linux runner with KVM:

```bash
gh variable set DROIDPY_EMULATOR_RUNNER_JSON --body '["self-hosted","linux","x64","kvm"]'
```

Run the same check locally with
`./scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64`.

### `device-smoke` is skipped in GitHub Actions

`device-smoke.yml` needs an attached `arm64-v8a` device visible to `adb`.
Register a self-hosted Linux runner with the device authorized for its user
and set:

```bash
gh variable set DROIDPY_DEVICE_RUNNER_JSON --body '["self-hosted","linux","x64","android-device"]'
```

The workflow records a notice and skips the build/smoke steps on runners with
no `adb` or no authorized arm64 device. Run the same check locally with
`./scripts/ci-emulator-smoke.sh --serial <device-serial> --abi arm64-v8a`.

### Emulator starts but screenshots are black

With `-gpu swiftshader_indirect`, `adb screencap` can return black frames
even when the UI hierarchy and app logs are healthy. Inspect logcat and
`uiautomator dump` first.
