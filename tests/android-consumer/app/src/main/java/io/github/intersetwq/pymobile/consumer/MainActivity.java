package io.github.intersetwq.pymobile.consumer;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.qilvcore.MakeFormatterCallback;
import io.github.intersetwq.pymobile.qilvcore.PymobileException;
import io.github.intersetwq.pymobile.qilvcore.QilvClient;
import io.github.intersetwq.pymobile.qilvcore.QilvCore;
import io.github.intersetwq.pymobile.qilvcore.Track;
import io.github.intersetwq.pymobile.qilvcore.TrackStatus;
import io.github.intersetwq.pymobile.qilvcore.TrackStore;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

public class MainActivity extends Activity {
    private static final String TAG = "PymobileDemo";

    private static void log(String message) {
        Log.i(TAG, message);
    }

    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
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

    private static String verifyTyped(android.content.Context context, String dataDir) throws Exception {
        String typedDir = dataDir + "/typed-" + System.currentTimeMillis();
        QilvClient.initialize(context);
        check(QilvClient.isInitialized(), "QilvClient should be initialized");
        QilvClient.setHandleDebug(true);

        Track first = QilvClient.createTrack(typedDir, "Typed one", TrackStatus.PENDING);
        check(first.getId() > 0, "created id should be positive");
        check("Typed one".equals(first.getTitle()), "created title mismatch");
        check(first.getStatus() == TrackStatus.PENDING, "created status mismatch");
        check(first.getCreatedAt() != null && !first.getCreatedAt().isEmpty(), "created_at missing");
        Track second = QilvClient.createTrack(typedDir, "Typed two", TrackStatus.DONE);
        check(second.getStatus() == TrackStatus.DONE, "second status mismatch");

        List<Track> tracks = QilvClient.listTracks(typedDir);
        check(tracks.size() == 2, "expected two tracks, got " + tracks.size());
        check("Typed one".equals(tracks.get(0).getTitle()), "first track title mismatch");
        check(tracks.get(0).equals(first), "POJO equality mismatch");

        Track found = QilvClient.findTrack(typedDir, first.getId());
        check(found != null && found.getStatus() == TrackStatus.PENDING, "find_track failed");
        check(QilvClient.findTrack(typedDir, 999999L) == null, "missing track should map to null");

        Map<String, Long> counts = QilvClient.countByStatus(typedDir);
        check(Long.valueOf(1L).equals(counts.get("pending")), "pending count mismatch: " + counts);
        check(Long.valueOf(1L).equals(counts.get("done")), "done count mismatch: " + counts);

        byte[] echoed = QilvClient.echoBytes(new byte[] {1, 2, 3});
        check(Arrays.equals(echoed, new byte[] {3, 2, 1}), "bytes conversion mismatch");

        Map<String, Long> weights = new HashMap<>();
        weights.put("pending", 2L);
        weights.put("done", 1L);
        String summary = QilvClient.summarizeTracks(tracks, weights, "all");
        check("all: 2/3:Typed one,Typed two".equals(summary), "container/POJO input mismatch: " + summary);
        String defaultSummary = QilvClient.summarizeTracks(tracks, weights, null);
        check("tracks: 2/3:Typed one,Typed two".equals(defaultSummary),
                "optional input mismatch: " + defaultSummary);

        final StringBuilder seen = new StringBuilder();
        long steps = QilvClient.runWithProgress(3, (percent, message) -> {
            seen.append(percent).append(':').append(message).append(';');
        });
        check(steps == 3, "progress steps mismatch");
        check("1:step 1 of 3;2:step 2 of 3;3:step 3 of 3;".equals(seen.toString()),
                "callback events mismatch: " + seen);

        MakeFormatterCallback formatter = QilvClient.makeFormatter(">> ");
        check(">> hello".equals(formatter.call("hello")), "returned callback result mismatch");

        try {
            QilvClient.failDemo("value");
            throw new AssertionError("fail_demo should throw");
        } catch (PymobileException error) {
            check("ValueError".equals(error.getPythonType()),
                    "expected ValueError, got " + error.getPythonType());
            check("bad value".equals(error.getPythonMessage()),
                    "expected message 'bad value', got " + error.getPythonMessage());
            check(error.getPythonTraceback() != null
                    && error.getPythonTraceback().contains("ValueError"), "traceback missing Python details");
        }
        try {
            QilvClient.failDemo("type");
            throw new AssertionError("fail_demo should throw");
        } catch (PymobileException error) {
            check("TypeError".equals(error.getPythonType()),
                    "expected TypeError, got " + error.getPythonType());
        }

        Track asyncTrack = QilvClient.createTrackAsync(typedDir, "Async one", TrackStatus.ACTIVE)
                .get(30, TimeUnit.SECONDS);
        check("Async one".equals(asyncTrack.getTitle()), "async create failed");
        List<Track> all = QilvClient.listTracksAsync(typedDir).get(30, TimeUnit.SECONDS);
        check(all.size() == 3, "expected three tracks after async create, got " + all.size());

        TrackStore store = new TrackStore(typedDir);
        try {
            check(QilvClient.openHandleCount() == 1, "expected one open handle");
            check(QilvClient.dumpOpenHandles().contains("TrackStore"), "leak report should name TrackStore");
            check(store.getCount() == 3, "store count mismatch");
            store.setLabel("main");
            check("main".equals(store.getLabel()), "property setter/getter mismatch");
            Track stored = store.createTrack("Store one", TrackStatus.DONE);
            check(store.getCount() == 4, "store count after create mismatch");
            Track storedFound = store.findTrack(stored.getId());
            check(storedFound != null && "Store one".equals(storedFound.getTitle()), "store find mismatch");
            List<Track> storedList = store.listTracks();
            check(storedList.size() == 4, "store list size mismatch");
            check(store.deleteTrack(stored.getId()), "store delete should return true");
            check(!store.deleteTrack(stored.getId()), "second store delete should return false");
            check(store.listTracksAsync().get(30, TimeUnit.SECONDS).size() == 3, "store async list failed");
        } finally {
            store.close();
        }
        store.close();
        check(QilvClient.openHandleCount() == 0, "expected no open handles after close");
        try {
            store.getCount();
            throw new AssertionError("closed handle should reject calls");
        } catch (IllegalStateException expected) {
            check(expected.getMessage().contains("closed"), "unexpected closed-handle message");
        }

        check(QilvClient.deleteTrack(typedDir, asyncTrack.getId()), "top-level delete failed");
        check(QilvClient.listTracks(typedDir).size() == 2, "expected two tracks after delete");
        return "tracks=2, callback=" + seen + ", async=ok, handle=closed, exception=ValueError";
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

                String typedDetail = verifyTyped(getApplicationContext(), dataDir);
                log("PYMOBILE_TYPED_RESULT: PASS " + typedDetail);
                detail += "typed=" + typedDetail + "\n";
                if (list.contains("Hello from Android")) {
                    result = "PASS";
                }
            } catch (Throwable error) {
                log("PYMOBILE_TYPED_RESULT: FAIL " + Log.getStackTraceString(error));
                detail = Log.getStackTraceString(error);
            }
            log("PYMOBILE_TEST_RESULT: " + result);
            final String finalResult = result;
            final String finalDetail = detail;
            runOnUiThread(() -> view.setText("PYMOBILE_TEST_RESULT: " + finalResult + "\n" + finalDetail));
        }).start();
    }
}
