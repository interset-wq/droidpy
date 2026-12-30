# Shared runtime, multiple cores and Maven

By default `pymobile bind` produces a self-contained AAR with its own CPython
runtime. Starting with M5 it can also emit:

- a single **runtime AAR** (`pymobile-runtime`) that carries CPython, the
  standard library, Chaquopy bootstrap/native libraries and
  `io.github.intersetwq.pymobile.runtime.PymobileRuntimeHost`;
- **feature AARs** that contain only the generated Java bridge/typed/extras
  classes, the core's Python sources and its resolved wheels.

Feature AARs rely on the runtime AAR; an app embeds the runtime once and any
number of feature cores.

## Build a runtime and feature cores

Runtime artifacts are built for one Python version and one ABI at a time:

```bash
pymobile runtime build --python 3.14 --abis arm64-v8a -o dist
# -> dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar (+ .json)
```

Then build each core with `--shared-runtime` and the matching runtime AAR:

```bash
pymobile bind -p examples/qilv_core --abis arm64-v8a --shared-runtime \
  --runtime-aar dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar -o dist/qilv

pymobile bind -p path/to/fastapi_v2_copy --abis arm64-v8a --shared-runtime \
  --runtime-aar dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar -o dist/fastapi
```

If `--runtime-aar` is omitted, `pymobile` looks for
`dist/pymobile-runtime-<version>-cp<python>-<abi>.aar` in the project (or `-o`)
directory. It refuses mismatched Python versions or ABIs.

The feature build still uses Chaquopy under the hood to compile the Python
sources and resolve/install wheels, then strips the runtime pieces and repacks
the Python files into one asset:

```
assets/pymobile/cores/<core-id>.imy   # app.imy + requirements-common.imy + requirements-<abi>.imy
META-INF/pymobile/feature.json        # core id, asset, abi, python/runtime version
```

The runtime AAR records its own `META-INF/pymobile/runtime.json`; the sidecar
`.json` metadata includes `classifier` (`cp314-arm64-v8a`), `abi`,
`runtime_version` and, for features, the `runtime` block.

## How loading works

When any generated bridge (`QilvCore.start`, `FastapiV2Core.start`,
`QilvClient.initialize`, ...) runs in split mode, it calls
`PymobileRuntimeHost.ensureCore(application, coreId, assetPath)` instead of
starting Python itself. The host:

1. starts `Python` with Chaquopy's `AndroidPlatform` once per process;
2. reads `assets/pymobile/cores/<core>.imy` and hashes it with SHA-256;
3. extracts it to `filesDir/pymobile/cores/<core>/<sha256>/` if that version
   is not already complete, removing stale extracted versions for that core;
4. inserts the extracted directory at the front of `sys.path` and remembers
   the registration for the process.

The extracted directory contains `.pyc` sources and wheel files (`.so` for
recipe wheels), so normal Python imports load them from the
shared interpreter. Every later core only adds its own directory.

## Gradle consumption

### Local AAR files

```kotlin
android {
    defaultConfig { ndk { abiFilters += "arm64-v8a" } }
}

dependencies {
    implementation(files("libs/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar"))
    implementation(files("libs/qilv_core-0.1.0-android.aar"))
    implementation(files("libs/fastapi_v2_core-0.1.0-android.aar"))
}
```

### Local Maven repository

`pymobile publish` writes the AAR, a POM and SHA-1/SHA-256/SHA-512/MD5
checksums into standard Maven layout:

```bash
pymobile publish dist/pymobile-runtime-0.1.0-cp314-arm64-v8a.aar --repo-dir dist/maven
pymobile publish dist/qilv/qilv_core-0.1.0-android.aar --repo-dir dist/maven
pymobile publish dist/fastapi/fastapi_v2_core-0.1.0-android.aar --repo-dir dist/maven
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
    implementation("io.github.intersetwq.pymobile:qilv_core-cp314-arm64-v8a:0.1.0")
    implementation("io.github.intersetwq.pymobile:fastapi_v2_core-cp314-arm64-v8a:0.1.0")
    // pymobile-runtime-cp314-arm64-v8a:0.1.0 is pulled transitively by each POM.
}
```

The POM carries `pymobile.python.version`, `pymobile.abi`,
`pymobile.classifier` and `pymobile.runtime.version` properties. Use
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
- **Extras are per core.** Provider authorities and notification channel ids
  already include the core namespace, so two cores can enable extras together;
  their generated Java classes must not share a package.
- **Upgrading the runtime.** A runtime AAR can be replaced independently as
  long as its Python version and ABI match the feature AARs. Extracted core
  directories are keyed by the asset SHA-256, so an app upgrade extracts new
  features and cleans stale directories per core. Feature AARs record the
  runtime version they were built against in metadata and POM properties.
- **Feature upgrades.** Rebuild or publish one feature AAR at a time; each
  feature asset has its own hash and directory.

## Verified

`tests/dual-core-consumer` embeds one `pymobile-runtime` and two feature AARs
(`qilv_core` with typed bindings/extras and a uniquely named `fastapi_v2_core`
with `pydantic-core`/`orjson` recipe wheels). It ran on the `arm64-v8a` Huawei
DIO-AN00 (Android 12) and `x86_64` `notes_test` emulator (Android 16), logging
`PYMOBILE_DUAL_RESULT: PASS` and `PYMOBILE_TEST_RESULT: PASS`; the APK contains
one `libpython3.14.so` and one `assets/chaquopy/bootstrap.imy`. A local Maven
repository generated by `pymobile publish` was also resolved by Gradle for the
consumer on both targets (feature POMs bringing the runtime transitively).
Details are in the root `README.md`.

## Limits

- The runtime is still Chaquopy 17.2.0 (with our split packaging and host
  injection) until M6 replaces it; `pymobile-runtime` is versioned separately
  from feature AARs but currently shares the toolchain version.
- Split mode is single-ABI per artifact and per build. `x86_64` and
  `arm64-v8a` need separate runtime and feature artifacts (classified in Maven).
- Native wheels verified in split mode are the recipe wheels
  (`pydantic-core`, `orjson`, etc.) whose extensions depend only on
  `libpython`/`libc`/`libm`/`libdl`. Wheels that bundle extra shared libraries
  under `chaquopy/lib` (some Chaquopy-index packages) are not verified in split
  mode yet.
- GitHub Packages upload and GPG signing are implemented in `pymobile publish`
  but were only tested locally (layout/POM/checksums); no remote token or GPG
  key was used in verification.
