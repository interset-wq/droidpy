# AGENTS.md

`droidpy` turns a Python service core into an Android AAR with a self-hosted
CPython runtime (JNI bridge, generated Java bindings, wheel/native payload).
Scope is Android only; iOS and desktop are out of scope.

## Layout and entrypoints

- `droidpy/cli.py`: CLI entrypoint (`python3 -m droidpy`; installed as
  `droidpy`). `config.py` loads `droidpy.toml`; `payload.py` assembles the
  runtime payload and manifest; `wheel.py` builds/verifies wheels and PEP 503
  indexes; `preflight.py` + `_preflight_worker.py` resolve dependencies.
- `droidpy/templates.py` and `droidpy/bindings.py` generate the Gradle project,
  Java bridge and typed bindings. Update templates/tests, not generated copies
  under examples' `.droidpy/` or `dist/`.
- `droidpy/runtime/droidpy_loader.py` and `droidpy/runtime/android/{c,java}/`
  are copied into every generated AAR. `stdlib.zip` bundles the loader and
  runtime helper; native extensions are packaged as
  `libdroidpy_ext_<module><EXT_SUFFIX>.so` and loaded from `nativeLibraryDir`.
- `examples/` are reference cores, `apps/` are consumer apps, `tests/` holds
  the stdlib `unittest` suite and consumer apps, `recipes/` holds native
  wheel/library recipes, `scripts/` holds smoke/farm scripts, `.github/workflows/`
  holds CI. Historical experiments stay under `experiments/`.
- `docs/development-plan.md` is the post-0.2.0 roadmap; `docs/benchmarks.md`
  records measured sizes/timings. Keep all naming `droidpy` (never reintroduce
  `pymobile`).

## Commands

Run commands from the repository root unless noted. For a checkout without an
editable install, prefix Python CLI calls with `PYTHONPATH=.`.

```bash
# Offline suite (currently 193 passed, 5 skipped; ~30 s)
python3 -m unittest discover -s tests
python3 -m unittest tests.test_runtime_loader        # focused test

# Tool checks / one-ABI AAR build
PYTHONPATH=. python3 -m droidpy doctor
PYTHONPATH=. python3 -m droidpy preflight -p examples/hello_core --abis arm64-v8a
PYTHONPATH=. python3 -m droidpy bind -p examples/hello_core --abis arm64-v8a

# Consumer smoke on an attached device or AVD
CI_SMOKE_LOG_DIR=/tmp/opencode/smoke ./scripts/ci-emulator-smoke.sh \
  --serial ADAD6R2805004487 --abi arm64-v8a
./scripts/ci-emulator-smoke.sh --avd notes_test --abi x86_64

# Trafilatura core + Kotlin ReadLater app (one ABI, release; script prints APK path)
apps/readlater/scripts/build-android.sh arm64 release
apps/readlater/scripts/build-android.sh x86_64 debug

# Wheel recipes / local PEP 503 index
PYTHONPATH=. python3 -m droidpy wheel build zstandard --python 3.14 --abis x86_64 -o dist/wheels
PYTHONPATH=. python3 -m droidpy wheel verify dist/wheels/<wheel>.whl --python 3.14 --abis x86_64
PYTHONPATH=. python3 -m droidpy wheel index dist/wheels --output dist/simple
DROIDPY_BUNDLED_INDEX_URL="$PWD/dist/simple" PYTHONPATH=. python3 -m droidpy preflight -p examples/aiohttp_core --abis arm64-v8a
./scripts/ci-wheel-farm.sh --python 3.14 --abi x86_64 --out dist/wheels
```

- Use `yarn` (not npm) for `apps/picpocket`; `flutter analyze`/`flutter test`
  for `apps/pockettube`.
- CI `tests` runs CJK check, offline tests, Flutter, and Expo typecheck;
  `build-aar` builds hello_core on hosted Linux. Self-hosted emulator/device
  jobs skip unless `DROIDPY_EMULATOR_RUNNER_JSON` / `DROIDPY_DEVICE_RUNNER_JSON`
  are configured.

## Hard constraints

- **ASCII/English only** in tracked repository sources and docs (including
  comments): CI rejects CJK text. Communicate with the user in Chinese if
  needed, but never put Chinese in repo files.
- **Low-frequency `gh` CLI**: use `gh` sparingly, at most 5 `gh` command
  invocations per minute; batch queries and never poll in tight loops.
- **One ABI per Android build** (`arm64-v8a` or `x86_64`); never run Gradle or
  Flutter builds in parallel or build multiple architectures at once (~7 GB
  RAM host, OOM risk). Keep low-memory Gradle/Kotlin settings; no fat APKs.
- Generated Gradle uses only `com.android.library`/`com.android.application`
  with the self-hosted runtime; do not add third-party runtime/build refs
  (e.g. `com.chaquo`) outside historical docs/experiments. Keep consumer
  `packaging.jniLibs.useLegacyPackaging = true`.
- Host tooling and tests stay Python stdlib + `unittest` (only `setuptools`
  builds the package). Do not add host runtime dependencies casually.
- Release safety: `droidpy` 0.2.0 is already on PyPI and files are immutable.
  Do not create a GitHub release/tag unless asked: `publish.yml` triggers on
  `release` and a duplicate version fails. A new release needs a version bump
  and changelog update first; `workflow_dispatch` is the publication path.
- Keep docs factual: distinguish verified vs unverified results, update
  README/ROADMAP/docs/benchmarks/CHANGELOG/NOTICE when measurements change,
  and keep the worktree clean with commits pushed to `main` and CI green.
- Remote is SSH `git@github.com:interset-wq/droidpy.git` (HTTPS push has
  stalled on this machine).

## Runtime and wheel gotchas

- `droidpy_loader.py` is imported from `stdlib.zip` before the custom native
  finder is registered. Its top-level imports must stay pure stdlib
  (`importlib`, `os`, `sys`); import `zipfile`/`shutil` inside functions after
  the finder exists, otherwise Android fails on native modules such as
  `binascii`. `tests/test_runtime_loader.py` guards this.
- `[python] wheel_files` defaults to `"zip"` (pure wheels on `sys.path` as
  `.whl`); `"extract"` atomically unpacks wheels on first start into
  `filesDir/droidpy/payloads/<payload_id>/site-packages` (marker `.wheel_files`
  and `.droidpy-extracted`), skips `.so`, and reuses a complete tree. Shared
  runtime feature cores (`.imy`) are extracted by `DroidpyRuntimeHost` already.
- `examples/trafilatura_core` opts into extracted wheels and calls trafilatura
  unmodified; its ReadLater timeout is 300 s for slow software emulation.
- New wheel recipes go in `recipes/<name>/recipe.toml`; update
  `docs/wheel-recipes.md` and `NOTICE`. `wheel index` generates
  `licenses.json`/`NOTICE` and rejects GPL/AGPL. `wheel-farm` auto-discovers
  python recipes and deploys the index to GitHub Pages when
  `DROIDPY_DEPLOY_PAGES=true`; the expected URL is
  `https://interset-wq.github.io/droidpy/simple/`.
- Native wheel extension modules are packaged as
  `libdroidpy_ext_<module><EXT_SUFFIX>.so`; extra shared libraries bundled in
  wheels are namespaced as `libdroidpy_dep_<core-or-payload>__<basename>` in
  `jniLibs` and preloaded with `RTLD_GLOBAL` by `droidpy_loader.py` (deps must
  carry a matching DT_SONAME; two features bundling the same original library
  name raise a collision error at Python init). `droidpy.toml` `[python]` also
  supports `bundled_index = true`; local index override is
  `DROIDPY_BUNDLED_INDEX_URL`.

## Local verification environment (this workstation, if present)

- Host: Linux, `python3` 3.14.4, JDK 17, Android SDK
  `/mnt/data/apps/Android/Sdk`, NDK 28.2.13676358, CMake 3.22.1, Rust targets
  `x86_64-linux-android`/`aarch64-linux-android`, `uv`/`uvx`, `yarn`.
- Physical device serial `ADAD6R2805004487` (Huawei DIO-AN00, Android 12/API
  31, arm64-v8a). AVD `notes_test` (API 36, x86_64, software emulation; boot
  takes ~80-90 s) and an `api29` AVD under `/mnt/data/avd`.
- Wheel/source cache: `~/.cache/droidpy/wheel-build`; offline tests write
  ignored build output. Verify UI flows via logcat/`uiautomator dump` (screens
  may be black with swiftshader, inspect logcat first).
