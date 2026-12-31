# Android wheel recipes and the droidpy wheel index

`droidpy wheel` builds native and pure Python wheels for the Android targets
supported by `droidpy.toml` (`arm64-v8a`, `x86_64`, `minSdk 24+`, CPython
3.13 / 3.14) from declarative recipes, verifies them, and turns them into a
PEP 503 simple index.

```bash
# Build every wheel a recipe declares (Python major.minor x ABI)
python3 -m droidpy wheel build orjson

# Restrict to one Python version / ABI (one ABI at a time when memory is tight)
python3 -m droidpy wheel build lxml --python 3.14 --abis x86_64

# Verify tags, ELF architecture, 16 KB page alignment, PyInit symbols and
# dynamic dependencies
python3 -m droidpy wheel verify dist/wheels/lxml-6.2.1-cp314-cp314-android_24_x86_64.whl \
  --python 3.14 --abis x86_64

# Generate a PEP 503 simple index (wheels at the index root, project pages in
# <name>/index.html)
python3 -m droidpy wheel index dist/wheels --output index/simple

# Build one native library recipe only and print its sysroot prefix
python3 -m droidpy wheel build libxml2 --abis x86_64
```

By default wheels are written to `dist/wheels` and build state lives in
`~/.cache/droidpy/wheel-build` (override with `--work-dir` or
`DROIDPY_WHEEL_WORK`). Recipes are resolved by directory name under
`recipes/`, or by passing a path to a recipe directory / `recipe.toml`
(`--recipes-dir` or `DROIDPY_RECIPES_DIR` overrides the root).

## Recipe format

Every recipe is a `recipe.toml` inside a directory:

```toml
[recipe]
name = "orjson"              # distribution name (PyPI name for source = "pypi")
version = "3.13.0"
kind = "python"              # "python" (wheel) or "library" (native static library)
source = "pypi"              # "pypi", an http(s) URL, or a local path relative to the recipe dir
# sha256 = "..."             # required/optional integrity check for URL/download sources
build-backend = "maturin"    # python: maturin | setuptools; library: cmake | autotools | openssl
python-versions = ["3.14"]  # python recipes only: 3.13 / 3.14
abis = ["arm64-v8a", "x86_64"]
min-sdk = 24                 # also the android_<min-sdk>_<abi> wheel platform tag
deps = []                    # library recipe names built into the sysroot first
patches = ["patches/fix.py"] # Python scripts run as: python patch.py <source dir>
build-requires = ["setuptools>=68", "wheel"]
build-args = []              # extra arguments for maturin / pip wheel / autotools configure / OpenSSL Configure
cmake-args = []              # library recipes only
test-import = "orjson"       # recorded for device import tests

[env]                        # optional extra environment variables for the build
FOO_ROOT = "{dep:zlib}"      # {dep:<name>} -> dependency prefix, {prefix} -> own prefix
```

Field notes:

- `source = "pypi"` fetches the release JSON for `name == version` and uses the
  `.tar.gz` (or `.zip`) sdist; set `DROIDPY_PYPI_PACKAGES_MIRROR` to rewrite
  `files.pythonhosted.org` URLs to a mirror.
- Patch scripts receive the extracted source directory as `sys.argv[1]` and are
  applied to a fresh copy per Python version + ABI build.
- Library recipes build static libraries/headers into
  `<work>/sysroots/<abi>-api<min-sdk>/<name>-<version>/` and prune `*.so*` from
  the install prefix so Python wheels link the libraries in. `cmake-args` and
  `[env]` values can reference `{prefix}` and `{dep:<recipe>}`.
- `test-import` is metadata for device-side smoke tests; `wheel verify` checks
  the artifact structure, not the import. Native wheels may bundle extra
  shared libraries (for example `pkg.libs/libfoo.so`); `wheel verify` accepts
  a DT_NEEDED entry when it matches a bundled library and still checks every
  bundled `.so` for ABI, 16 KB page alignment and allowed dependencies. In
  shared-runtime feature AARs these libraries are namespaced per core and
  preloaded before extension imports.

## Build backends

| Backend | Used by | What it does |
| --- | --- | --- |
| `cmake` | libraries | NDK toolchain file, `ANDROID_ABI`, `ANDROID_PLATFORM=android-<min-sdk>`, `BUILD_SHARED_LIBS=OFF`, `CMAKE_POSITION_INDEPENDENT_CODE=ON`, installs into the sysroot, prunes shared objects |
| `autotools` | libraries | `./configure --host=<triplet> --prefix=<sysroot> --enable-static --disable-shared` + `make install` (release tarballs with an existing `configure` script) |
| `openssl` | libraries | Perl `Configure android-arm64` / `android-x86_64` with NDK tools, `--libdir=lib`, `no-shared no-tests no-apps no-docs` + `make install_sw` |
| `maturin` | Rust/PyO3 wheels | host build venv for `build-requires`, `uvx maturin build --release --target <rust triple> --interpreter <venv> --strip` with `PYO3_CROSS*`, `PYO3_PYTHON`, dependency `PKG_CONFIG_PATH`, Cargo linker config and Rust target setup; `Cargo` uses the rsproxy mirror by default |
| `setuptools` | C/C++ extension wheels | Host venv for the same Python major.minor (`uv venv --seed`), target sysconfig shim, `pip wheel --no-build-isolation --no-deps` |

The setuptools backend cross-compiles with the target's own sysconfig data:

1. CPython 3.14 uses the official python.org Android embeddable prefix
   (`python-3.14.8-<triplet>.tar.gz`, headers + `libpython3.14.so` + sysconfig
   data), downloaded and cached once into `<work>/pythons/`.
2. `prepare_target_shim` rewrites the target sysconfig data paths to the cached
   prefix and current NDK, and drops a `sitecustomize.py` that points
   `sysconfig.get_paths()` at the target and reports
   `sysconfig.get_platform() == android_<min-sdk>_<abi>`.
3. The build runs the host Python with that shim, `CC/CXX/AR/RANLIB/NM/STRIP`
   set to the NDK tools (`<triplet><min-sdk>-clang`), dependency `-I/-L` flags,
   `PKG_CONFIG_PATH` pointing at dependency `.pc` files, and an `LDSHARED`
   that links extensions against `libpython`, `-lm` and `-ldl` with
   `-Wl,-z,max-page-size=16384` (16 KB page support).

CPython 3.13 does not have an official Android release tarball yet. Build a
3.13 prefix from source and expose it either through the environment variable
`DROIDPY_PYTHON_PREFIX_3_13` or by placing it at
`<work>/pythons/cpython-3.13-<triplet>/prefix` (for example
`cpython-3.13-x86_64-linux-android/prefix`). The prefix must contain
`include/python3.13/Python.h`, `lib/libpython3.13.so` and
`lib/python3.13/_sysconfigdata__android_<triplet>.py`.

The prefix used for the verified 3.13 wheels was built like this (CPython
3.13.16, NDK 28.2.13676358, API 24; about 10 minutes per ABI after the build
Python is ready):

```bash
curl -4 -LO https://www.python.org/ftp/python/3.13.16/Python-3.13.16.tar.xz
tar xJf Python-3.13.16.tar.xz
cd Python-3.13.16
# The 3.13 Android scripts pin NDK 27.3; this work used the installed NDK 28.2.
sed -i 's/^ndk_version=.*/ndk_version=28.2.13676358/' Android/android-env.sh
export ANDROID_HOME=/path/to/android-sdk ANDROID_API_LEVEL=24
./Android/android.py build build
./Android/android.py build x86_64-linux-android
./Android/android.py build aarch64-linux-android
# Then link each prefix into the wheel builder cache:
ln -s "$PWD/cross-build/x86_64-linux-android/prefix" \
  ~/.cache/droidpy/wheel-build/pythons/cpython-3.13-x86_64-linux-android/prefix
ln -s "$PWD/cross-build/aarch64-linux-android/prefix" \
  ~/.cache/droidpy/wheel-build/pythons/cpython-3.13-aarch64-linux-android/prefix
```

`android.py` downloads prebuilt Android dependencies from GitHub releases; a
transient `github.com` connection reset while fetching `xz-5.4.6-1` for
`aarch64-linux-android` was retried manually without changing anything else.

## Current recipes

| Recipe | Version | Kind / backend | Python | Deps | Notes |
| --- | --- | --- | --- | --- | --- |
| `orjson` | 3.13.0 | python / maturin | 3.14 | - | AVX512 cfg patch for cross builds |
| `pydantic-core` | 2.50.5 | python / maturin | 3.14 | - | |
| `lxml` | 6.2.1 | python / setuptools | 3.13, 3.14 | zlib, libxml2, libxslt | drops `-lrt` for Bionic; libxml2 built without iconv |
| `pillow` | 13.0.0 | python / setuptools | 3.13, 3.14 | zlib, libjpeg-turbo | platform guessing and optional codecs disabled; JPEG + zlib enabled |
| `pyyaml` | 6.0.5 | python / setuptools | 3.13, 3.14 | libyaml | builds the `_yaml` C extension |
| `regex` | 2026.12.32 | python / setuptools | 3.14 | - | patches `timespec_get` to `clock_gettime` for API 24 |
| `aiohttp` | 3.14.5 | python / setuptools | 3.14 | - | vendored llhttp C parser/writer extensions |
| `frozenlist` | 1.8.0 | python / setuptools | 3.14 | - | Cython extension |
| `multidict` | 7.3.0 | python / setuptools | 3.14 | - | C extension |
| `propcache` | 0.5.4 | python / setuptools | 3.14 | - | Cython extension |
| `yarl` | 1.25.1 | python / setuptools | 3.14 | - | Cython URL extension |
| `zstandard` | 0.26.0 | python / setuptools | 3.14 | - | C extension over bundled zstd sources |
| `cryptography` | 51.0.1 | python / maturin | 3.14 | openssl | static OpenSSL 3.5.10, `.abi3.so`; host `cffi` build requirement |
| `zlib` | 1.3.1 | library / cmake | - | - | |
| `libxml2` | 2.13.5 | library / cmake | - | - | no iconv/ICU/zlib/lzma |
| `libxslt` | 1.1.43 | library / cmake | - | libxml2 | profiler enabled (needed by lxml) |
| `libjpeg-turbo` | 3.0.4 | library / cmake | - | - | static, SIMD and tools disabled |
| `libyaml` | 0.2.5 | library / cmake | - | - | |
| `openssl` | 3.5.10 | library / openssl | - | - | static libssl/libcrypto; no shared/tests/apps/docs |

## Verified builds (2026-12-30)

Built from the recipes with `droidpy wheel build` on this machine (NDK
28.2.13676358, official CPython 3.14.8 Android prefix for 3.14, CPython 3.13.16
source build for 3.13) and accepted by `droidpy wheel verify`:

| Recipe | CPython | ABI | Wheel | Size |
| --- | --- | --- | --- | --- |
| `orjson 3.13.0` | 3.14 | `x86_64`, `arm64-v8a` | `orjson-3.13.0-cp314-cp314-android_24_<abi>.whl` | 289 KB / 280 KB |
| `pydantic-core 2.50.5` | 3.14 | `x86_64`, `arm64-v8a` | `pydantic_core-2.50.5-cp314-cp314-android_24_<abi>.whl` | 2.4 MB / 2.2 MB |
| `lxml 6.2.1` | 3.14 | `x86_64`, `arm64-v8a` | `lxml-6.2.1-cp314-cp314-android_24_<abi>.whl` | 6.0 MB / 5.8 MB |
| `pillow 13.0.0` | 3.14 | `x86_64`, `arm64-v8a` | `pillow-13.0.0-cp314-cp314-android_24_<abi>.whl` | 1.4 MB / 1.5 MB |
| `pyyaml 6.0.5` | 3.14 | `x86_64`, `arm64-v8a` | `pyyaml-6.0.5-cp314-cp314-android_24_<abi>.whl` | 266 KB / 262 KB |
| `lxml 6.2.1` | 3.13 | `x86_64`, `arm64-v8a` | `lxml-6.2.1-cp313-cp313-android_24_<abi>.whl` | 5.9 MB / 5.7 MB |
| `pillow 13.0.0` | 3.13 | `x86_64`, `arm64-v8a` | `pillow-13.0.0-cp313-cp313-android_24_<abi>.whl` | 1.4 MB / 1.5 MB |
| `pyyaml 6.0.5` | 3.13 | `x86_64`, `arm64-v8a` | `pyyaml-6.0.5-cp313-cp313-android_24_<abi>.whl` | 264 KB / 260 KB |
| `regex 2026.12.32` | 3.14 | `x86_64`, `arm64-v8a` | `regex-2026.12.32-cp314-cp314-android_24_<abi>.whl` | 311 KB / 305 KB |

All wheels report 16 KB-aligned `PT_LOAD` segments, an exported `PyInit_*`
symbol, and only allowed `DT_NEEDED` entries (`libpython3.14.so`/`libpython3.13.so`,
`libc.so`, `libm.so`, `libdl.so`, `libz.so`). The CPython 3.13 wheels were
built against the source-built prefixes described above (`x86_64` and
`aarch64`).

### aiohttp and zstandard additions (2026-12-31)

Built with `droidpy wheel build` for CPython 3.14 and accepted by
`droidpy wheel verify`:

| Recipe | CPython | ABI | Wheel | Size |
| --- | --- | --- | --- | --- |
| `aiohttp 3.14.5` | 3.14 | `x86_64`, `arm64-v8a` | `aiohttp-3.14.5-cp314-cp314-android_24_<abi>.whl` | 571 KB / 556 KB |
| `frozenlist 1.8.0` | 3.14 | `x86_64`, `arm64-v8a` | `frozenlist-1.8.0-cp314-cp314-android_24_<abi>.whl` | 169 KB / 164 KB |
| `multidict 7.3.0` | 3.14 | `x86_64`, `arm64-v8a` | `multidict-7.3.0-cp314-cp314-android_24_<abi>.whl` | 146 KB / 143 KB |
| `propcache 0.5.4` | 3.14 | `x86_64`, `arm64-v8a` | `propcache-0.5.4-cp314-cp314-android_24_<abi>.whl` | 56 KB / 53 KB |
| `yarl 1.25.1` | 3.14 | `x86_64`, `arm64-v8a` | `yarl-1.25.1-cp314-cp314-android_24_<abi>.whl` | 105 KB / 103 KB |
| `zstandard 0.26.0` | 3.14 | `x86_64`, `arm64-v8a` | `zstandard-0.26.0-cp314-cp314-android_24_<abi>.whl` | 852 KB / 705 KB |

These recipes use the existing `setuptools` cross-build backend with
`Cython`, `expandvars`/`pkgconfig` (where declared by the upstream build
metadata) and the host Linux `cffi` build requirement for zstandard. All six
native wheels were verified on the arm64 Huawei DIO-AN00 (Android 12) and the
`x86_64` `notes_test` emulator (API 36) through `examples/aiohttp_core` +
`tests/aiohttp-consumer`: the probe exercised an in-process aiohttp
client/server round-trip, yarl URL building, frozenlist, propcache and
zstandard compression, logging `DROIDPY_TEST_RESULT: PASS` on both. The
example resolves them through `[python] bundled_index = true` without a local
wheelhouse.

### cffi addition (2026-12-31)

`libffi 3.8.3` is built as a static library from its release tarball with the
`autotools` backend (the GitHub source tree does not ship `configure`).
`cffi 2.1.1` finds it through `pkg-config` and links `libffi.a` into
`_cffi_backend`; no extra shared library is added to the wheel.

| Recipe | CPython | ABI | Wheel | Size |
| --- | --- | --- | --- | --- |
| `cffi 2.1.1` | 3.14 | `x86_64`, `arm64-v8a` | `cffi-2.1.1-cp314-cp314-android_24_<abi>.whl` | 225,051 B / 219,322 B |

Both wheels were accepted by `droidpy wheel verify`; their `_cffi_backend`
extension only needs `libc.so`, `libm.so`, `libdl.so` and `libpython3.14.so`.
The updated `examples/aiohttp_core` + `tests/aiohttp-consumer` probe imports
`cffi`, calls `abs`/`strlen` from `libc.so` through `ffi.dlopen` and allocates
an `int[]` buffer; it passed on the arm64 Huawei DIO-AN00 (Android 12, AAR
12,754,312 B / APK 14,363,298 B) and the `x86_64` `notes_test` emulator (API
36, AAR 13,371,674 B / APK 15,045,349 B) with `cffi=2.1.1` in
`AIOHTTP_PROBE_RESULT` and `DROIDPY_TEST_RESULT: PASS`.

A local index generated from these wheels resolved `fastapi_v2`'s
`pydantic-core==2.50.5` and `orjson==3.13.0` as `native index <index-url>` in
`droidpy preflight`, with no `wheelhouse` configured.

### cryptography and openssl additions (2026-12-31)

`cryptography 51.0.1` is built with the `maturin` backend against a static
`openssl 3.5.10` library built by the new `openssl` backend (`Configure
android-arm64` / `android-x86_64`, `--libdir=lib`, `no-shared no-tests no-apps
no-docs`). The recipe sets `OPENSSL_DIR`, `OPENSSL_STATIC=1`,
`OPENSSL_LIB_DIR` and `OPENSSL_INCLUDE_DIR`; no third-party shared library is
added to the wheel. Maturin builds now create the host build venv for
`build_requires` (needed for the host `cffi` code generator), pass
`--interpreter` and `PYO3_PYTHON`, and forward dependency `PKG_CONFIG_PATH`.
The recipe patch `patches/fix-cross-include.py` adjusts cryptography's
`cryptography-cffi` build script to resolve target headers from droidpy's
`PYO3_CROSS_LIB_DIR=<prefix>/lib` layout.

| Recipe | CPython | ABI | Wheel | Size |
| --- | --- | --- | --- | --- |
| `cryptography 51.0.1` | 3.14 | `x86_64`, `arm64-v8a` | `cryptography-51.0.1-cp314-abi3-android_24_<abi>.whl` | 4,237,249 B / 4,546,123 B |

Both wheels were accepted by `droidpy wheel verify`. They contain one abi3
extension, `cryptography/hazmat/bindings/_rust.abi3.so`, whose only
`DT_NEEDED` entries are `libpython3.so`, `libdl.so` and `libc.so`; OpenSSL is
linked statically. `wheel verify` now accepts `cp3X-abi3` tags, payload
packaging maps `.abi3.so` extensions into `libdroidpy_ext_<module>.abi3.so`,
and `droidpy_loader.py` resolves them through `DroidpyNativeFinder`.

The updated `examples/aiohttp_core` + `tests/aiohttp-consumer` probe adds
`cryptography==51.0.1` and exercises AESGCM, SHA-256 and Ed25519 signing. It
passed on the arm64 Huawei DIO-AN00 (Android 12; AAR 21,503,793 B / debug APK
23,545,867 B) and the `x86_64` `notes_test` emulator (API 36; AAR 21,537,993 B
/ debug APK 23,747,269 B) with `cryptography=51.0.1` in
`AIOHTTP_PROBE_RESULT` and `DROIDPY_TEST_RESULT: PASS`; see
[examples/aiohttp_core/README.md](../examples/aiohttp_core/README.md).

Limitations found during the first builds:

- `lxml`'s libxml2 has no iconv/ICU/zlib/lzma, so only its built-in encodings
  are available; `lxml` 6.2.1 ships a `libxslt-1.1.43-backport1.patch` that its
  own build applies or ignores depending on the build mode.
- `Pillow` 13.0.0 builds only with JPEG and zlib (`platform-guessing=disable`
  and all other codecs disabled); host pkg-config must be hidden
  (`PKG_CONFIG=/bin/false`) or Linux development headers leak into the build.
- `setuptools` cross-builds need `PKG_CONFIG_PATH` to point only at sysroot
  `.pc` files and a linker line that includes `-lm`, `-ldl` and `-lpython3.x`.
- `pyyaml`'s C extension build requires Cython in `build-requires`.
- `libyaml` 0.2.5 needs `-DCMAKE_POLICY_VERSION_MINIMUM=3.5` with CMake 4.x.
- `regex` 2026.12.32 calls `timespec_get`, which is missing before Android
  API 29; the recipe patches it to `clock_gettime(CLOCK_REALTIME, ...)`.

## Custom wheel index

`droidpy wheel index <wheels-dir> --output <dir>` copies wheels to the index
root and writes:

```
<dir>/index.html                    # list of projects
<dir>/<project>/index.html          # links to ../<wheel>#sha256=...
<dir>/<wheel files>
```

Serve `<dir>` from any static file server (for example GitHub Pages at
`https://<org>.github.io/<repo>/simple`). Projects opt in through
`droidpy.toml`:

```toml
[python]
requirements = ["icrawler==0.6.10"]
index_url = "index/simple"                         # local dir or https URL
extra_index_urls = ["https://example.com/simple/"] # more indexes
bundled_index = true                               # also consult droidpy's shared index
```

- Local paths are resolved relative to the project directory and must exist.
- `bundled_index = true` appends the shared index
  `https://interset-wq.github.io/droidpy/simple/` (override with
  `DROIDPY_BUNDLED_INDEX_URL`).
- Resolution order in preflight: local `.whl` files / wheelhouse, then the
  configured indexes in order (`index_url`, `extra_index_urls`, bundled), then
  PyPI. A wheel resolved from an index is reported as `source = "index"` with
  its `index_url` (shown as `index <url>` in the report).
- `droidpy bind` downloads the selected wheel files directly into the runtime
  payload (verifying available SHA-256 digests); no Gradle pip plugin is
  involved. Native Android wheels must be provided by a configured index,
  wheelhouse or local `.whl` file because PyPI publishes desktop wheels only.
- Index pages do not carry `Requires-Dist` metadata. For wheels selected from
  a configured index (`index_url`/`extra_index_urls`), preflight downloads the
  selected wheel once, reads its `METADATA` and caches only the dependency list
  under `.droidpy/cache/preflight/wheel-meta/`; it falls back to PyPI JSON when
  that is unavailable. This also picks up platform-only shared-library
  dependencies added by indexes such as `pypi.flet.dev`.
- Platform-specific wheels with `abi = none` (for example
  `flet_libjpeg-3.2.1-1-py3-none-android_24_arm64_v8a.whl`) are accepted as
  native Android wheels, and `droidpy wheel verify` accepts shared-library-only
  wheels without requiring a `PyInit_*` symbol. When the same version has
  several build tags, preflight prefers the highest build tag (for example
  `...-11-...` over `...-4-...`).
- Generating the index also writes `licenses.json` and `NOTICE` in the index
  root from each wheel's `METADATA`. GPL/AGPL classifiers or SPDX terms abort
  index generation with an error.
- `.github/workflows/wheel-farm.yml` now discovers all applicable python
  recipes through `scripts/ci-wheel-farm.sh` (empty recipe input), builds one
  ABI at a time per matrix job, uploads wheels, and deploys the generated
  index to GitHub Pages when `DROIDPY_DEPLOY_PAGES=true`.

## Reusing prebuilt wheels from pypi.flet.dev

Flet publishes prebuilt CPython 3.12/3.13/3.14 Android and iOS binary wheels
for 100+ packages (numpy, pillow, pandas, scipy, cryptography, pydantic-core,
aiohttp and others) at `https://pypi.flet.dev`, with a root PEP 503 layout
(`https://pypi.flet.dev/<project>/`, no `/simple/`). droidpy's custom-index
loader appends `/<project>/`, so it can consume the index directly:

```toml
[python]
index_url = "https://pypi.flet.dev"
requirements = ["numpy==2.5.4"]
```

Pure Python dependencies still resolve from PyPI (and the configured indexes)
as usual. Binary wheels from Flet are `cp314-cp314-android_24_arm64_v8a` /
`..._x86_64`, with CPython 3.14 ABI-compatible extension modules linking
`libpython3.14.so`; pinned wheels and metadata digests are verified by
preflight/packaging like any other index wheel.

Native libraries needed by Flet extensions are published as separate
`py3-none-android_24_*` packages and pulled in automatically by their wheel
`Requires-Dist`, for example:

- `numpy` -> `flet-libcpp-shared` (`opt/lib/libc++_shared.so`, needed by the
  C++ parts of numpy);
- `pillow` -> `flet-libjpeg`, `flet-libfreetype`, `flet-libwebp`,
  `flet-libtiff` (each ships `opt/lib/lib*.so`).

droidpy packages those shared libraries into `jniLibs` with the existing
namespaced `libdroidpy_dep_<core>__<library>.so` naming and preloads them with
`RTLD_GLOBAL` before importing extensions, so the Flet support wheels work
without extra configuration. `flet-lib*` wheels carry SPDX
`License-Expression` metadata; `NOTICE`/`licenses.json` include them and
GPL/AGPL terms are still rejected.

Practical notes:

- Pin versions (`numpy==2.5.4`, `pillow==13.0.0`); Flet may publish several
  wheel builds (`-1`, `-4`, `-11`) for one version. droidpy selects the
  highest build tag for the requested version. Some rebuilds fix metadata
  (for example the older `flet-libcpp-shared` build lacked a license field);
  prefer current builds and audit `NOTICE` when mirroring a wheel.
- The Flet index is a third-party prebuilt binary source (`mobile-forge`); for
  reproducibility/trust-sensitive releases, copy the selected audited wheels
  into your own PEP 503 index (`droidpy wheel index`) or local wheelhouse and
  keep the exact hashes. Flet's own docs note that F-Droid does not trust the
  index.
- Only Android API 24+ wheels for `arm64-v8a`/`x86_64` and CPython `cp3XX`
  matching the target are selected; iOS, armeabi-v7a and x86 wheels are
  ignored by preflight.
- Not every PyPI package has a Flet wheel; packages missing from the index
  still need a local recipe or wheelhouse.

Verified 2026-12-31 (arm64 device and x86_64 emulator; see
`tests/test_preflight.py` and `tests/test_wheel.py` for offline coverage):

- `droidpy wheel verify` accepted Flet's `aiohttp 3.14.5`, `cffi 2.1.1`,
  `cryptography 48.0.0`, `numpy 2.5.4`, `pydantic-core 2.50.4` cp314 wheels
  for both ABIs (correct tag, 16 KB pages, allowed dependencies).
- `droidpy preflight` resolved `numpy==2.5.4` plus `flet-libcpp-shared`
  27.3.13750724 from `index_url = "https://pypi.flet.dev"` and resolved
  `pillow==13.0.0` plus `flet-libjpeg/freetype/webp/tiff`.
- The scaffolded Compose probe with `numpy==2.5.4` from Flet built an
  arm64-v8a release AAR (16,859,174 B) / APK (23,260,255 B) and ran on the
  Huawei DIO-AN00 (Android 12): `SCAFFOLD_RESULT: PASS greeting=Hello, droidpy!
  numpy=2.5.4 det=1.000 fft0=10.0`, with `libc++_shared.so` preloaded from
  `libdroidpy_dep_scaffold_demo__libc++_shared.so` and numpy's nested extension
  modules loaded. The payload's `NOTICE` metadata recorded
  `flet-libcpp-shared 27.3.13750724` as `Apache-2.0 WITH LLVM-exception` and
  `numpy 2.5.4` as `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0`.
- The same probe built an x86_64 debug AAR (18,497,110 B) / APK (28,575,016 B)
  and ran on the x86_64 API 36 `notes_test` emulator: `SCAFFOLD_RESULT: PASS
  greeting=Hello, droidpy! numpy=2.5.4 det=1.000 fft0=10.0` with payload
  `cp314-x86_64-e691b63973c6`, wheel `flet_libcpp_shared-27.3.13750724-11-py3-none-android_24_x86_64.whl`
  and `libc++_shared.so` preloaded.
- `numpy 2.5.4`'s only external shared library is `libc++_shared.so` (no
  external BLAS shared library is needed; the wheel includes `lapack_lite`),
  so it is usable without an OpenBLAS recipe. `greenlet 3.5.6` and `pillow
  13.0.0` are also published for `cp314-cp314-android_24_*` on Flet's index;
  only pillow's dependency resolution has been checked so far.

## Verification (2026-12-30)

A local index generated from the initial 16 recipe wheels
(orjson/pydantic-core for CPython 3.14; lxml/Pillow/PyYAML for CPython 3.13
and 3.14; both ABIs) was used by copies of `fastapi_v2` and `icrawler_core`
configured with only `index_url` (no wheelhouse). A `regex` wheel pair for
CPython 3.14 was added later for `trafilatura_core`.

- `fastapi_v2`: preflight reported `pydantic-core` and `orjson` as
  `native index <path>`; the dual-ABI AAR ran on the `arm64-v8a` Huawei
  DIO-AN00 (Android 12) and `x86_64` `notes_test` emulator (Android 16), with
  `/health` returning `python 3.14.8` and `orjson 3.13.0`.
- `icrawler_core`: preflight reported `lxml`, `pillow` and `pyyaml` as
  `native index <path>`; the `arm64-v8a` AAR ran on the Huawei device with
  `/health` (`python 3.13.16`, `icrawler 0.6.10`) and a Bing search finishing
  with a decoded image; the `x86_64` build ran through PicPocket on the
  emulator and served search images.

The `wheel-farm` workflow now publishes the index to GitHub Pages at
`https://interset-wq.github.io/droidpy/simple/` when `DROIDPY_DEPLOY_PAGES=true`
(verified 2026-12-31: 14 projects including `pyyaml`, `cffi`, `aiohttp`,
`zstandard` and `cryptography`, plus `licenses.json` and `NOTICE`). A
clean-cache `droidpy preflight -p examples/aiohttp_core --abis arm64-v8a`
(local preflight cache removed, no `DROIDPY_BUNDLED_INDEX_URL` override, no
wheelhouse) resolved `aiohttp`, `cffi`, `frozenlist`, `multidict`, `propcache`,
`yarl`, `zstandard` and `cryptography` from that public index, and the
following `droidpy bind` built the AAR successfully.
