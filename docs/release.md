# Releasing droidpy

The Python distribution is `droidpy` (import package and CLI:
`droidpy`). Releases are published to PyPI by
`.github/workflows/publish.yml` through PyPI Trusted Publishing; no API token
is stored in the repository. The PyPI project `droidpy` has its trusted
publisher configured; 0.2.0 was published via `workflow_dispatch` from
`main` on 2026-12-31 (the earlier 0.1.0 release used the legacy distribution
name). Re-running a release for an already-published version will fail on
PyPI because release files are immutable.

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

5. Run the arm64 device and x86_64 emulator smoke workflows against the release
   commit (`device-smoke` and `emulator-smoke` via `workflow_dispatch`) and
   confirm both are green; the nightly `device-smoke` schedule covers the
   week before tagging.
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

- `emulator-smoke`: set `DROIDPY_EMULATOR_RUNNER_JSON` to a self-hosted Linux
  runner with KVM; hosted runners skip the emulator steps with a notice.
- `device-smoke`: set `DROIDPY_DEVICE_RUNNER_JSON` to a self-hosted Linux
  runner with an authorized `arm64-v8a` device attached; it runs nightly, on
  `workflow_dispatch`, and on release publication, and skips with a notice
  when no arm64 device is present.

## Artifact checksums

Every `droidpy bind` writes a metadata JSON next to the AAR containing the
AAR `sha256`, `size_bytes`, payload ids and per-package license rows. The
release workflow generates `SHA256SUMS` for the sdist and wheel and uploads it
as a separate CI artifact; the publish job verifies it before uploading to
PyPI. Use `droidpy inspect dist/<artifact>.aar` to print the AAR summary and
check its metadata.

## Signing hooks

- **PyPI**: Trusted Publishing (OIDC); configure the PyPI project's trusted
  publisher for this repository and the `publish` workflow.
- **Maven artifacts**: `droidpy publish --gpg-key KEY_ID` adds detached
  `.asc` signatures alongside the AAR, POM, module metadata and checksums.
- **Consumer apps**: droidpy AARs are unsigned libraries. Android application
  signing stays in the consuming app's Gradle configuration (for example a
  release keystore loaded from environment variables or a local properties
  file); no signing secrets belong in this repository.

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

The AAR itself is produced by Gradle/AGP and is not yet guaranteed to be
bit-for-bit reproducible: archive ordering and timestamps from Gradle, AAPT
and ZIP packaging can change the final `.aar` hash. Treat the metadata JSON
(payload id, wheel digests, package licenses) as the reproducibility record
for the Python payload and compare AAR contents with `droidpy inspect` when
investigating differences. Building on a fresh cache with the same AGP,
Gradle, NDK and CMake versions and the same wheel inputs is the supported
reproduction procedure.

## Hotfix releases

Fix on `main`, add a patch entry to `CHANGELOG.md`, bump the patch version,
and follow the same checklist with a new tag. PyPI versions are immutable, so
never reuse a published version.
