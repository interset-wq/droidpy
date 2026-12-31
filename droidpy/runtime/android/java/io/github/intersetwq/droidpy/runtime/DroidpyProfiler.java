package io.github.intersetwq.droidpy.runtime;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Supplier;

/**
 * Opt-in timing profiler for generated Java/Kotlin bridge calls.
 *
 * <p>Profiling is disabled by default, so the normal call path skips timers and
 * stats bookkeeping. Enable it through
 * {@link DroidpyDiagnostics#setProfilingEnabled(boolean)}
 * (or {@link #setEnabled(boolean)}), call the generated API, then read
 * aggregated per-entry statistics from diagnostics or {@link #snapshot()}.
 */
public final class DroidpyProfiler {
    private static volatile boolean enabled = false;
    private static final ConcurrentHashMap<String, Entry> ENTRIES =
            new ConcurrentHashMap<>();

    private DroidpyProfiler() {}

    public static void setEnabled(boolean value) {
        enabled = value;
    }

    public static boolean isEnabled() {
        return enabled;
    }

    /** Clear all counters while keeping the current enabled state. */
    public static void reset() {
        ENTRIES.clear();
    }

    /** Run a value-producing bridge call and optionally record its timing. */
    public static <T> T measure(String label, Supplier<T> body) {
        if (!enabled) {
            return body.get();
        }
        long start = System.nanoTime();
        boolean failed = false;
        try {
            return body.get();
        } catch (RuntimeException | Error error) {
            failed = true;
            throw error;
        } finally {
            record(label, System.nanoTime() - start, failed);
        }
    }

    /** Run a void bridge call and optionally record its timing. */
    public static void measure(String label, Runnable body) {
        if (!enabled) {
            body.run();
            return;
        }
        long start = System.nanoTime();
        boolean failed = false;
        try {
            body.run();
        } catch (RuntimeException | Error error) {
            failed = true;
            throw error;
        } finally {
            record(label, System.nanoTime() - start, failed);
        }
    }

    /** Return a JSON snapshot of the aggregated profiling data. */
    public static JSONObject snapshot() {
        JSONObject result = new JSONObject();
        try {
            result.put("enabled", enabled);
            long calls = 0;
            long errors = 0;
            long totalNanos = 0;
            JSONObject entries = new JSONObject();
            Map<String, Entry> snapshot = ENTRIES;
            List<String> names = new ArrayList<>(snapshot.keySet());
            Collections.sort(names);
            for (String name : names) {
                Entry entry = snapshot.get(name);
                if (entry == null) {
                    continue;
                }
                long entryCalls;
                long entryErrors;
                long entryTotal;
                long entryMax;
                synchronized (entry) {
                    entryCalls = entry.calls;
                    entryErrors = entry.errors;
                    entryTotal = entry.totalNanos;
                    entryMax = entry.maxNanos;
                }
                JSONObject item = new JSONObject();
                item.put("calls", entryCalls);
                item.put("errors", entryErrors);
                item.put("totalNanos", entryTotal);
                item.put("avgNanos", entryCalls == 0 ? 0 : entryTotal / entryCalls);
                item.put("maxNanos", entryMax);
                entries.put(name, item);
                calls += entryCalls;
                errors += entryErrors;
                totalNanos += entryTotal;
            }
            result.put("calls", calls);
            result.put("errors", errors);
            result.put("totalNanos", totalNanos);
            result.put("totalMs", totalNanos / 1_000_000.0);
            result.put("entries", entries);
        } catch (JSONException error) {
            throw new IllegalStateException("Unable to build profiling report", error);
        }
        return result;
    }

    private static void record(String label, long nanos, boolean failed) {
        String name = label == null || label.isEmpty() ? "unknown" : label;
        Entry entry = ENTRIES.get(name);
        if (entry == null) {
            Entry created = new Entry();
            Entry raced = ENTRIES.putIfAbsent(name, created);
            entry = raced == null ? created : raced;
        }
        synchronized (entry) {
            entry.calls += 1;
            if (failed) {
                entry.errors += 1;
            }
            if (nanos > 0) {
                entry.totalNanos += nanos;
                if (nanos > entry.maxNanos) {
                    entry.maxNanos = nanos;
                }
            }
        }
    }

    private static final class Entry {
        long calls;
        long errors;
        long totalNanos;
        long maxNanos;
    }
}
