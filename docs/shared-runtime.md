# Shared runtime, multiple cores and Maven

By default `droidpy bind` produces a self-contained AAR with its own CPython
runtime and payload. Starting with M5 it can also emit:

- a single **runtime AAR** (`droidpy-runtime`) that carries CPython, the
  standard-library payload, native runtime libraries, `libdroidpy_bridge.so`,
  the `io.github.intersetwq.droidpy.runtime.*` Java classes and
  `DroidpyRuntimeHost`;
- **feature AARs** that contain only the generated Java bridge/typed/extras
  classes, the core's pure-Python files plus pure dependency files in
  `assets/droidpy/cores/<core-id>.imy`, and any native wheel `.so` modules in
  `jni/<abi>/`. Extra shared libraries bundled inside wheels are namespaced
  as `libdroidpy_dep_<core-id>__<original-basename>` in the same `jniLibs`
  directory.

Feature AARs rely on the runtime AAR; an app embeds the runtime once and any
number of feature cores.

## Build a runtime and feature cores

Runtime artifacts are built for one Python version and one ABI at a time:

```bash
droidpy runtime build --python 3.14 --abis arm64-v8a -o dist
# -> dist/droidpy-runtime-0.1.0-cp314-arm64-v8a.aar (+ .json)
```

Then build each core with `--shared-runtime` and the matching runtime AAR:

```bash
droidpy bind -p examples/hello_core --abis arm64-v8a --shared-runtime \
  --runtime-aar dist/droidpy-runtime-0.1.0-cp314-arm64-v8a.aar -o dist/hello

droidpy bind -p path/to/fastapi_v2_copy --abis arm64-v8a --shared-runtime \
  --runtime-aar dist/droidpy-runtime-0.1.0-cp314-arm64-v8a.aar -o dist/fastapi
```

If `--runtime-aar` is omitted, `droidpy` looks for
`droidpy-runtime-<version>-cp<python>-<abi>.aar` in the project (or `-o`)
directory. It refuses mismatched Python versions or ABIs and requires a
droidpy runtime artifact.

The feature build resolves its requirements and packs every pure file from
the app and selected dependency wheels into one importable zip:

```
assets/droidpy/cores/<core-id>.imy   # pure .py/data files from app + wheels
jni/<abi>/libdroidpy_ext_<module><EXT_SUFFIX>.so
jni/<abi>/libdroidpy_dep_<core-id>__<original>.so   # bundled wheel shared libs
META-INF/droidpy/feature.json        # core id, asset, abi, python/runtime version
```

Native wheel modules remain Android JNI libraries in the app's APK instead of
being extracted from writable storage, so they can be loaded through the
runtime's `nativeLibraryDir` finder on Android 10+. The app must still set
`packaging.jniLibs.useLegacyPackaging = true` (or `expo.useLegacyPackaging=true`
for Expo) so the files are extracted and visible through `nativeLibraryDir`.

The runtime AAR records `META-INF/droidpy/runtime.json`; its sidecar `.json`
metadata includes `classifier` (`cp314-arm64-v8a`), `abi`, `runtime_version`,
`runtime_engine: "droidpy"`, payload ids and license rows. Feature metadata
adds a `runtime` block and `feature_asset`.

## How loading works

The runtime `DroidpyBridge.initialize(context)` installs the stdlib payload
once, starts CPython using `libdroidpy_bridge.so`, initializes
`DroidpyPlatform`, and installs the native-extension finder over
`nativeLibraryDir`. On the first shared core call,
`DroidpyRuntimeHost.ensureCore(application, coreId, assetPath)`:

1. calls `DroidpyBridge.initialize(application)` if needed; Python
   initialization scans `nativeLibraryDir` and preloads every namespaced
   `libdroidpy_dep_*.so` with `RTLD_GLOBAL` before extension modules load;
2. hashes `assets/droidpy/cores/<core>.imy` with SHA-256;
3. extracts it to `filesDir/droidpy/cores/<core>/<sha256>/` if that version
   is not already complete, removing stale extracted versions for that core;
4. calls `DroidpyBridge.addSysPath(extractedDirectory)` and remembers the
   core registration for the process.

Every later core only adds its own extracted directory. Native wheel modules
from all feature AARs are merged into the app's `jniLibs` and loaded by the
runtime finder, so two features can use different native packages in the same
interpreter.

## Gradle consumption

### Local AAR files

```kotlin
android {
    defaultConfig { ndk { abiFilters += "arm64-v8a" } }
    packaging { jniLibs { useLegacyPackaging = true } }
}

dependencies {
    implementation(files("libs/droidpy-runtime-0.1.0-cp314-arm64-v8a.aar"))
    implementation(files("libs/hello_core-0.1.0-android.aar"))
    implementation(files("libs/fastapi_v2_core-0.1.0-android.aar"))
}
```

### Local Maven repository

`droidpy publish` writes the AAR, a POM and SHA-1/SHA-256/SHA-512/MD5
checksums into standard Maven layout:

```bash
droidpy publish dist/droidpy-runtime-0.1.0-cp314-arm64-v8a.aar --repo-dir dist/maven
droidpy publish dist/hello/hello_core-0.1.0-android.aar --repo-dir dist/maven
droidpy publish dist/fastapi/fastapi_v2_core-0.1.0-android.aar --repo-dir dist/maven
```

Artifact IDs include the Python/ABI classifier, and the feature POM depends
on the matching runtime artifact with compile scope:

```kotlin
repositories {
    maven { url = uri("dist/maven") }
    google()
    mavenCentral()
}

dependencies {
    implementation("io.github.intersetwq.droidpy:hello_core-cp314-arm64-v8a:0.1.0")
    implementation("io.github.intersetwq.droidpy:fastapi_v2_core-cp314-arm64-v8a:0.1.0")
    // droidpy-runtime-cp314-arm64-v8a:0.1.0 is pulled transitively by each POM.
}
```

The POM carries `droidpy.python.version`, `droidpy.abi`,
`droidpy.classifier` and `droidpy.runtime.version` properties. Use
`--group-id`, `--artifact-id` and `--version` to override coordinates.

### GitHub Packages and signing hooks

Pass `--url` plus `--username`/`--password` (token) to upload the same files
with HTTP PUT, for example GitHub Packages at
`https://maven.pkg.github.com/<owner>/<repo>`. `--gpg-key KEYID` produces
detached ASCII-armored `.asc` signatures for the AAR and POM via `gpg`.

## Conflict and upgrade rules

- **One Python version and ABI per app.** Every core and the runtime must use
  the same `[android] python_version` and target ABI; the feature build checks
  the runtime metadata and fails early on mismatch. Build a separate runtime
  and feature set for each ABI (`arm64-v8a`, `x86_64`) and Python version.
- **Generated Java names must be unique.** Each core needs its own
  `[android] namespace` (and Java class names); two cores sharing a package
  and class name will collide at compile time.
- **Top-level Python packages are shared.** All feature directories are on one
  `sys.path`; the most recently registered core's directory is first. If two
  cores ship different versions of the same top-level package, the later
  registered core wins for imports made after that point. Align shared
  dependency versions across cores (or rename the package) to avoid surprises.
- **Native modules are merged by filename.** Two features shipping the same
  extension module filename for the same ABI will collide in `jniLibs`; align
  versions or keep those features in separate apps. Native modules are stored
  as `libdroidpy_ext_<module><EXT_SUFFIX>.so` so Android release installs
  extract them.
- **Bundled shared libraries are namespaced per feature.** A wheel library
  such as `pkg.libs/libfoo.so` is shipped as
  `libdroidpy_dep_<core-id>__libfoo.so` and preloaded by its ELF DT_SONAME
  before extensions import. The bundled library must have a DT_SONAME that
  matches the extension's DT_NEEDED entry (standard wheel/patchelf practice).
  If two features bundle the same original filename, Python initialization
  fails with a clear `native shared library collision` error naming both
  features instead of letting one silently shadow the other.
- **Extras are per core.** Provider authorities and notification channel ids
  already include the core namespace, so two cores can enable extras together;
  their generated Java classes must not share a package.
- **Upgrading the runtime.** A runtime AAR can be replaced independently as
  long as its Python version and ABI match the feature AARs. Extracted feature
  directories are keyed by the asset SHA-256, so an app upgrade extracts new
  features and cleans stale directories per core.
- **Feature upgrades.** Rebuild or publish one feature AAR at a time; each
  feature asset has its own hash and directory.

## Verification

`tests/dual-core-consumer` embeds one `droidpy-runtime` and two feature AARs
(`hello_core` with typed bindings/extras and a uniquely named `fastapi_v2_core`
with `pydantic-core`/`orjson` recipe wheels and their native modules in
`jniLibs`).

arm64-v8a build results (2026-12-30, 0.2.0 runtime):

- runtime AAR `droidpy-runtime-0.2.0-cp314-arm64-v8a.aar`: 9,408,530 B;
- `hello_core` feature AAR: 33,915 B; `fastapi_v2_core` feature AAR:
  3,774,851 B;
- dual-core debug APK logged `DROIDPY_DUAL: hello 200 {"status": "ok",
  "version": "0.1.0", "python": "3.14.8"}`,
  `DROIDPY_DUAL: fastapi_v2 200 {"status":"ok","version":"0.1.0",
  "python":"3.14.8","orjson":"3.13.0"}`,
  `DROIDPY_DUAL_RESULT: PASS hello=200 greet=true echo=true fastapi_v2=200`
  and `DROIDPY_TEST_RESULT: PASS` on the arm64-v8a Huawei DIO-AN00
  (Android 12);
- the shared interpreter log reports one `libpython3.14.so`; feature native
  modules are merged into the APK's `jni/arm64-v8a/` and loaded through
  `nativeLibraryDir`.

x86_64 build results: runtime AAR 9,664,331 B; `hello_core` feature 33,913 B;
`fastapi_v2_core` feature 3,992,679 B. On the `notes_test` x86_64 emulator
(API 36), the dual-core debug APK logged `DROIDPY_DUAL: hello 200
{"status": "ok", "version": "0.1.0", "python": "3.14.8"}`,
`DROIDPY_DUAL: fastapi_v2 200 {"status":"ok","version":"0.1.0",
"python":"3.14.8","orjson":"3.13.0"}`, `DROIDPY_DUAL_RESULT: PASS
hello=200 greet=true echo=true fastapi_v2=200` and
`DROIDPY_TEST_RESULT: PASS`.

### Extra bundled shared libraries (P1.3)

Verified 2026-12-31 with a dual-core app containing `hello_core` and a
synthetic native feature (`sharedprobe_core`) whose extension module
`_probe` links against a bundled `sharedprobe.libs/libdroidpy_probe_dep.so`.
The feature AAR packages it as
`jni/<abi>/libdroidpy_dep_sharedprobe_core__libdroidpy_probe_dep.so`; the
feature metadata records both `native_modules` and `native_libraries`.

- Runtime AARs: 9,414,027 B (`arm64-v8a`) / 9,670,022 B (`x86_64`).
- `hello_core` feature AAR: 33,880 B / 33,878 B.
- `sharedprobe_core` feature AAR: 17,446 B / 17,483 B.
- On the arm64 Huawei DIO-AN00 (Android 12) and `x86_64` `notes_test`
  emulator (API 36), the debug APK logged
  `Python initialized: ... preloaded=1`, then
  `DROIDPY_DUAL_RESULT: PASS hello=200 greet=true
  probe=sharedprobe=1.0.0 value6=45` and `DROIDPY_TEST_RESULT: PASS`.

`droidpy wheel verify` also accepts the synthetic wheel (extension
DT_NEEDED `libdroidpy_probe_dep.so` plus the bundled library) on both ABIs.

## Limits

- Split mode is single-ABI per artifact and per build. `x86_64` and
  `arm64-v8a` need separate runtime and feature artifacts (classified in
  Maven).
- Feature assets are pure-Python trees; native extension modules must be
  Android wheels. Extra shared libraries bundled in wheels are shipped in
  `jniLibs` as namespaced files and must carry a matching DT_SONAME. Two
  features bundling the same original library filename are rejected at
  Python initialization with a collision error.
- GitHub Packages upload and GPG signing are implemented in `droidpy publish`
  but were only tested locally (layout/POM/checksums); no remote token or GPG
  key was used in verification.
