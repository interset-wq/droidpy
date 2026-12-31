# Releasing droidpy

The Python distribution is `droidpy` (import package and CLI:
`droidpy`). Releases are published to PyPI by
`.github/workflows/publish.yml` through PyPI Trusted Publishing; no API token
is stored in the repository. The PyPI project `droidpy` has its trusted
publisher configured; 1.0.0 was published from `main` on 2026-12-31 through
the GitHub release flow, after 0.2.0 was published via `workflow_dispatch`
(the earlier 0.1.0 release used the legacy distribution name). Re-running a
release for an already-published version will fail on PyPI because release
files are immutable.

## Version sources

The tool version lives in exactly two places:

- `pyproject.toml` (`[project] version`)
- `droidpy/__init__.py` (`__version__`)

`tests/test_release.py` fails if they disagree or if `CHANGELOG.md` has no
section for the current version. Example and app artifact versions (for
example `hello_core` `0.1.0`) are independent and do not follow the tool
version.

## Release checklist

1. Bump the version in `pyproject.toml` and `droidpy/__init__.py`.
2. Move the `CHANGELOG.md` section from `unreleased` to the release date and
   add any missing entries.
3. Run the offline suite (`python3 -m unittest discover -s tests`) and the CJK
   source check (part of CI).
4. Build and smoke-test the distribution locally:

   ```bash
   python3 -m pip install build
   python3 -m build
   python3 -m pip install --force-reinstall dist/*.whl
   droidpy --version
   ```

5. Confirm hosted `tests`, `build-aar` and `app-builds` are green for the
   release commit, then run the arm64 device and x86_64 emulator smoke
   workflows against it (`device-smoke` and `emulator-smoke` via
   `workflow_dispatch`) and confirm both are green; the nightly
   `device-smoke` schedule covers the week before tagging. These workflows run
   the `hello_core` consumer plus the ReadLater/PocketTube/PicPocket app smoke
   sequence. Verify `SHA256SUMS` for the release artifacts
   (`python3 -m droidpy checksums --verify dist/SHA256SUMS`), audit every
   release AAR/APK metadata sidecar with `droidpy audit` against the refreshed
   offline advisory database, review the generated `.cdx.json`/`.NOTICE`
   summaries, and compare two clean AAR builds with
   `scripts/verify-reproducible.sh` where applicable.
6. Commit the release, tag it `v<version>` (for example `v0.2.0`), and push
   the tag.
7. Create a GitHub release from the tag. The `publish` workflow checks that the
   tag matches `pyproject.toml`, builds the sdist and wheel, writes
   `SHA256SUMS`, verifies the checksums, and publishes the packages to PyPI.
8. Verify the release:

   ```bash
   pip download --no-deps droidpy==<version> -d /tmp/opencode/droidpy-dl
   sha256sum /tmp/opencode/droidpy-dl/*.whl
   ```

   Compare the hash with the `SHA256SUMS` artifact attached to the workflow
   run and with the PyPI file page.

## CI runners

- `app-builds` runs on GitHub-hosted runners and compiles one single-ABI
  (`x86_64`) release APK per UI stack: PocketTube (Flutter), PicPocket (Expo)
  and ReadLater (Kotlin Compose), verifying checksums and offline advisories.
- `emulator-smoke`: set `DROIDPY_EMULATOR_RUNNER_JSON` to a self-hosted Linux
  runner with KVM; hosted runners skip the emulator steps with a notice. Each
  API-level job runs the `hello_core` consumer smoke and then
  `scripts/ci-app-smoke.sh` for ReadLater (offline sample), PocketTube and
  PicPocket core startup.
- `device-smoke`: set `DROIDPY_DEVICE_RUNNER_JSON` to a self-hosted Linux
  runner with an authorized `arm64-v8a` device attached; it runs nightly, on
  `workflow_dispatch`, and on release publication, and skips with a notice
  when no arm64 device is present. It runs the same consumer plus ReadLater,
  PocketTube and PicPocket app smoke sequence.

## Supply chain artifacts

Every successful `droidpy bind` or `droidpy runtime build` writes two extra
files next to the metadata sidecar, generated from the selected wheels recorded
in that metadata:

- `<artifact-stem>.cdx.json`: deterministic CycloneDX 1.5 SBOM with the
  artifact component/hash, CPython component, every third-party wheel package
  with license and wheel SHA-256 properties, and a dependency edge from the
  artifact to its components; the serial number is derived from the artifact
  identity and hash so rebuilding identical inputs produces an identical SBOM.
- `<artifact-stem>.NOTICE`: plain-text license summary with artifact/hash,
  payload ids, runtime components (CPython, OpenSSL, SQLite, zlib, expat,
  bzip2, XZ, Zstandard) and each selected wheel's version, license, license
  classifiers and SHA-256.

For existing artifacts, regenerate or inspect them with:

```bash
droidpy sbom dist/core-0.1.0-android.aar
# writes dist/core-0.1.0-android.cdx.json and .NOTICE
droidpy sbom dist/core-0.1.0-android.json -o out/core.cdx.json --notice out/core.NOTICE
```

`droidpy audit <artifact.aar|metadata.json> [--advisory-db FILE] [--json]`
checks the selected wheel versions against an offline advisory list. The
bundled `droidpy/advisories.json` is a small starter list (currently known
historical issues for urllib3, requests, PyYAML and cryptography) and is not a
complete CVE feed: refresh it or point `--advisory-db` at a local export from
your vulnerability scanner/OSV mirror before release. The command exits
non-zero on a match; `build-aar` runs it for both `hello_core` ABIs. The
artifact-specific SBOM/NOTICE files and `SHA256SUMS` are uploaded with the
release artifacts.

## Artifact checksums

Every `droidpy bind` writes a metadata JSON next to the AAR containing the
AAR `sha256`, `size_bytes`, payload ids and per-package license rows. The
release workflow generates `SHA256SUMS` for the sdist and wheel and uploads it
as a separate CI artifact; the publish job verifies it before uploading to
PyPI. Use `droidpy inspect dist/<artifact>.aar` to print the AAR summary and
check its metadata.

For AAR/APK artifacts and local app releases use the `droidpy checksums`
command (standard `sha256sum` format with sorted relative entries):

```bash
droidpy checksums dist/core-0.1.0-android.aar dist/app-release.apk \
  -o dist/SHA256SUMS
droidpy checksums --verify dist/SHA256SUMS
```

`--base DIR` resolves entries relative to another directory. The scaffolded
and ReadLater release scripts copy the release APK into `dist/`, write
`dist/SHA256SUMS` containing the AAR and APK hashes, and print its path; the
`build-aar` CI job writes `SHA256SUMS` for each uploaded `hello_core` AAR.

## Signing hooks

- **PyPI**: Trusted Publishing (OIDC); configure the PyPI project's trusted
  publisher for this repository and the `publish` workflow.
- **Maven artifacts**: `droidpy publish --gpg-key KEY_ID` adds detached
  `.asc` signatures alongside the AAR, POM, module metadata and checksums.
- **Consumer apps**: droidpy AARs are unsigned libraries. Android application
  signing stays in the consuming app's Gradle configuration; no signing
  secrets belong in this repository. The scaffolded Compose template and the
  ReadLater and PocketTube app modules include this hook directly; PicPocket
  gets the same hook from `plugins/withPicPocketAndroid.js` during Expo
  prebuild:

```kotlin
// Release builds use DROIDPY_RELEASE_KEYSTORE and the other DROIDPY_RELEASE_*
// values when provided (environment, -P Gradle property, or root
// keystore.properties); otherwise they fall back to the debug key for demos.
```

  The four values are `DROIDPY_RELEASE_KEYSTORE` (path relative to the root
  project or absolute), `DROIDPY_RELEASE_KEYSTORE_PASSWORD`,
  `DROIDPY_RELEASE_KEY_ALIAS` and `DROIDPY_RELEASE_KEY_PASSWORD`. If only
  some are set, configuration fails with a clear `Incomplete release signing
  configuration` error instead of silently signing with the debug key.
  Example for a local test keystore (never commit the keystore or passwords):

  ```bash
  keytool -genkeypair -keystore /tmp/opencode/release.jks \
    -storepass testpass -keypass testpass -alias release \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Droidpy Test"
  DROIDPY_RELEASE_KEYSTORE=/tmp/opencode/release.jks \
  DROIDPY_RELEASE_KEYSTORE_PASSWORD=testpass \
  DROIDPY_RELEASE_KEY_ALIAS=release \
  DROIDPY_RELEASE_KEY_PASSWORD=testpass \
    apps/readlater/scripts/build-android.sh arm64 release
  ```

  Verify the signing certificate with
  `$ANDROID_HOME/build-tools/36.0.0/apksigner verify --print-certs <apk>`.
  The PocketTube and PicPocket release scripts also copy the release APK to
  `apps/<app>/dist/app-release.apk` and write `dist/SHA256SUMS`.

## Release-build verification

Test release (non-debuggable) APKs as well as debug builds: Android extracts
only `lib*.so` entries for release installs and applies R8/ProGuard consumer
rules, so runtime payload and JNI issues can appear only in release builds.
The example apps `apps/pockettube` and `apps/picpocket` build release APKs
with single-ABI scripts.

## Reproducible build notes

The toolchain versions are pinned in `droidpy/__init__.py` (AGP 9.3.1,
Gradle 9.5.0) and documented per artifact in the metadata JSON. A payload is
identified by Python version, ABI and a content hash; the manifest records
each wheel's filename and SHA-256, and `droidpy wheel verify` checks wheel
tags, ELF ABI, 16 KB page alignment and dynamic dependencies.

Deterministic inputs:

- stdlib, app, feature and wheel ZIPs use fixed 1980-01-01 timestamps, Unix
  file modes, 0644 permissions and sorted entry names (`droidpy/payload.py`);
- after Gradle/AGP produces an AAR, droidpy rewrites the AAR with sorted
  entries, fixed timestamps/permissions and a normalized nested
  `classes.jar` (`rewrite_deterministic_aar`), including when embedding
  `META-INF/droidpy/runtime.json` or `META-INF/droidpy/feature.json`;
- the toolchain, build-machine Python path, wheel digests, payload ids and
  licenses stay in the metadata JSON sidecar, not in the AAR;
- app APKs built from the same inputs with AGP/Android build tools are
  reproducible when signing inputs and build tools are unchanged (verified
  below for the debug-signed consumer APK; release signing keys and any
  timestamping in custom signing tools are outside droidpy's control).

Verification script for a clean AAR comparison:

```bash
./scripts/verify-reproducible.sh arm64-v8a   # builds hello_core twice
./scripts/verify-reproducible.sh x86_64
```

Verified on 2026-12-31 in this checkout with `hello_core` (Python 3.14.8,
AGP 9.3.1, Gradle 9.5.0, NDK 28.2.13676358, CMake 3.22.1) at the `1.0.0`
release commit:

- two clean `arm64-v8a` AAR builds were bit-identical:
  `sha256=af73c8294dceaff157cf1f8685d30b36e314fcb29110e2851c9be29329aa5efc`;
- two clean `x86_64` AAR builds were bit-identical:
  `sha256=0e60ce9976bfceca7ec165cf172d0523ada6a36b6a5e5d7edab8f3dc4f81339a`;
- earlier 0.2.0-era verification: two clean `tests/android-consumer` debug
  APK builds (same `arm64-v8a` AAR input, `./gradlew :app:assembleDebug` after
  deleting `app/build`) were bit-identical: size `10,974,262 B`,
  `sha256=464ed3c0dc9eb9d697fca0d1a9af0f3963b1a374673c6e06f3d03f5ce7adbfc2`;
- the signing hook was verified on a ReadLater `arm64-v8a` release APK with a
  temporary keystore and `apksigner verify --print-certs` (certificate
  CN=Droidpy Test, not the Android debug certificate, size `20,836,921 B`);
  the script wrote `dist/SHA256SUMS` and
  `droidpy checksums --verify apps/readlater/dist/SHA256SUMS` returned OK;
  an incomplete signing configuration failed with
  `Incomplete release signing configuration; missing:
  DROIDPY_RELEASE_KEYSTORE_PASSWORD, DROIDPY_RELEASE_KEY_ALIAS,
  DROIDPY_RELEASE_KEY_PASSWORD`.

Reproduce on a fresh cache with the same AGP, Gradle, NDK and CMake versions,
the same CPython prefix and the same wheel inputs. App signing keys, the
build-machine Python path in the metadata JSON, and host toolchain differences
outside the pinned versions can still change those sidecars or APK signatures.

## Hotfix releases

Fix on `main`, add a patch entry to `CHANGELOG.md`, bump the patch version,
and follow the same checklist with a new tag. PyPI versions are immutable, so
never reuse a published version.
