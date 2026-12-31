# aiohttp wheel consumer smoke test

Minimal Java-only Android app that consumes
`examples/aiohttp_core` as a plain AAR file and exercises the bundled Android
wheel index stack: `aiohttp`, `multidict`, `yarl`, `frozenlist`, `propcache`,
`zstandard`, `cffi` and `cryptography`. It logs `AIOHTTP_PROBE_RESULT` and
`DROIDPY_TEST_RESULT: PASS` or `FAIL` under the `DroidpyDemo` tag.

Build the core AAR for one ABI, copy it into `app/libs/`, then build and run
the app with `-Pabi=arm64-v8a` or `-Pabi=x86_64`:

```bash
PYTHONPATH=. python3 -m droidpy bind -p examples/aiohttp_core --abis arm64-v8a
cp examples/aiohttp_core/dist/aiohttp_core-0.1.0-android.aar app/libs/
./gradlew :app:assembleDebug -Pabi=arm64-v8a --no-daemon --console=plain
```
