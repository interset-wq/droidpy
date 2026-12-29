package io.github.intersetwq.pymobile.consumer;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.qilvcore.QilvCore;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;

public class MainActivity extends Activity {
    private static final String TAG = "PymobileDemo";

    private static void log(String message) {
        Log.i(TAG, message);
    }

    private static String randomToken() {
        byte[] bytes = new byte[24];
        new SecureRandom().nextBytes(bytes);
        StringBuilder builder = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) {
            builder.append(String.format("%02x", value));
        }
        return builder.toString();
    }

    private static String http(String method, String urlText, String token, String body) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(urlText).openConnection();
        connection.setRequestMethod(method);
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(10000);
        if (token != null) {
            connection.setRequestProperty("Authorization", "Bearer " + token);
        }
        if (body != null) {
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json");
            try (OutputStream output = connection.getOutputStream()) {
                output.write(body.getBytes(StandardCharsets.UTF_8));
            }
        }
        int code = connection.getResponseCode();
        InputStream stream = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
        StringBuilder response = new StringBuilder();
        if (stream != null) {
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    response.append(line);
                }
            }
        }
        connection.disconnect();
        return code + " " + response;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        final TextView view = new TextView(this);
        view.setText("Starting pymobile demo...");
        setContentView(view);

        new Thread(() -> {
            String result = "FAIL";
            String detail = "";
            try {
                String token = randomToken();
                String dataDir = getFilesDir().getAbsolutePath() + "/pymobile-demo";
                log("starting core with dataDir=" + dataDir);
                int port = QilvCore.start(getApplicationContext(), dataDir, token);
                log("core started on port " + port);
                String base = "http://127.0.0.1:" + port;
                log("version=" + QilvCore.version());
                detail += "health=" + http("GET", base + "/health", null, null) + "\n";
                detail += "no-token=" + http("GET", base + "/api/v1/tracks", null, null) + "\n";
                detail += "create=" + http("POST", base + "/api/v1/tracks", token,
                        "{\"title\":\"Hello from Android\"}") + "\n";
                String list = http("GET", base + "/api/v1/tracks", token, null);
                detail += "list=" + list + "\n";
                log("health -> " + detail);
                QilvCore.stop();
                log("core stopped");
                if (list.contains("Hello from Android")) {
                    result = "PASS";
                }
            } catch (Throwable error) {
                detail = Log.getStackTraceString(error);
                log("PYMOBILE_TEST_RESULT: FAIL " + detail);
            }
            log("PYMOBILE_TEST_RESULT: " + result);
            final String finalResult = result;
            final String finalDetail = detail;
            runOnUiThread(() -> view.setText("PYMOBILE_TEST_RESULT: " + finalResult + "\n" + finalDetail));
        }).start();
    }
}
