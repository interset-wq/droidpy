package io.github.intersetwq.pymobile.consumer;

import android.Manifest;
import android.app.Activity;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.pymobile.hellocore.HelloClient;
import io.github.intersetwq.pymobile.hellocore.HelloCore;
import io.github.intersetwq.pymobile.hellocore.PymobileException;
import io.github.intersetwq.pymobile.hellocore.PymobileFiles;
import io.github.intersetwq.pymobile.hellocore.PymobileForegroundService;
import io.github.intersetwq.pymobile.hellocore.PymobileMedia;
import io.github.intersetwq.pymobile.hellocore.PymobilePermissions;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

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
        HelloClient.initialize(context);
        check(HelloClient.isInitialized(), "HelloClient should be initialized");
        HelloClient.setHandleDebug(true);

        String greeting = HelloClient.greet("Android");
        check("Hello, Android!".equals(greeting), "greet mismatch: " + greeting);
        String async = HelloClient.greetAsync("Async").get(30, TimeUnit.SECONDS);
        check("Hello, Async!".equals(async), "async greet mismatch: " + async);
        byte[] echoed = HelloClient.echoBytes(new byte[] {1, 2, 3});
        check(Arrays.equals(echoed, new byte[] {3, 2, 1}), "bytes conversion mismatch");

        try {
            HelloClient.failDemo("value");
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
            HelloClient.failDemo("type");
            throw new AssertionError("fail_demo should throw");
        } catch (PymobileException error) {
            check("TypeError".equals(error.getPythonType()),
                    "expected TypeError, got " + error.getPythonType());
        }
        try {
            HelloClient.greet("  ");
            throw new AssertionError("empty name should throw");
        } catch (PymobileException error) {
            check("ValueError".equals(error.getPythonType()),
                    "expected ValueError for empty name, got " + error.getPythonType());
        }
        return "greet=" + greeting + ", bytes=ok, async=ok, exception=ValueError";
    }

    private static byte[] readAll(InputStream stream) throws Exception {
        try (InputStream input = stream; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int read;
            while ((read = input.read(buffer)) >= 0) {
                output.write(buffer, 0, read);
            }
            return output.toByteArray();
        }
    }

    private static int countRows(Activity activity, Uri uri) {
        try (Cursor cursor = activity.getContentResolver().query(
                uri, new String[] {"_id"}, null, null, null)) {
            return cursor == null ? 0 : cursor.getCount();
        }
    }

    private static String verifyExtras(Activity activity, String dataDir) throws Exception {
        // PymobileFiles + PymobileFileProvider.
        File shared = new File(dataDir, "extras-share.txt");
        byte[] sharedBytes = "hello pymobile files".getBytes(StandardCharsets.UTF_8);
        try (FileOutputStream output = new FileOutputStream(shared)) {
            output.write(sharedBytes);
        }
        Uri uri = PymobileFiles.uriFor(activity, shared);
        check("content".equals(uri.getScheme()), "file uri scheme mismatch");
        check(PymobileFiles.authority(activity).endsWith(".pymobile.hellocore.files"),
                "file authority mismatch: " + PymobileFiles.authority(activity));
        check("text/plain".equals(activity.getContentResolver().getType(uri)),
                "provider mime type mismatch");
        try (Cursor cursor = activity.getContentResolver().query(
                uri, new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null)) {
            check(cursor != null && cursor.moveToFirst(), "provider query failed");
            check("extras-share.txt".equals(cursor.getString(0)), "provider display name mismatch");
            check(cursor.getLong(1) == sharedBytes.length, "provider size mismatch");
        }
        byte[] roundTrip = readAll(activity.getContentResolver().openInputStream(uri));
        check(Arrays.equals(roundTrip, sharedBytes), "provider content mismatch");
        boolean rejectedOutside = false;
        try {
            PymobileFiles.uriFor(activity, new File("/system/build.prop"));
        } catch (IllegalArgumentException expected) {
            rejectedOutside = true;
        }
        check(rejectedOutside, "files outside app directories should be rejected");

        // PymobileMedia: save image and video through MediaStore and clean up.
        byte[] png = Base64.decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
                Base64.DEFAULT);
        String stamp = String.valueOf(System.currentTimeMillis());
        File imageSource = new File(activity.getCacheDir(), "pymobile-image-" + stamp + ".png");
        try (FileOutputStream output = new FileOutputStream(imageSource)) {
            output.write(png);
        }
        Uri imageUri = PymobileMedia.saveImage(activity, imageSource, "pymobile-" + stamp + ".png", "PymobileTest");
        check(imageUri != null && "content".equals(imageUri.getScheme()), "media image uri missing");
        byte[] imageRead = readAll(activity.getContentResolver().openInputStream(imageUri));
        check(Arrays.equals(imageRead, png), "media image content mismatch");
        int imageDeleted = activity.getContentResolver().delete(imageUri, null, null);
        log("media image uri=" + imageUri + " deleted=" + imageDeleted);
        check(countRows(activity, imageUri) == 0,
                "media image cleanup failed: deleted=" + imageDeleted + " uri=" + imageUri);

        byte[] mp4 = new byte[] {0, 0, 0, 24, 102, 116, 121, 112, 109, 112, 52, 50};
        File videoSource = new File(activity.getCacheDir(), "pymobile-video-" + stamp + ".mp4");
        try (FileOutputStream output = new FileOutputStream(videoSource)) {
            output.write(mp4);
        }
        Uri videoUri = PymobileMedia.saveVideo(activity, videoSource, "pymobile-" + stamp + ".mp4", "PymobileTest");
        check(videoUri != null && "content".equals(videoUri.getScheme()), "media video uri missing");
        byte[] videoRead = readAll(activity.getContentResolver().openInputStream(videoUri));
        check(Arrays.equals(videoRead, mp4), "media video content mismatch");
        int videoDeleted = activity.getContentResolver().delete(videoUri, null, null);
        log("media video uri=" + videoUri + " deleted=" + videoDeleted);
        check(countRows(activity, videoUri) == 0,
                "media video cleanup failed: deleted=" + videoDeleted + " uri=" + videoUri);
        imageSource.delete();
        videoSource.delete();

        // PymobilePermissions: already-granted permission invokes the callback synchronously.
        check(PymobilePermissions.has(activity, Manifest.permission.INTERNET), "INTERNET should be granted");
        AtomicBoolean permissionCallback = new AtomicBoolean(false);
        AtomicReference<String> permissionResult = new AtomicReference<>("");
        PymobilePermissions.request(
                activity,
                Manifest.permission.INTERNET,
                9901,
                (permission, granted, permanentlyDenied) -> {
                    permissionResult.set(permission + ":" + granted + ":" + permanentlyDenied);
                    permissionCallback.set(true);
                });
        check(permissionCallback.get(), "permission callback was not invoked");
        check((Manifest.permission.INTERNET + ":true:false").equals(permissionResult.get()),
                "permission callback result mismatch: " + permissionResult.get());
        check(!PymobilePermissions.handleResult(activity, 9901, new String[0], new int[0]),
                "no pending permission request should remain");

        // PymobileForegroundService: start, cancel listener, stop.
        CountDownLatch cancelLatch = new CountDownLatch(1);
        AtomicReference<String> cancelledJob = new AtomicReference<>("");
        PymobileForegroundService.setCancelListener(jobId -> {
            cancelledJob.set(jobId);
            cancelLatch.countDown();
        });
        check(PymobileForegroundService.start(activity, "job-extras", "Pymobile test", "Running"),
                "foreground service start rejected");
        long deadline = System.currentTimeMillis() + 5000;
        while (!PymobileForegroundService.isRunning() && System.currentTimeMillis() < deadline) {
            Thread.sleep(50);
        }
        check(PymobileForegroundService.isRunning(), "foreground service did not start");
        check(PymobileForegroundService.update(activity, "job-extras", "Pymobile test", "Updated"),
                "foreground service update rejected");
        check(PymobileForegroundService.cancel(activity, "job-extras"), "foreground service cancel rejected");
        check(cancelLatch.await(5, TimeUnit.SECONDS), "cancel listener was not called");
        check("job-extras".equals(cancelledJob.get()), "cancel listener job id mismatch");
        deadline = System.currentTimeMillis() + 5000;
        while (PymobileForegroundService.isRunning() && System.currentTimeMillis() < deadline) {
            Thread.sleep(50);
        }
        check(!PymobileForegroundService.isRunning(), "foreground service did not stop after cancel");
        PymobileForegroundService.stop(activity);
        shared.delete();
        return "files=ok, media=image+video, permissions=ok, service=started+cancelled";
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
                int port = HelloCore.start(getApplicationContext(), dataDir, token);
                log("core started on port " + port);
                String base = "http://127.0.0.1:" + port;
                log("version=" + HelloCore.version());
                detail += "health=" + http("GET", base + "/health", null, null) + "\n";
                detail += "no-token=" + http("GET", base + "/api/v1/greetings", null, null) + "\n";
                detail += "create=" + http("POST", base + "/api/v1/greetings", token,
                        "{\"name\":\"Android\"}") + "\n";
                String list = http("GET", base + "/api/v1/greetings", token, null);
                detail += "list=" + list + "\n";
                log("health -> " + detail);
                HelloCore.stop();
                log("core stopped");

                String typedDetail;
                try {
                    typedDetail = verifyTyped(getApplicationContext(), dataDir);
                    log("PYMOBILE_TYPED_RESULT: PASS " + typedDetail);
                } catch (Throwable error) {
                    log("PYMOBILE_TYPED_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "typed=" + typedDetail + "\n";
                String extrasDetail;
                try {
                    extrasDetail = verifyExtras(MainActivity.this, dataDir);
                    log("PYMOBILE_EXTRAS_RESULT: PASS " + extrasDetail);
                } catch (Throwable error) {
                    log("PYMOBILE_EXTRAS_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "extras=" + extrasDetail + "\n";
                if (list.contains("Hello, Android!")) {
                    result = "PASS";
                }
            } catch (Throwable error) {
                detail = Log.getStackTraceString(error);
            }
            log("PYMOBILE_TEST_RESULT: " + result);
            final String finalResult = result;
            final String finalDetail = detail;
            runOnUiThread(() -> view.setText("PYMOBILE_TEST_RESULT: " + finalResult + "\n" + finalDetail));
        }).start();
    }
}
