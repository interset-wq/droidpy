package io.github.intersetwq.pymobile.typedapp;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.qilvcore.MakeFormatterCallback;
import io.github.intersetwq.pymobile.qilvcore.PymobileException;
import io.github.intersetwq.pymobile.qilvcore.QilvClient;
import io.github.intersetwq.pymobile.qilvcore.Track;
import io.github.intersetwq.pymobile.qilvcore.TrackStatus;
import io.github.intersetwq.pymobile.qilvcore.TrackStore;
import io.github.intersetwq.pymobile.runtime.PymobileBridge;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

public class MainActivity extends Activity {
    private static final String TAG = "PymobileTyped";

    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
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

    private static int settleNativeHandles(int target) throws InterruptedException {
        int live = PymobileBridge.liveHandleCount();
        for (int i = 0; i < 30 && live > target; i++) {
            System.gc();
            Thread.sleep(100);
            live = PymobileBridge.liveHandleCount();
        }
        return live;
    }

    private static String verifyStress(String dataDir) throws Exception {
        String typedDir = dataDir + "/stress-" + System.currentTimeMillis();
        QilvClient.createTrack(typedDir, "Seed", TrackStatus.PENDING);

        List<Track> seed = QilvClient.listTracks(typedDir);
        check(seed.size() == 1, "stress seed missing");
        int baselineHandles = settleNativeHandles(0);
        int peakHandles = baselineHandles;

        ExecutorService pool = Executors.newFixedThreadPool(4);
        List<Future<?>> futures = new ArrayList<>();
        try {
            for (int worker = 0; worker < 4; worker++) {
                futures.add(pool.submit(() -> {
                    for (int i = 0; i < 20; i++) {
                        List<Track> list = QilvClient.listTracks(typedDir);
                        check(list.size() == 1, "concurrent list mismatch");
                        Map<String, Long> counts = QilvClient.countByStatus(typedDir);
                        check(Long.valueOf(1L).equals(counts.get("pending")), "concurrent count mismatch");
                    }
                    return null;
                }));
            }
            for (Future<?> future : futures) {
                future.get(60, TimeUnit.SECONDS);
            }
        } finally {
            pool.shutdownNow();
        }
        peakHandles = Math.max(peakHandles, PymobileBridge.liveHandleCount());

        final int[] reentrant = {0};
        long steps = QilvClient.runWithProgress(5, (percent, message) -> {
            byte[] echoed = QilvClient.echoBytes(new byte[] {(byte) percent});
            check(echoed.length == 1 && echoed[0] == (byte) percent, "reentrant echo mismatch");
            check(QilvClient.listTracks(typedDir).size() == 1, "reentrant list mismatch");
            reentrant[0]++;
        });
        check(steps == 5 && reentrant[0] == 5, "reentrant callback mismatch");

        for (int i = 0; i < 200; i++) {
            try {
                QilvClient.failDemo("value");
                throw new AssertionError("exception storm call should throw");
            } catch (PymobileException error) {
                check("ValueError".equals(error.getPythonType()), "exception storm type mismatch");
            }
        }

        for (int i = 0; i < 100; i++) {
            try (TrackStore store = new TrackStore(typedDir)) {
                check(store.getCount() == 1, "handle cycle count mismatch");
            }
        }
        check(QilvClient.openHandleCount() == 0, "handle cycle leaked a Java handle");
        peakHandles = Math.max(peakHandles, PymobileBridge.liveHandleCount());

        int finalHandles = settleNativeHandles(baselineHandles + 50);
        check(finalHandles <= baselineHandles + 50,
                "native handle leak: baseline=" + baselineHandles + " peak=" + peakHandles + " final=" + finalHandles);
        return "concurrent=160 reentrant=5 exceptions=200 handle_cycles=100 native_handles="
                + baselineHandles + "/" + peakHandles + "/" + finalHandles;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView view = new TextView(this);
        view.setText("pymobile M6.3 typed bridge");
        setContentView(view);
        new Thread(() -> {
            String result = "FAIL";
            String detail = "";
            try {
                String dataDir = getFilesDir().getAbsolutePath() + "/typed-demo";
                detail = verifyTyped(getApplicationContext(), dataDir);
                Log.i(TAG, "PYMOBILE_M6_TYPED: " + detail);
                String stress = verifyStress(dataDir);
                Log.i(TAG, "PYMOBILE_M6_STRESS: " + stress);
                detail += "\n" + stress;
                result = "PASS";
            } catch (Throwable error) {
                detail = Log.getStackTraceString(error);
                Log.e(TAG, "PYMOBILE_M6_TYPED_RESULT: FAIL", error);
            }
            if ("PASS".equals(result)) {
                Log.i(TAG, "PYMOBILE_M6_TYPED_RESULT: PASS");
            }
            final String finalDetail = detail;
            final String finalResult = result;
            runOnUiThread(() -> view.setText("PYMOBILE_M6_TYPED_RESULT: " + finalResult + "\n" + finalDetail));
        }).start();
    }
}
