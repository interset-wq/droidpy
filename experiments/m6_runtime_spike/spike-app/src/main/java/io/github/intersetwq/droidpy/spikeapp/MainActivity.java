package io.github.intersetwq.droidpy.spikeapp;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.droidpy.runtime.DroidpyPayload;
import io.github.intersetwq.droidpy.spike.DroidpyRuntime;

public class MainActivity extends Activity {
    private static final String TAG = "DroidpySpike";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setText("droidpy M6.2 runtime payload spike");
        setContentView(view);
        boolean payloadErrorTests = getIntent().getBooleanExtra("payloadErrorTests", false);
        new Thread(() -> {
            try {
                if (payloadErrorTests) {
                    String errors = DroidpyPayload.verifyErrorHandling(getApplicationContext());
                    Log.i(TAG, "DROIDPY_M6_PAYLOAD_ERRORS: " + errors);
                }

                long payloadStart = System.nanoTime();
                DroidpyPayload.Installed payload = DroidpyPayload.install(getApplicationContext());
                long payloadMs = (System.nanoTime() - payloadStart) / 1_000_000L;
                Log.i(TAG, "DROIDPY_M6_PAYLOAD: id=" + payload.payloadId
                        + " reused=" + payload.reused
                        + " repaired=" + payload.repaired
                        + " copy_ms=" + payload.copyMs
                        + " verify_ms=" + payload.verifyMs
                        + " total_ms=" + payloadMs
                        + " stale_removed=" + payload.staleRemoved
                        + " dir=" + payload.payloadDir
                        + " native=" + payload.nativeLibraryDir);

                long start = System.nanoTime();
                DroidpyRuntime.start(payload.payloadDir, payload.nativeLibraryDir);
                long startMs = (System.nanoTime() - start) / 1_000_000L;

                long firstStart = System.nanoTime();
                String version = DroidpyRuntime.call("platform", "python_version", null);
                long firstCallMs = (System.nanoTime() - firstStart) / 1_000_000L;

                String json = DroidpyRuntime.call("json", "loads", "{\"ok\": true}");
                boolean exceptionOk = false;
                String exceptionMessage = "";
                try {
                    DroidpyRuntime.call("json", "loads", "{");
                } catch (IllegalArgumentException error) {
                    exceptionOk = true;
                    exceptionMessage = String.valueOf(error.getMessage());
                }

                long modulesStart = System.nanoTime();
                String modules = DroidpyRuntime.call("m6probe", "selftest", null);
                long modulesMs = (System.nanoTime() - modulesStart) / 1_000_000L;

                long warmStart = System.nanoTime();
                int iterations = 500;
                for (int i = 0; i < iterations; i++) {
                    DroidpyRuntime.call("platform", "python_version", null);
                }
                long warmMicros = (System.nanoTime() - warmStart) / 1000L / iterations;

                boolean ok = "3.14.8".equals(version)
                        && json.contains("'ok': True")
                        && exceptionOk
                        && exceptionMessage.contains("JSONDecodeError")
                        && modules.contains("ok=True")
                        && modules.contains("probe_wheel=")
                        && modules.contains("native=orjson.orjson");
                Log.i(TAG, "DROIDPY_M6_SPIKE: version=" + version
                        + " payload_ms=" + payloadMs
                        + " start_ms=" + startMs
                        + " first_call_ms=" + firstCallMs
                        + " modules_ms=" + modulesMs
                        + " warm_us=" + warmMicros
                        + " json=" + json
                        + " exception=" + exceptionOk
                        + " msg=" + exceptionMessage
                        + " modules=" + modules);
                Log.i(TAG, "DROIDPY_M6_SPIKE_RESULT: " + (ok ? "PASS" : "FAIL"));
            } catch (Throwable error) {
                Log.e(TAG, "DROIDPY_M6_SPIKE_RESULT: FAIL", error);
            }
        }).start();
    }
}
