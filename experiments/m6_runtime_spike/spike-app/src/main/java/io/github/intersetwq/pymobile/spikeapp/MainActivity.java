package io.github.intersetwq.pymobile.spikeapp;

import android.app.Activity;
import android.os.Bundle;
import android.system.Os;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.spike.PymobileRuntime;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

public class MainActivity extends Activity {
    private static final String TAG = "PymobileSpike";

    private static void extractZip(InputStream in, File targetDir) throws Exception {
        byte[] buffer = new byte[16384];
        try (ZipInputStream zip = new ZipInputStream(in)) {
            ZipEntry entry;
            while ((entry = zip.getNextEntry()) != null) {
                File target = new File(targetDir, entry.getName());
                if (entry.isDirectory()) {
                    target.mkdirs();
                } else {
                    File parent = target.getParentFile();
                    if (parent != null) parent.mkdirs();
                    try (OutputStream out = new FileOutputStream(target)) {
                        int read;
                        while ((read = zip.read(buffer)) > 0) out.write(buffer, 0, read);
                    }
                }
            }
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setText("pymobile M6.1 clean runtime spike");
        setContentView(view);
        new Thread(() -> {
            try {
                Os.setenv("TMPDIR", getCacheDir().getAbsolutePath(), false);
                long extractStart = System.nanoTime();
                File home = new File(getFilesDir(), "python");
                if (!new File(home, "lib/python3.14/os.py").isFile()) {
                    extractZip(getAssets().open("python314.zip"), home);
                }
                long extractMs = (System.nanoTime() - extractStart) / 1_000_000L;

                long start = System.nanoTime();
                PymobileRuntime.start(home.getAbsolutePath());
                long startMs = (System.nanoTime() - start) / 1_000_000L;

                long firstStart = System.nanoTime();
                String version = PymobileRuntime.call("platform", "python_version", null);
                long firstCallMs = (System.nanoTime() - firstStart) / 1_000_000L;

                String json = PymobileRuntime.call("json", "loads", "{\"ok\": true}");
                boolean exceptionOk = false;
                String exceptionMessage = "";
                try {
                    PymobileRuntime.call("json", "loads", "{");
                } catch (IllegalArgumentException error) {
                    exceptionOk = true;
                    exceptionMessage = String.valueOf(error.getMessage());
                }

                long warmStart = System.nanoTime();
                int iterations = 500;
                for (int i = 0; i < iterations; i++) {
                    PymobileRuntime.call("platform", "python_version", null);
                }
                long warmMicros = (System.nanoTime() - warmStart) / 1000L / iterations;

                boolean ok = "3.14.8".equals(version) && json.contains("'ok': True")
                        && exceptionOk && exceptionMessage.contains("JSONDecodeError");
                Log.i(TAG, "PYMOBILE_M6_SPIKE: version=" + version
                        + " extract_ms=" + extractMs + " start_ms=" + startMs
                        + " first_call_ms=" + firstCallMs + " warm_us=" + warmMicros
                        + " json=" + json + " exception=" + exceptionOk + " msg=" + exceptionMessage);
                Log.i(TAG, "PYMOBILE_M6_SPIKE_RESULT: " + (ok ? "PASS" : "FAIL"));
            } catch (Throwable error) {
                Log.e(TAG, "PYMOBILE_M6_SPIKE_RESULT: FAIL", error);
            }
        }).start();
    }
}
