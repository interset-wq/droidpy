"""Project scaffolding for a droidpy core plus Jetpack Compose app."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import ANDROID_GRADLE_PLUGIN_VERSION, GRADLE_VERSION
from .config import ConfigError, pascal_case

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates" / "gradle-wrapper"
SUPPORTED_TEMPLATES = ("compose",)
_NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_PROJECT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
KOTLIN_VERSION = "2.3.20"
COMPOSE_BOM_VERSION = "2025.01.01"


def _module_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name).lower()
    if not cleaned or not cleaned[0].isalpha():
        cleaned = "app_" + cleaned
    return cleaned


def _default_namespace(module: str) -> str:
    segment = re.sub(r"[^a-z0-9_]", "", module) or "app"
    if not segment[0].isalpha():
        segment = "app_" + segment
    return "com.example." + segment


def _title(name: str) -> str:
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", name) if part]
    return " ".join(part[:1].upper() + part[1:] for part in parts) or "Droidpy App"


def _settings_gradle(root_name: str) -> str:
    return f"""\
pluginManagement {{
    repositories {{
        google()
        mavenCentral()
        gradlePluginPortal()
    }}
}}

dependencyResolutionManagement {{
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {{
        google()
        mavenCentral()
    }}
}}

rootProject.name = "{root_name}"
include(":app")
"""


def _root_build_gradle() -> str:
    return f"""\
plugins {{
    id("com.android.application") version "{ANDROID_GRADLE_PLUGIN_VERSION}" apply false
    id("org.jetbrains.kotlin.android") version "{KOTLIN_VERSION}" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "{KOTLIN_VERSION}" apply false
}}
"""


def _gradle_properties() -> str:
    return f"""\
org.gradle.jvmargs=-Xmx1536m -XX:MaxMetaspaceSize=512m -Dfile.encoding=UTF-8
kotlin.daemon.jvmargs=-Xmx768m -XX:MaxMetaspaceSize=384m
org.gradle.parallel=false
org.gradle.workers.max=2
android.useAndroidX=true
android.builtInKotlin=false
android.newDsl=false
# Gradle {GRADLE_VERSION} wrapper; kept in sync by droidpy new.
"""


_SIGNING_KOTLIN = """\
// Release signing: set DROIDPY_RELEASE_KEYSTORE, DROIDPY_RELEASE_KEYSTORE_PASSWORD,
// DROIDPY_RELEASE_KEY_ALIAS and DROIDPY_RELEASE_KEY_PASSWORD (environment variables,
// -P Gradle properties or root keystore.properties) to sign release builds with
// a real key. Otherwise release builds use the debug key for demo builds.
val signingProperties = Properties().apply {
    val propertiesFile = rootProject.file("keystore.properties")
    if (propertiesFile.isFile) {
        propertiesFile.inputStream().use { load(it) }
    }
}
fun signingValue(name: String): String? =
    providers.gradleProperty(name).orNull
        ?: signingProperties.getProperty(name)
        ?: System.getenv(name)
val releaseKeyStore = signingValue("DROIDPY_RELEASE_KEYSTORE")
val releaseKeyStorePassword = signingValue("DROIDPY_RELEASE_KEYSTORE_PASSWORD")
val releaseKeyAlias = signingValue("DROIDPY_RELEASE_KEY_ALIAS")
val releaseKeyPassword = signingValue("DROIDPY_RELEASE_KEY_PASSWORD")
val releaseSigningRequested = listOf(
    releaseKeyStore,
    releaseKeyStorePassword,
    releaseKeyAlias,
    releaseKeyPassword,
).any { !it.isNullOrBlank() }
if (releaseSigningRequested) {
    val missing = listOf(
        "DROIDPY_RELEASE_KEYSTORE" to releaseKeyStore,
        "DROIDPY_RELEASE_KEYSTORE_PASSWORD" to releaseKeyStorePassword,
        "DROIDPY_RELEASE_KEY_ALIAS" to releaseKeyAlias,
        "DROIDPY_RELEASE_KEY_PASSWORD" to releaseKeyPassword,
    ).filter { it.second.isNullOrBlank() }.map { it.first }
    if (missing.isNotEmpty()) {
        throw GradleException(
            "Incomplete release signing configuration; missing: " + missing.joinToString(", "),
        )
    }
    val keystoreFile = rootProject.file(releaseKeyStore!!)
    if (!keystoreFile.isFile) {
        throw GradleException("Release keystore not found: $keystoreFile")
    }
}
"""


def _app_build_gradle(
    *,
    namespace: str,
    version: str,
    aar_name: str,
) -> str:
    return f"""\
import java.util.Properties

plugins {{
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}}

// Single-ABI builds: pass -Pabi=x86_64 or -Pabi=arm64-v8a (default).
val appAbi = (providers.gradleProperty("abi").orNull ?: "arm64-v8a")

{_SIGNING_KOTLIN}
android {{
    namespace = "{namespace}"
    compileSdk = 36

    defaultConfig {{
        applicationId = "{namespace}"
        minSdk = 24
        targetSdk = 36
        versionCode = 1
        versionName = "{version}"
        ndk {{
            abiFilters += appAbi
        }}
    }}

    signingConfigs {{
        if (releaseSigningRequested) {{
            create("release") {{
                storeFile = rootProject.file(releaseKeyStore!!)
                storePassword = releaseKeyStorePassword!!
                keyAlias = releaseKeyAlias!!
                keyPassword = releaseKeyPassword!!
            }}
        }}
    }}

    packaging {{
        jniLibs {{
            // droidpy loads Python extension modules from nativeLibraryDir.
            useLegacyPackaging = true
        }}
    }}

    buildTypes {{
        release {{
            isMinifyEnabled = false
            signingConfig = if (releaseSigningRequested) {{
                signingConfigs.getByName("release")
            }} else {{
                signingConfigs.getByName("debug")
            }}
        }}
    }}

    compileOptions {{
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }}

    buildFeatures {{
        compose = true
    }}
}}

kotlin {{
    compilerOptions {{
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }}
}}

dependencies {{
    implementation(files("libs/{aar_name}"))
    implementation(platform("androidx.compose:compose-bom:{COMPOSE_BOM_VERSION}"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.7")
}}
"""


def _android_manifest(label: str, style_name: str) -> str:
    return f"""\
<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <uses-permission android:name="android.permission.INTERNET" />

    <application
        android:allowBackup="false"
        android:label="{label}"
        android:supportsRtl="true"
        android:theme="@style/{style_name}">
        <activity
            android:name=".MainActivity"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""


def _themes(style_name: str) -> str:
    return f"""\
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <style name="{style_name}" parent="@android:style/Theme.Material.NoActionBar">
        <item name="android:windowBackground">#101418</item>
        <item name="android:colorAccent">#8FD3FE</item>
        <item name="android:navigationBarColor">#101418</item>
        <item name="android:statusBarColor">@android:color/transparent</item>
        <item name="android:windowLightStatusBar">false</item>
    </style>
</resources>
"""


def _main_activity(
    app_namespace: str, core_namespace: str, client: str, core: str, title: str
) -> str:
    return f"""\
package {app_namespace}

import android.app.Application
import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import {core_namespace}.{client}
import {core_namespace}.{core}
import io.github.intersetwq.droidpy.runtime.DroidpyDebug
import io.github.intersetwq.droidpy.runtime.DroidpyDiagnostics
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val TAG = "DroidpyScaffold"

data class ScaffoldUiState(
    val initializing: Boolean = true,
    val ready: Boolean = false,
    val name: String = "droidpy",
    val greeting: String? = null,
    val error: String? = null,
    val diagnostics: String = "",
)

class MainViewModel(application: Application) : AndroidViewModel(application) {{
    var state by mutableStateOf(ScaffoldUiState())
        private set
    private var started = false

    init {{
        initialize()
    }}

    fun initialize() {{
        if (started || !state.initializing) {{
            return
        }}
        viewModelScope.launch {{
            val result = runCatching {{
                withContext(Dispatchers.IO) {{
                    {client}.initialize(getApplication())
                }}
            }}
            result.onSuccess {{
                started = true
                Log.i(TAG, "Python runtime started, core=${{{client}.isInitialized()}}")
                state = state.copy(initializing = false, ready = true, error = null)
                greet()
            }}.onFailure {{ error ->
                val message = DroidpyDebug.format(getApplication(), error)
                Log.e(TAG, "Python runtime failed to start: $message", error)
                state = state.copy(
                    initializing = false,
                    ready = false,
                    error = message,
                )
            }}
        }}
    }}

    fun onNameChange(value: String) {{
        state = state.copy(name = value, error = null)
    }}

    fun greet() {{
        if (!state.ready) {{
            return
        }}
        val name = state.name
        viewModelScope.launch {{
            val result = runCatching {{
                withContext(Dispatchers.IO) {{
                    val greeting = {client}.greetAwait(name)
                    val diagnostics = {core}.diagnostics()
                    greeting to diagnostics
                }}
            }}
            result.onSuccess {{ (greeting, diagnostics) ->
                Log.i(TAG, "SCAFFOLD_RESULT: PASS greeting=$greeting")
                Log.i(TAG, "SCAFFOLD_DIAGNOSTICS: " + diagnostics.replace("\\n", " | "))
                state = state.copy(
                    greeting = greeting,
                    diagnostics = diagnostics,
                    error = null,
                )
            }}.onFailure {{ error ->
                val message = DroidpyDebug.format(getApplication(), error)
                Log.e(TAG, "SCAFFOLD_RESULT: FAIL $message", error)
                state = state.copy(error = message)
            }}
        }}
    }}

    fun refreshDiagnostics() {{
        if (!state.ready) {{
            return
        }}
        viewModelScope.launch {{
            val result = runCatching {{
                withContext(Dispatchers.IO) {{
                    {core}.diagnostics()
                }}
            }}
            result.onSuccess {{
                state = state.copy(diagnostics = it, error = null)
            }}.onFailure {{ error ->
                state = state.copy(
                    error = DroidpyDebug.format(getApplication(), error),
                )
            }}
        }}
    }}
}}

class MainActivity : ComponentActivity() {{
    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {{
            val colors = darkColorScheme(
                primary = androidx.compose.ui.graphics.Color(0xFF8FD3FE),
                onPrimary = androidx.compose.ui.graphics.Color(0xFF00344C),
                primaryContainer = androidx.compose.ui.graphics.Color(0xFF004C6B),
                onPrimaryContainer = androidx.compose.ui.graphics.Color(0xFFC7E7FF),
                background = androidx.compose.ui.graphics.Color(0xFF101418),
                onBackground = androidx.compose.ui.graphics.Color(0xFFE0E3E7),
                surface = androidx.compose.ui.graphics.Color(0xFF181C20),
                onSurface = androidx.compose.ui.graphics.Color(0xFFE0E3E7),
                surfaceVariant = androidx.compose.ui.graphics.Color(0xFF40484C),
                onSurfaceVariant = androidx.compose.ui.graphics.Color(0xFFC0C8CC),
                errorContainer = androidx.compose.ui.graphics.Color(0xFF93000A),
                onErrorContainer = androidx.compose.ui.graphics.Color(0xFFFFDAD6),
            )
            MaterialTheme(colorScheme = colors) {{
                val viewModel: MainViewModel = viewModel()
                ScaffoldScreen(viewModel)
            }}
        }}
    }}
}}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ScaffoldScreen(viewModel: MainViewModel) {{
    val state = viewModel.state
    val scrollState = rememberScrollState()
    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {{
            CenterAlignedTopAppBar(
                title = {{
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {{
                        Text(
                            "{title}",
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            "droidpy + Jetpack Compose",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }}
                }},
                colors = TopAppBarDefaults.centerAlignedTopAppBarColors(
                    containerColor = MaterialTheme.colorScheme.background,
                ),
            )
        }},
    ) {{ padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(scrollState)
                .padding(horizontal = 20.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {{
            Text(
                if (state.initializing) {{
                    "Starting the embedded Python runtime..."
                }} else if (state.ready) {{
                    "Python is ready. Call the generated Kotlin API with suspend functions."
                }} else {{
                    "Python failed to start."
                }},
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            OutlinedTextField(
                value = state.name,
                onValueChange = viewModel::onNameChange,
                label = {{ Text("Name") }},
                singleLine = true,
                enabled = state.ready,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Go),
                keyboardActions = KeyboardActions(onGo = {{ viewModel.greet() }}),
                modifier = Modifier.fillMaxWidth(),
            )

            Button(
                onClick = viewModel::greet,
                enabled = state.ready,
                modifier = Modifier.fillMaxWidth(),
            ) {{
                Text("Call greetAwait()")
            }}

            state.error?.let {{ message ->
                Surface(
                    color = MaterialTheme.colorScheme.errorContainer,
                    contentColor = MaterialTheme.colorScheme.onErrorContainer,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {{
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {{
                        Text(
                            "Python error",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.SemiBold,
                        )
                        SelectionContainer {{
                            Text(message, style = MaterialTheme.typography.bodySmall)
                        }}
                    }}
                }}
            }}

            state.greeting?.let {{ greeting ->
                ElevatedCard(modifier = Modifier.fillMaxWidth()) {{
                    Column(
                        modifier = Modifier.padding(18.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {{
                        Text(
                            "Generated Kotlin binding",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.primary,
                        )
                        Text(
                            greeting,
                            style = MaterialTheme.typography.headlineSmall,
                            fontWeight = FontWeight.SemiBold,
                        )
                    }}
                }}
            }}

            ElevatedCard(modifier = Modifier.fillMaxWidth()) {{
                Column(
                    modifier = Modifier.padding(18.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {{
                    Text(
                        "Runtime diagnostics",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold,
                    )
                    SelectionContainer {{
                        Text(
                            state.diagnostics.ifBlank {{ "Not started yet." }},
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }}
                    OutlinedButton(
                        onClick = viewModel::refreshDiagnostics,
                        enabled = state.ready,
                        modifier = Modifier.fillMaxWidth(),
                    ) {{
                        Text("Refresh diagnostics")
                    }}
                }}
            }}
            Spacer(Modifier.height(4.dp))
        }}
    }}
}}

"""


def _core_api() -> str:
    return '''\
"""Exported typed API for the scaffolded core."""

from __future__ import annotations

CORE_VERSION = "0.1.0"


def version() -> str:
    """Return the core version."""
    return CORE_VERSION


def greet(name: str) -> str:
    """Return a greeting for a non-empty name."""
    value = name.strip()
    if not value:
        raise ValueError("name is required")
    return f"Hello, {value}!"
'''


def _core_service(name: str, version: str) -> str:
    return f'''\
"""Minimal loopback HTTP service for the scaffolded core."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .api import greet

VERSION = "{version}"

_lock = threading.Lock()
_server = None
_thread = None
_token = ""


class _Handler(BaseHTTPRequestHandler):
    server_version = "{name}/" + VERSION

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        sys.stdout.write("%s - %s\\n" % (self.address_string(), format % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization", "") == f"Bearer {{_token}}"

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            self._send_json(
                200,
                {{"status": "ok", "version": VERSION, "python": sys.version.split()[0]}},
            )
            return
        if path == "/api/v1/greeting":
            if not self._authorized():
                self._send_json(401, {{"error": "unauthorized"}})
                return
            self._send_json(200, {{"message": greet("Android")}})
            return
        self._send_json(404, {{"error": "not found"}})


def start(data_dir: str, token: str) -> int:
    """Start the loopback service and return its port."""
    global _server, _thread, _token
    with _lock:
        if _server is not None:
            return int(_server.server_address[1])
        if not data_dir:
            raise ValueError("data_dir is required")
        if not token:
            raise ValueError("token is required")
        _token = token
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        thread = threading.Thread(
            target=server.serve_forever, name="{name}-service", daemon=True
        )
        thread.start()
        _server = server
        _thread = thread
        return int(server.server_address[1])


def stop() -> None:
    """Stop the loopback service. Safe to call when already stopped."""
    global _server, _thread, _token
    with _lock:
        server, thread = _server, _thread
        _server = None
        _thread = None
        _token = ""
    if server is None:
        return
    server.shutdown()
    server.server_close()
    if thread is not None:
        thread.join(timeout=5)


def version() -> str:
    """Return the core version."""
    return VERSION
'''


def _build_script(
    name: str, module: str, version: str, core: str, client: str
) -> str:
    return f'''\
#!/usr/bin/env bash
# Build the {module} AAR with droidpy and then the Compose app for one ABI.
# Usage: scripts/build-android.sh [arm64|x86_64] [debug|release]
set -euo pipefail

TARGET="${{1:-arm64}}"
VARIANT="${{2:-release}}"
case "$TARGET" in
  arm64|arm64-v8a)
    ABI="arm64-v8a"
    ;;
  x86_64|x64)
    ABI="x86_64"
    ;;
  *)
    echo "Unsupported target '$TARGET'. Use arm64 or x86_64." >&2
    exit 2
    ;;
esac
case "$VARIANT" in
  debug)
    TASK="assembleDebug"
    APK_NAME="app-debug.apk"
    ;;
  release)
    TASK="assembleRelease"
    APK_NAME="app-release.apk"
    ;;
  *)
    echo "Unsupported variant '$VARIANT'. Use debug or release." >&2
    exit 2
    ;;
esac

APP_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")/.." && pwd)"
PYTHON_BIN="${{PYTHON_BIN:-python3}}"

echo "==> Building {name} AAR for $ABI"
cd "$APP_DIR"
"$PYTHON_BIN" -m droidpy bind -p "$APP_DIR" --abis "$ABI"

echo "==> Copying AAR into the app"
mkdir -p "$APP_DIR/app/libs"
cp "$APP_DIR/dist/{name}-{version}-android.aar" "$APP_DIR/app/libs/"

if ! grep -q '^sdk.dir=' "$APP_DIR/local.properties" 2>/dev/null; then
  SDK_DIR="${{ANDROID_HOME:-${{ANDROID_SDK_ROOT:-}}}}"
  if [ -n "$SDK_DIR" ]; then
    echo "sdk.dir=$SDK_DIR" > "$APP_DIR/local.properties"
  fi
fi

echo "==> Checking app integration"
"$PYTHON_BIN" -m droidpy inspect --app "$APP_DIR" --abi "$ABI"

echo "==> Building {name} APK ($VARIANT, $ABI)"
./gradlew ":app:$TASK" -Pabi="$ABI" --no-daemon --console=plain

APK="$APP_DIR/app/build/outputs/apk/$VARIANT/$APK_NAME"
echo "APK: $APK"

if [ "$VARIANT" = "release" ]; then
  mkdir -p "$APP_DIR/dist"
  cp "$APK" "$APP_DIR/dist/$APK_NAME"
  "$PYTHON_BIN" -m droidpy checksums \
    "$APP_DIR/dist/{name}-{version}-android.aar" \
    "$APP_DIR/dist/$APK_NAME" \
    -o "$APP_DIR/dist/SHA256SUMS"
  echo "Checksums: $APP_DIR/dist/SHA256SUMS"
fi
# Core bridge: {core}; generated Kotlin client: {client}
'''


def _readme(
    name: str,
    module: str,
    namespace: str,
    app_package: str,
    core: str,
    client: str,
    aar: str,
) -> str:
    return f'''\
# {_title(name)}

A droidpy project generated with `droidpy new {name} --template compose`: a
pure-Python core packaged into an Android AAR plus a Kotlin Jetpack Compose
app that calls the generated typed bindings directly.

## Layout

```
droidpy.toml                 core metadata, service and typed exports
src/{module}/                Python core package (start/stop/version + api)
app/                         Jetpack Compose application module
app/libs/{aar}               AAR copied by the build script (gitignored)
scripts/build-android.sh     build core AAR + APK for one ABI
```

The Android app package is `{app_package}`; generated Kotlin bindings live in
`{namespace}`:

- `{client}` - typed client (`initialize(context)`, `greet`, `greetAsync`,
  `greetAwait`, `version`, ...);
- `{core}` - service bridge (`start`, `stop`, `version`, `diagnostics`).

## Build and run

Install droidpy (`pip install -e /path/to/droidpy` for a checkout), then from
the project root:

```bash
./scripts/build-android.sh arm64 release
./scripts/build-android.sh x86_64 debug
./scripts/build-android.sh arm64 debug
```

One ABI is built per invocation. The script builds the AAR, copies it to
`app/libs/`, runs `droidpy inspect --app . --abi <abi>`, and builds the APK
with Gradle. The app calls `{client}.greetAwait(...)` on a background
dispatcher and renders `{core}.diagnostics()` (runtime version, Python
version, payload id, wheels, native modules).

## Debugging

- `{core}.diagnostics()` returns the JSON runtime health/version report.
- `DroidpyDiagnostics.formatReport()` returns a readable summary.
- `DroidpyDebug.format(context, error)` includes the Python traceback for
  debuggable builds and only the concise type/message for release builds.
- `droidpy inspect --app . --abi arm64-v8a` checks the app wiring.

See `docs/bindings.md` and `docs/troubleshooting.md` in the droidpy
repository for threading rules and debugging workflow.
'''


def scaffold_project(
    name: str,
    destination: str | Path | None = None,
    *,
    template: str = "compose",
    namespace: str | None = None,
) -> Path:
    """Create a new droidpy project directory and return its path."""
    if template not in SUPPORTED_TEMPLATES:
        raise ConfigError(
            f"unsupported template {template!r}; available: {', '.join(SUPPORTED_TEMPLATES)}"
        )
    clean_name = name.strip()
    if not clean_name or not _PROJECT_NAME_RE.match(clean_name):
        raise ConfigError(
            "project name must start with a letter and contain only letters, digits, '_', '-' and '.'"
        )
    if clean_name in (".", "..") or "/" in clean_name or "\\" in clean_name:
        raise ConfigError("project name must not contain path separators")
    module = _module_name(clean_name)
    try:
        base_class = pascal_case(clean_name)
    except ConfigError as exc:
        raise ConfigError(str(exc)) from exc
    core_class = base_class + "Core"
    client_class = base_class + "Client"
    package = namespace or _default_namespace(module)
    if not _NAMESPACE_RE.match(package):
        raise ConfigError(
            "--namespace must be a lower-case Java package with at least two segments"
        )
    app_package = package + ".app"
    root = (
        Path(destination).expanduser().resolve()
        if destination is not None
        else (Path.cwd() / clean_name).resolve()
    )
    if root.exists() and any(root.iterdir()):
        raise ConfigError(f"destination already exists and is not empty: {root}")
    version = "0.1.0"
    aar_name = f"{clean_name}-{version}-android.aar"
    style_name = "Theme." + base_class
    title = _title(clean_name)

    files: dict[str, str] = {
        "droidpy.toml": f'''\
[package]
name = "{clean_name}"
version = "{version}"
module = "{module}"
description = "{title} Python core"

[service]
start = "start"
stop = "stop"
version = "version"

[bind]
exports = [
  "{module}.api.greet",
  "{module}.api.version",
]
client_class = "{client_class}"
language = "kotlin"

[android]
runtime = "droidpy"
namespace = "{package}"
java_class = "{core_class}"
abis = ["arm64-v8a"]
min_sdk = 24
compile_sdk = 36
python_version = "3.14"

[python]
requirements = []
''',
        f"src/{module}/__init__.py": f'''\
"""{title} droidpy core package."""

from .api import CORE_VERSION, greet, version
from .service import start, stop

__all__ = ["CORE_VERSION", "greet", "start", "stop", "version"]
''',
        f"src/{module}/api.py": _core_api(),
        f"src/{module}/service.py": _core_service(module, version),
        "settings.gradle.kts": _settings_gradle(module),
        "build.gradle.kts": _root_build_gradle(),
        "gradle.properties": _gradle_properties(),
        "app/build.gradle.kts": _app_build_gradle(
            namespace=app_package, version=version, aar_name=aar_name
        ),
        "app/src/main/AndroidManifest.xml": _android_manifest(title, style_name),
        "app/src/main/res/values/themes.xml": _themes(style_name),
        "app/src/main/java/"
        + app_package.replace(".", "/")
        + "/MainActivity.kt": _main_activity(
            app_package, package, client_class, core_class, title
        ),
        "scripts/build-android.sh": _build_script(
            clean_name, module, version, core_class, client_class
        ),
        "README.md": _readme(
            clean_name, module, package, app_package, core_class, client_class, aar_name
        ),
        ".gitignore": f"""\
.gradle/
.droidpy/
local.properties
app/build/
app/libs/*.aar
dist/
__pycache__/
*.pyc
""",
        "app/libs/.gitkeep": "",
    }

    root.mkdir(parents=True, exist_ok=True)
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for source in TEMPLATES_DIR.rglob("*"):
        relative = source.relative_to(TEMPLATES_DIR)
        target = root / relative
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    script = root / "scripts" / "build-android.sh"
    script.chmod(script.stat().st_mode | 0o111)
    wrapper = root / "gradlew"
    wrapper.chmod(wrapper.stat().st_mode | 0o111)
    return root
