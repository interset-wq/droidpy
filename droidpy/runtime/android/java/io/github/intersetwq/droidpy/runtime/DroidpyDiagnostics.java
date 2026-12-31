package io.github.intersetwq.droidpy.runtime;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * Runtime health and version report for app developers.
 *
 * The report combines the installed payload metadata with a snapshot from the
 * Python loader: interpreter version, wheel list/mode, native modules and
 * preloaded shared libraries. It never starts the runtime on its own; call it
 * after the generated client/bridge has initialized.
 */
public final class DroidpyDiagnostics {
    private DroidpyDiagnostics() {}

    /** Enable or disable opt-in timings for generated bridge calls. */
    public static void setProfilingEnabled(boolean enabled) {
        DroidpyProfiler.setEnabled(enabled);
    }

    public static boolean isProfilingEnabled() {
        return DroidpyProfiler.isEnabled();
    }

    /** Clear profiling counters while keeping the current enabled state. */
    public static void resetProfiling() {
        DroidpyProfiler.reset();
    }

    /** Return aggregated bridge call timings as a JSON object. */
    public static JSONObject profilingReport() {
        return DroidpyProfiler.snapshot();
    }

    public static JSONObject report() {
        return report("");
    }

    public static JSONObject report(String coreVersion) {
        JSONObject result = new JSONObject();
        try {
            DroidpyPayload.Installed payload = DroidpyBridge.installedPayload();
            boolean started = DroidpyBridge.isStarted();
            result.put("started", started);
            if (payload != null) {
                result.put("droidpyVersion", payload.droidpyVersion);
                result.put("payloadId", payload.payloadId);
                result.put("payloadDir", payload.payloadDir);
                result.put("reused", payload.reused);
                result.put("repaired", payload.repaired);
                result.put("copyMs", payload.copyMs);
                result.put("verifyMs", payload.verifyMs);
                result.put("totalMs", payload.totalMs);
                result.put("staleRemoved", payload.staleRemoved);
                result.put("nativeLibraryDir", payload.nativeLibraryDir);
            } else {
                result.put("droidpyVersion", "unknown");
                result.put("payloadId", "");
            }
            result.put("coreVersion", coreVersion == null ? "" : coreVersion);
            JSONObject python = new JSONObject();
            if (started) {
                try (DroidpyScope scope = DroidpyScope.open()) {
                    DroidpyObject helper = DroidpyBridge.module("_droidpy_runtime");
                    DroidpyObject text = helper.callAttr("diagnostics_json");
                    python = new JSONObject(text.toString());
                }
                result.put("liveHandles", DroidpyBridge.liveHandleCount());
                result.put("javaCallbackRefs", DroidpyBridge.liveCallbackRefCount());
                result.put("hostCallbacks", DroidpyPlatform.hostCount());
            } else {
                result.put("liveHandles", 0);
                result.put("javaCallbackRefs", 0);
                result.put("hostCallbacks", DroidpyPlatform.hostCount());
            }
            result.put("python", python);
            result.put("pythonVersion", python.optString("python_version", ""));
            result.put("profiling", DroidpyProfiler.snapshot());
        } catch (JSONException | RuntimeException error) {
            throw new IllegalStateException(
                    "Unable to build droidpy diagnostics report: " + error.getMessage(), error);
        }
        return result;
    }

    public static String reportJson() {
        return reportJson("");
    }

    public static String reportJson(String coreVersion) {
        try {
            return report(coreVersion).toString(2);
        } catch (JSONException error) {
            throw new IllegalStateException("Unable to format diagnostics report", error);
        }
    }

    public static String formatReport() {
        return formatReport("");
    }

    public static String formatReport(String coreVersion) {
        JSONObject report = report(coreVersion);
        JSONObject python = report.optJSONObject("python");
        if (python == null) {
            python = new JSONObject();
        }
        StringBuilder out = new StringBuilder();
        out.append("droidpy ").append(report.optString("droidpyVersion", "unknown"));
        String version = report.optString("coreVersion", "");
        if (!version.isEmpty()) {
            out.append(" (core ").append(version).append(')');
        }
        out.append('\n');
        out.append("started: ").append(report.optBoolean("started", false)).append('\n');
        out.append("payload: ").append(report.optString("payloadId", "none"));
        if (report.has("reused")) {
            out.append(" (reused=").append(report.optBoolean("reused"))
                    .append(", repaired=").append(report.optBoolean("repaired"))
                    .append(", totalMs=").append(report.optLong("totalMs"))
                    .append(')');
        }
        out.append('\n');
        out.append("python: ").append(python.optString("python_version", "not started"));
        String implementation = python.optString("python_implementation", "");
        if (!implementation.isEmpty()) {
            out.append(" (").append(implementation).append(')');
        }
        out.append('\n');
        out.append("wheels: ")
                .append(python.optInt("wheel_count", 0))
                .append(" (mode=")
                .append(python.optString("wheel_files", "unknown"))
                .append(")\n");
        out.append("native modules: available=")
                .append(python.optJSONArray("native_modules_available") == null
                        ? 0
                        : python.optJSONArray("native_modules_available").length())
                .append(", loaded=")
                .append(python.optJSONArray("native_modules_loaded") == null
                        ? 0
                        : python.optJSONArray("native_modules_loaded").length())
                .append('\n');
        out.append("native libraries: preloaded=")
                .append(python.optJSONArray("native_libraries_preloaded") == null
                        ? 0
                        : python.optJSONArray("native_libraries_preloaded").length())
                .append('\n');
        out.append("live handles: ").append(report.optLong("liveHandles", 0))
                .append(" (java callback refs: ")
                .append(report.optInt("javaCallbackRefs", 0))
                .append(", host callbacks: ")
                .append(report.optInt("hostCallbacks", 0))
                .append(')');
        JSONObject profiling = report.optJSONObject("profiling");
        if (profiling != null) {
            out.append('\n');
            out.append("profiling: enabled=").append(profiling.optBoolean("enabled", false))
                    .append(" calls=").append(profiling.optLong("calls", 0))
                    .append(" errors=").append(profiling.optLong("errors", 0))
                    .append(" totalMs=").append(profiling.optDouble("totalMs", 0.0));
        }
        return out.toString();
    }
}
