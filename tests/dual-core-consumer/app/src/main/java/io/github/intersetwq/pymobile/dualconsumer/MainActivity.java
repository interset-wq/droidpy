package io.github.intersetwq.pymobile.dualconsumer;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.fastapiv2core.FastapiV2Core;
import io.github.intersetwq.pymobile.hellocore.HelloClient;
import io.github.intersetwq.pymobile.hellocore.HelloCore;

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
                int helloPort = HelloCore.start(getApplicationContext(), root + "/hello", token());
                String helloHealth = httpGet("http://127.0.0.1:" + helloPort + "/health");
                Log.i(TAG, "PYMOBILE_DUAL: hello " + helloHealth);

                HelloClient.initialize(getApplicationContext());
                String greeting = HelloClient.greet("dual-core");
                boolean greetOk = "Hello, dual-core!".equals(greeting);
                byte[] echo = HelloClient.echoBytes("dual-core".getBytes(StandardCharsets.UTF_8));
                // hello_core.echo_bytes reverses the input bytes.
                boolean echoOk = Arrays.equals(
                        "eroc-laud".getBytes(StandardCharsets.UTF_8), echo);

                int fastapiPort = FastapiV2Core.start(getApplicationContext(), root + "/fastapi", token());
                String fastapiHealth = httpGet("http://127.0.0.1:" + fastapiPort + "/health");
                Log.i(TAG, "PYMOBILE_DUAL: fastapi_v2 " + fastapiHealth);

                boolean ok = helloHealth.startsWith("200 ")
                        && helloHealth.contains("3.14.8")
                        && greetOk
                        && echoOk
                        && fastapiHealth.startsWith("200 ")
                        && fastapiHealth.contains("3.14.8")
                        && fastapiHealth.contains("orjson")
                        && fastapiHealth.contains("13.0");
                Log.i(TAG, "PYMOBILE_DUAL_RESULT: " + (ok ? "PASS" : "FAIL")
                        + " hello=" + helloHealth.split(" ")[0]
                        + " greet=" + greetOk
                        + " echo=" + echoOk
                        + " fastapi_v2=" + fastapiHealth.split(" ")[0]);
                Log.i(TAG, "PYMOBILE_TEST_RESULT: " + (ok ? "PASS" : "FAIL"));
                HelloCore.stop();
                FastapiV2Core.stop();
            } catch (Throwable error) {
                Log.e(TAG, "PYMOBILE_TEST_RESULT: FAIL", error);
            }
        }).start();
    }
}
