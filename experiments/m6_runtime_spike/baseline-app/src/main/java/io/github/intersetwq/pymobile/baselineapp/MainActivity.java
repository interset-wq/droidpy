package io.github.intersetwq.pymobile.baselineapp;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends Activity {
    private static final String TAG = "PymobileSpike";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setText("Chaquopy runtime baseline");
        setContentView(view);
        new Thread(() -> {
            try {
                long start = System.nanoTime();
                Python.start(new AndroidPlatform(getApplicationContext()));
                long startMs = (System.nanoTime() - start) / 1_000_000L;

                long firstStart = System.nanoTime();
                PyObject module = Python.getInstance().getModule("platform");
                String version = module.callAttr("python_version").toString();
                long firstCallMs = (System.nanoTime() - firstStart) / 1_000_000L;

                long warmStart = System.nanoTime();
                int iterations = 500;
                for (int i = 0; i < iterations; i++) {
                    Python.getInstance().getModule("platform").callAttr("python_version").toString();
                }
                long warmMicros = (System.nanoTime() - warmStart) / 1000L / iterations;
                Log.i(TAG, "PYMOBILE_M6_BASELINE: version=" + version
                        + " start_ms=" + startMs + " first_call_ms=" + firstCallMs
                        + " warm_us=" + warmMicros);
                Log.i(TAG, "PYMOBILE_M6_BASELINE_RESULT: " + ("3.14.8".equals(version) ? "PASS" : "FAIL"));
            } catch (Throwable error) {
                Log.e(TAG, "PYMOBILE_M6_BASELINE_RESULT: FAIL", error);
            }
        }).start();
    }
}
