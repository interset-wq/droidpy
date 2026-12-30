package io.github.intersetwq.pymobile.dualconsumer;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.fastapiv2core.FastapiV2Core;
import io.github.intersetwq.pymobile.qilvcore.QilvClient;
import io.github.intersetwq.pymobile.qilvcore.QilvCore;

import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Arrays;

public class MainActivity extends Activity {
    private static final String TAG = "PymobileDemo";

    private static String token() {
        byte[] bytes = new byte[24];
        new SecureRandom().nextBytes(bytes);
        StringBuilder out = new StringBuilder();
        for (byte value : bytes) out.append(String.format("%02x", value));
        return out.toString();
    }

    private static String httpGet(String url) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(5000);
        connection.setReadTimeout(5000);
        int code = connection.getResponseCode();
        StringBuilder body = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(connection.getInputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) body.append(line);
        }
        return code + " " + body;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setText("pymobile dual-core shared runtime check");
        setContentView(view);
        new Thread(() -> {
            try {
                String root = getFilesDir().getAbsolutePath();
                int qilvPort = QilvCore.start(getApplicationContext(), root + "/qilv", token());
                String qilvHealth = httpGet("http://127.0.0.1:" + qilvPort + "/health");
                Log.i(TAG, "PYMOBILE_DUAL: qilv " + qilvHealth);

                QilvClient.initialize(getApplicationContext());
                byte[] echo = QilvClient.echoBytes("dual-core".getBytes(StandardCharsets.UTF_8));
                // qilv_core.echo_bytes reverses the input bytes.
                boolean echoOk = Arrays.equals(
                        "eroc-laud".getBytes(StandardCharsets.UTF_8), echo);

                int fastapiPort = FastapiV2Core.start(getApplicationContext(), root + "/fastapi", token());
                String fastapiHealth = httpGet("http://127.0.0.1:" + fastapiPort + "/health");
                Log.i(TAG, "PYMOBILE_DUAL: fastapi_v2 " + fastapiHealth);

                boolean ok = qilvHealth.startsWith("200 ")
                        && qilvHealth.contains("3.14.8")
                        && echoOk
                        && fastapiHealth.startsWith("200 ")
                        && fastapiHealth.contains("3.14.8")
                        && fastapiHealth.contains("orjson")
                        && fastapiHealth.contains("13.0");
                Log.i(TAG, "PYMOBILE_DUAL_RESULT: " + (ok ? "PASS" : "FAIL")
                        + " qilv=" + qilvHealth.split(" ")[0]
                        + " echo=" + echoOk
                        + " fastapi_v2=" + fastapiHealth.split(" ")[0]);
                Log.i(TAG, "PYMOBILE_TEST_RESULT: " + (ok ? "PASS" : "FAIL"));
                QilvCore.stop();
                FastapiV2Core.stop();
            } catch (Throwable error) {
                Log.e(TAG, "PYMOBILE_TEST_RESULT: FAIL", error);
            }
        }).start();
    }
}
