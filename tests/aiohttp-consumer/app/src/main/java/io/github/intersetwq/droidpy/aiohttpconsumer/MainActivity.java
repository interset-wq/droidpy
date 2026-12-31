package io.github.intersetwq.droidpy.aiohttpconsumer;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.droidpy.aiohttpcore.AiohttpClient;
import io.github.intersetwq.droidpy.aiohttpcore.AiohttpCore;

public class MainActivity extends Activity {
    private static final String TAG = "DroidpyDemo";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setText("droidpy aiohttp + cryptography wheel check");
        setContentView(view);
        new Thread(() -> {
            try {
                AiohttpClient.initialize(getApplicationContext());
                String result = AiohttpClient.probe();
                boolean ok = result.contains("aiohttp=3.14.5")
                        && result.contains("multidict=7.3.0")
                        && result.contains("yarl=1.25.1")
                        && result.contains("frozenlist=1.8.0")
                        && result.contains("propcache=0.5.4")
                        && result.contains("zstandard=0.26.0")
                        && result.contains("cffi=2.1.1")
                        && result.contains("cryptography=51.0.1")
                        && "0.1.0".equals(AiohttpCore.version());
                Log.i(TAG, "AIOHTTP_PROBE_RESULT: " + result);
                Log.i(TAG, "DROIDPY_AIOHTTP_RESULT: " + (ok ? "PASS" : "FAIL"));
                Log.i(TAG, "DROIDPY_TEST_RESULT: " + (ok ? "PASS" : "FAIL"));
            } catch (Throwable error) {
                Log.e(TAG, "DROIDPY_TEST_RESULT: FAIL", error);
            }
        }).start();
    }
}
