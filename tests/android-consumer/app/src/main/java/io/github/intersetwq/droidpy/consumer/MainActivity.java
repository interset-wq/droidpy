package io.github.intersetwq.droidpy.consumer;

import android.Manifest;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.util.Log;
import android.widget.TextView;

import io.github.intersetwq.droidpy.hellocore.DroidpyClipboard;
import io.github.intersetwq.droidpy.hellocore.DroidpyDevice;
import io.github.intersetwq.droidpy.hellocore.DroidpyDocuments;
import io.github.intersetwq.droidpy.hellocore.DroidpyException;
import io.github.intersetwq.droidpy.hellocore.DroidpyFiles;
import io.github.intersetwq.droidpy.hellocore.DroidpyForegroundService;
import io.github.intersetwq.droidpy.hellocore.DroidpyMedia;
import io.github.intersetwq.droidpy.hellocore.DroidpyNotifications;
import io.github.intersetwq.droidpy.hellocore.DroidpyPermissions;
import io.github.intersetwq.droidpy.hellocore.HelloClient;
import io.github.intersetwq.droidpy.hellocore.HelloCore;
import io.github.intersetwq.droidpy.runtime.DroidpyBridge;
import io.github.intersetwq.droidpy.runtime.DroidpyDiagnostics;
import io.github.intersetwq.droidpy.runtime.DroidpyObject;
import io.github.intersetwq.droidpy.runtime.DroidpyPlatform;
import io.github.intersetwq.droidpy.runtime.DroidpyScope;

import org.json.JSONObject;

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
    private static final String TAG = "DroidpyDemo";

    public static final class DocumentCallbackSink {
        final CountDownLatch latch = new CountDownLatch(1);
        volatile String uri;
        volatile String name;
        volatile String error;

        public void onResult(String uri, String name, String error) {
            this.uri = uri;
            this.name = name;
            this.error = error;
            latch.countDown();
        }
    }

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

    private static String verifyProfiling(android.content.Context context) throws Exception {
        HelloClient.initialize(context);
        DroidpyDiagnostics.setProfilingEnabled(false);
        DroidpyDiagnostics.resetProfiling();
        HelloClient.greet("no-profile");
        JSONObject disabled = DroidpyDiagnostics.report().getJSONObject("profiling");
        check(!disabled.getBoolean("enabled"), "profiling should be disabled by default");
        check(disabled.getLong("calls") == 0, "disabled profiling recorded calls");

        DroidpyDiagnostics.setProfilingEnabled(true);
        DroidpyDiagnostics.resetProfiling();
        HelloClient.greet("profile");
        HelloClient.echoBytes(new byte[] {1, 2});
        try {
            HelloClient.failDemo("value");
            throw new AssertionError("fail_demo should throw while profiling");
        } catch (DroidpyException expected) {
            // Expected failure to exercise the profiling error counter.
        }
        JSONObject profiling = DroidpyDiagnostics.report().getJSONObject("profiling");
        check(profiling.getBoolean("enabled"), "profiling should be enabled");
        check(profiling.getLong("calls") == 3,
                "expected 3 profiled calls, got " + profiling.getLong("calls"));
        check(profiling.getLong("errors") == 1,
                "expected 1 profiled error, got " + profiling.getLong("errors"));
        JSONObject entries = profiling.getJSONObject("entries");
        JSONObject greet = entries.getJSONObject("hello_core.api.greet");
        check(greet.getLong("calls") == 1 && greet.getLong("errors") == 0,
                "greet profile mismatch");
        check(greet.getLong("totalNanos") > 0 && greet.getLong("maxNanos") > 0,
                "greet timings missing");
        JSONObject fail = entries.getJSONObject("hello_core.api.fail_demo");
        check(fail.getLong("calls") == 1 && fail.getLong("errors") == 1,
                "fail_demo profile mismatch");
        String formatted = DroidpyDiagnostics.formatReport();
        check(formatted.contains("profiling: enabled=true calls=3 errors=1"),
                "formatReport missing profiling summary: " + formatted);

        DroidpyDiagnostics.resetProfiling();
        JSONObject cleared = DroidpyDiagnostics.profilingReport();
        check(cleared.getLong("calls") == 0 && cleared.getJSONObject("entries").length() == 0,
                "resetProfiling did not clear counters");
        DroidpyDiagnostics.setProfilingEnabled(false);
        HelloClient.greet("after");
        JSONObject after = DroidpyDiagnostics.profilingReport();
        check(!after.getBoolean("enabled") && after.getLong("calls") == 0,
                "profiling recorded calls after disable");
        return "calls=3 errors=1 entries=2";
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
        } catch (DroidpyException error) {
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
        } catch (DroidpyException error) {
            check("TypeError".equals(error.getPythonType()),
                    "expected TypeError, got " + error.getPythonType());
        }
        try {
            HelloClient.greet("  ");
            throw new AssertionError("empty name should throw");
        } catch (DroidpyException error) {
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
        // DroidpyFiles + DroidpyFileProvider.
        File shared = new File(dataDir, "extras-share.txt");
        byte[] sharedBytes = "hello droidpy files".getBytes(StandardCharsets.UTF_8);
        try (FileOutputStream output = new FileOutputStream(shared)) {
            output.write(sharedBytes);
        }
        Uri uri = DroidpyFiles.uriFor(activity, shared);
        check("content".equals(uri.getScheme()), "file uri scheme mismatch");
        check(DroidpyFiles.authority(activity).endsWith(".droidpy.hellocore.files"),
                "file authority mismatch: " + DroidpyFiles.authority(activity));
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
            DroidpyFiles.uriFor(activity, new File("/system/build.prop"));
        } catch (IllegalArgumentException expected) {
            rejectedOutside = true;
        }
        check(rejectedOutside, "files outside app directories should be rejected");

        // DroidpyMedia: save image and video through MediaStore and clean up.
        byte[] png = Base64.decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
                Base64.DEFAULT);
        String stamp = String.valueOf(System.currentTimeMillis());
        File imageSource = new File(activity.getCacheDir(), "droidpy-image-" + stamp + ".png");
        try (FileOutputStream output = new FileOutputStream(imageSource)) {
            output.write(png);
        }
        Uri imageUri = DroidpyMedia.saveImage(activity, imageSource, "droidpy-" + stamp + ".png", "DroidpyTest");
        check(imageUri != null && "content".equals(imageUri.getScheme()), "media image uri missing");
        byte[] imageRead = readAll(activity.getContentResolver().openInputStream(imageUri));
        check(Arrays.equals(imageRead, png), "media image content mismatch");
        int imageDeleted = activity.getContentResolver().delete(imageUri, null, null);
        log("media image uri=" + imageUri + " deleted=" + imageDeleted);
        check(countRows(activity, imageUri) == 0,
                "media image cleanup failed: deleted=" + imageDeleted + " uri=" + imageUri);

        byte[] mp4 = new byte[] {0, 0, 0, 24, 102, 116, 121, 112, 109, 112, 52, 50};
        File videoSource = new File(activity.getCacheDir(), "droidpy-video-" + stamp + ".mp4");
        try (FileOutputStream output = new FileOutputStream(videoSource)) {
            output.write(mp4);
        }
        Uri videoUri = DroidpyMedia.saveVideo(activity, videoSource, "droidpy-" + stamp + ".mp4", "DroidpyTest");
        check(videoUri != null && "content".equals(videoUri.getScheme()), "media video uri missing");
        byte[] videoRead = readAll(activity.getContentResolver().openInputStream(videoUri));
        check(Arrays.equals(videoRead, mp4), "media video content mismatch");
        int videoDeleted = activity.getContentResolver().delete(videoUri, null, null);
        log("media video uri=" + videoUri + " deleted=" + videoDeleted);
        check(countRows(activity, videoUri) == 0,
                "media video cleanup failed: deleted=" + videoDeleted + " uri=" + videoUri);
        imageSource.delete();
        videoSource.delete();

        // DroidpyPermissions: already-granted permission invokes the callback synchronously.
        check(DroidpyPermissions.has(activity, Manifest.permission.INTERNET), "INTERNET should be granted");
        AtomicBoolean permissionCallback = new AtomicBoolean(false);
        AtomicReference<String> permissionResult = new AtomicReference<>("");
        DroidpyPermissions.request(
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
        check(!DroidpyPermissions.handleResult(activity, 9901, new String[0], new int[0]),
                "no pending permission request should remain");

        // DroidpyForegroundService: notification visibility helper, start,
        // cancel listener, timeout listener registration, stop.
        NotificationManager notificationManager = (NotificationManager) activity.getSystemService(
                Context.NOTIFICATION_SERVICE);
        boolean notificationPermission = Build.VERSION.SDK_INT < 33
                || DroidpyPermissions.has(activity, Manifest.permission.POST_NOTIFICATIONS);
        boolean expectedNotificationsAllowed = notificationPermission
                && notificationManager != null
                && notificationManager.areNotificationsEnabled();
        check(DroidpyForegroundService.notificationsAllowed(activity)
                        == expectedNotificationsAllowed,
                "foreground notification visibility mismatch");
        DroidpyForegroundService.setTimeoutListener((jobId, fgsType) -> {});
        DroidpyForegroundService.setTimeoutListener(null);
        CountDownLatch cancelLatch = new CountDownLatch(1);
        AtomicReference<String> cancelledJob = new AtomicReference<>("");
        DroidpyForegroundService.setCancelListener(jobId -> {
            cancelledJob.set(jobId);
            cancelLatch.countDown();
        });
        check(DroidpyForegroundService.start(activity, "job-extras", "Droidpy test", "Running"),
                "foreground service start rejected");
        long deadline = System.currentTimeMillis() + 5000;
        while (!DroidpyForegroundService.isRunning() && System.currentTimeMillis() < deadline) {
            Thread.sleep(50);
        }
        check(DroidpyForegroundService.isRunning(), "foreground service did not start");
        check(DroidpyForegroundService.update(activity, "job-extras", "Droidpy test", "Updated"),
                "foreground service update rejected");
        check(DroidpyForegroundService.cancel(activity, "job-extras"), "foreground service cancel rejected");
        check(cancelLatch.await(5, TimeUnit.SECONDS), "cancel listener was not called");
        check("job-extras".equals(cancelledJob.get()), "cancel listener job id mismatch");
        deadline = System.currentTimeMillis() + 5000;
        while (DroidpyForegroundService.isRunning() && System.currentTimeMillis() < deadline) {
            Thread.sleep(50);
        }
        check(!DroidpyForegroundService.isRunning(), "foreground service did not stop after cancel");
        DroidpyForegroundService.stop(activity);
        shared.delete();
        return "files=ok, media=image+video, permissions=ok, service=started+cancelled";
    }

    private static void writeBytes(File file, byte[] data) throws Exception {
        try (FileOutputStream output = new FileOutputStream(file)) {
            output.write(data);
        }
    }

    private static Uri insertDownload(Activity activity, String name) {
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        values.put(MediaStore.MediaColumns.MIME_TYPE, "text/plain");
        values.put(
                MediaStore.MediaColumns.RELATIVE_PATH,
                Environment.DIRECTORY_DOWNLOADS + "/DroidpyTest");
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri uri = activity.getContentResolver()
                .insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        check(uri != null, "downloads insert failed");
        return uri;
    }

    private static void finishDownload(Activity activity, Uri uri) {
        ContentValues done = new ContentValues();
        done.put(MediaStore.MediaColumns.IS_PENDING, 0);
        activity.getContentResolver().update(uri, done, null, null);
    }

    private static String validNetworkType(String value) {
        check(
                Arrays.asList(
                        "wifi", "cellular", "ethernet", "vpn", "bluetooth", "other", "none",
                        "unknown").contains(value),
                "network type mismatch: " + value);
        return value;
    }

    private static String verifyPlatform(Activity activity, String dataDir) throws Exception {
        long focusDeadline = System.currentTimeMillis() + 5000;
        while (!activity.hasWindowFocus() && System.currentTimeMillis() < focusDeadline) {
            Thread.sleep(50);
        }
        final String clipPy = "droidpy python clip \uD83D\uDE80 " + randomToken();
        final String clipExtra = "droidpy extra clip " + randomToken();
        final byte[] copyBytes =
                "droidpy platform stream copy".getBytes(StandardCharsets.UTF_8);
        File source = new File(activity.getFilesDir(), "platform-source.txt");
        writeBytes(source, copyBytes);

        String netType;
        int battery;
        boolean charging;
        String appVersion;
        long appVersionCode;
        String model;
        String pyUri;
        boolean pyPickerCancelled = false;
        boolean extraPickerCancelled = false;

        try (DroidpyScope scope = DroidpyScope.open()) {
            DroidpyObject mod = DroidpyBridge.module("droidpy_android");
            check(
                    activity.getPackageName().equals(
                            mod.callAttr("package_name").toString()),
                    "python package mismatch");
            check(
                    activity.getFilesDir().getAbsolutePath().equals(
                            mod.callAttr("files_dir").toString()),
                    "python files_dir mismatch");
            check(
                    activity.getCacheDir().getAbsolutePath().equals(
                            mod.callAttr("cache_dir").toString()),
                    "python cache_dir mismatch");
            check(mod.callAttr("sdk_int").toLong() == Build.VERSION.SDK_INT,
                    "python sdk_int mismatch");
            netType = validNetworkType(mod.callAttr("network_type").toString());
            battery = (int) mod.callAttr("battery_level").toLong();
            check(battery >= -1 && battery <= 100,
                    "python battery level out of range: " + battery);
            charging = mod.callAttr("is_charging").toBoolean();
            appVersion = mod.callAttr("app_version").toString();
            appVersionCode = mod.callAttr("app_version_code").toLong();
            model = mod.callAttr("device_model").toString();
            check("1.0".equals(appVersion), "python app version mismatch: " + appVersion);
            check(appVersionCode == 1L, "python app version code mismatch: " + appVersionCode);
            check(!model.isEmpty(), "python device model missing");

            check(mod.callAttr("set_clipboard", clipPy).toBoolean(),
                    "python clipboard write failed");
            check(clipPy.equals(mod.callAttr("get_clipboard").toString()),
                    "python clipboard read mismatch");

            if (Build.VERSION.SDK_INT >= 26) {
                check(
                        mod.callAttr(
                                        "create_notification_channel",
                                        "droidpy_consumer_py",
                                        "Consumer Py",
                                        "default")
                                .toBoolean(),
                        "python channel create failed");
                check(
                        mod.callAttr("notification_channel_exists", "droidpy_consumer_py")
                                .toBoolean(),
                        "python channel missing");
            } else {
                check(
                        !mod.callAttr(
                                        "create_notification_channel",
                                        "droidpy_consumer_py",
                                        "Consumer Py",
                                        "default")
                                .toBoolean(),
                        "channel API should be unavailable");
            }
            mod.callAttr(
                    "notify", "Droidpy platform", "Python notification", "droidpy_consumer_py",
                    4242L);
            mod.callAttr("cancel_notification", 4242L);
            mod.callAttr("notify", "Droidpy platform", "Legacy notification");
            mod.callAttr("cancel_notification");

            File pyDest = new File(activity.getFilesDir(), "platform-python-copy.txt");
            if (pyDest.exists()) {
                pyDest.delete();
            }
            pyUri = mod.callAttr("content_uri", source.getAbsolutePath()).toString();
            long pyCopied = mod.callAttr(
                    "copy_content_to_file", pyUri, pyDest.getAbsolutePath()).toLong();
            check(pyCopied == copyBytes.length,
                    "python copy_content_to_file size mismatch: " + pyCopied);
            check(
                    Arrays.equals(readAll(new java.io.FileInputStream(pyDest)), copyBytes),
                    "python copy_content_to_file content mismatch");
            boolean rejectedOutside = false;
            try {
                mod.callAttr("copy_content_to_file", pyUri, "/system/build.prop");
            } catch (RuntimeException expected) {
                rejectedOutside = true;
            }
            check(rejectedOutside, "python copy_content_to_file outside path should fail");
            check(!mod.callAttr("persist_uri_permission", pyUri, true, false).toBoolean(),
                    "python persist_uri_permission should fail for private provider");
            check(!mod.callAttr("release_uri_permission", pyUri).toBoolean(),
                    "python release_uri_permission should be false");

            if (Build.VERSION.SDK_INT >= 29) {
                Uri destination = insertDownload(
                        activity, "droidpy-python-" + System.currentTimeMillis() + ".txt");
                try {
                    long written = mod.callAttr(
                            "copy_file_to_content", source.getAbsolutePath(),
                            destination.toString()).toLong();
                    check(written == copyBytes.length,
                            "python copy_file_to_content size mismatch: " + written);
                    finishDownload(activity, destination);
                    byte[] roundTrip = readAll(
                            activity.getContentResolver().openInputStream(destination));
                    check(Arrays.equals(roundTrip, copyBytes),
                            "python copy_file_to_content content mismatch");
                } finally {
                    activity.getContentResolver().delete(destination, null, null);
                }
                check(countRows(activity, destination) == 0,
                        "python download cleanup failed");
            }

            DocumentCallbackSink sink = new DocumentCallbackSink();
            DroidpyObject wrapped = DroidpyBridge.wrapCallback(sink, "onResult");
            mod.callAttr("pick_document", "text/plain", wrapped);
            activity.runOnUiThread(() -> {
                for (int code = 51000; code < 51010; code++) {
                    activity.finishActivity(code);
                }
            });
            if (sink.latch.await(8, TimeUnit.SECONDS)) {
                check("cancelled".equals(sink.error),
                        "python pick_document error mismatch: " + sink.error);
                pyPickerCancelled = true;
            }

            boolean rejectedCreate = false;
            try {
                DocumentCallbackSink dummy = new DocumentCallbackSink();
                DroidpyObject dummyWrapped = DroidpyBridge.wrapCallback(dummy, "onResult");
                mod.callAttr("create_document", " ", "text/plain", dummyWrapped);
            } catch (RuntimeException expected) {
                rejectedCreate = true;
            }
            check(rejectedCreate, "python create_document empty name should fail");
        }

        check(DroidpyDevice.networkType(activity).equals(netType),
                "extra network type mismatch");
        check(DroidpyDevice.batteryLevel(activity) == battery,
                "extra battery level mismatch");
        check(DroidpyDevice.isCharging(activity) == charging,
                "extra charging mismatch");
        check(appVersion.equals(DroidpyDevice.appVersion(activity)),
                "extra app version mismatch");
        check(appVersionCode == DroidpyDevice.appVersionCode(activity),
                "extra app version code mismatch");
        check(model.equals(DroidpyDevice.deviceModel()), "extra device model mismatch");

        check(DroidpyClipboard.copyText(activity, clipExtra), "extra clipboard write failed");
        check(clipExtra.equals(DroidpyClipboard.getText(activity)),
                "extra clipboard read mismatch");

        if (Build.VERSION.SDK_INT >= 26) {
            check(
                    DroidpyNotifications.createChannel(
                            activity, "droidpy_consumer_extra", "Consumer Extra", "high"),
                    "extra channel create failed");
            check(DroidpyNotifications.hasChannel(activity, "droidpy_consumer_extra"),
                    "extra channel missing");
            NotificationManager manager = (NotificationManager) activity.getSystemService(
                    Context.NOTIFICATION_SERVICE);
            check(manager != null
                            && manager.getNotificationChannel("droidpy_consumer_extra") != null,
                    "extra channel not registered");
        }
        DroidpyNotifications.notify(
                activity, "droidpy_consumer_extra", 4243, "Droidpy", "Extra notification");
        DroidpyNotifications.cancel(activity, 4243);

        File extraDest = new File(activity.getFilesDir(), "platform-extra-copy.txt");
        if (extraDest.exists()) {
            extraDest.delete();
        }
        long extraCopied = DroidpyDocuments.copyToFile(activity, Uri.parse(pyUri), extraDest);
        check(extraCopied == copyBytes.length,
                "extra copyToFile size mismatch: " + extraCopied);
        check(Arrays.equals(readAll(new java.io.FileInputStream(extraDest)), copyBytes),
                "extra copyToFile content mismatch");
        check(!DroidpyDocuments.persistPermission(
                        activity, Uri.parse(pyUri), true, false),
                "extra persistPermission should fail for private provider");
        check(!DroidpyDocuments.releasePermission(activity, Uri.parse(pyUri)),
                "extra releasePermission should be false");

        if (Build.VERSION.SDK_INT >= 29) {
            Uri destination = insertDownload(
                    activity, "droidpy-extra-" + System.currentTimeMillis() + ".txt");
            try {
                long written = DroidpyDocuments.copyFromFile(activity, extraDest, destination);
                check(written == copyBytes.length,
                        "extra copyFromFile size mismatch: " + written);
                finishDownload(activity, destination);
                byte[] roundTrip = readAll(
                        activity.getContentResolver().openInputStream(destination));
                check(Arrays.equals(roundTrip, copyBytes),
                        "extra copyFromFile content mismatch");
            } finally {
                activity.getContentResolver().delete(destination, null, null);
            }
            check(countRows(activity, destination) == 0, "extra download cleanup failed");
        }

        CountDownLatch extraPick = new CountDownLatch(1);
        AtomicReference<String> extraError = new AtomicReference<>("");
        check(
                DroidpyDocuments.pickDocument(
                        activity,
                        8801,
                        "text/plain",
                        (uri, name, error) -> {
                            extraError.set(error);
                            extraPick.countDown();
                        }),
                "extra pickDocument start failed");
        activity.runOnUiThread(() -> activity.finishActivity(8801));
        if (extraPick.await(8, TimeUnit.SECONDS)) {
            check("cancelled".equals(extraError.get()),
                    "extra pickDocument error mismatch: " + extraError.get());
            extraPickerCancelled = true;
        }

        check(DroidpyClipboard.shareText(activity, "hello from extras"),
                "extra shareText failed");
        try (DroidpyScope scope = DroidpyScope.open()) {
            DroidpyObject mod = DroidpyBridge.module("droidpy_android");
            check(
                    mod.callAttr(
                                    "share_text", "hello from python", "Droidpy title",
                                    "text/plain")
                            .toBoolean(),
                    "python share_text failed");
        }

        return "metadata=ok clipboard=ok channels=ok copy=ok picker="
                + (pyPickerCancelled ? "py-cancel" : "py-timeout")
                + "+"
                + (extraPickerCancelled ? "extra-cancel" : "extra-timeout");
    }

    private static String verifyHostCallbacks(Activity activity) throws Exception {
        DroidpyPlatform.clearHosts();
        DroidpyPlatform.registerHost("app", (method, args) -> {
            switch (method) {
                case "echo":
                    return args.length > 0 ? args[0] : null;
                case "add":
                    return ((Number) args[0]).longValue() + ((Number) args[1]).longValue();
                case "args_list":
                    return new java.util.ArrayList<>(Arrays.asList(args));
                case "reenter":
                    return HelloClient.greet("Reenter");
                case "fail":
                    throw new IllegalStateException("host boom");
                case "bad":
                    throw new IllegalArgumentException("bad host arg");
                case "bad_result":
                    return new Object();
                default:
                    throw new IllegalArgumentException("unknown app method: " + method);
            }
        });
        DroidpyPlatform.registerHost("ui", (method, args) -> {
            if ("is_main".equals(method)) {
                return android.os.Looper.myLooper() == android.os.Looper.getMainLooper();
            }
            if ("reenter".equals(method)) {
                return HelloClient.greet("UI");
            }
            throw new IllegalArgumentException("unknown ui method: " + method);
        }, true);
        check(DroidpyPlatform.hasHost("app"), "host app not registered");
        check(!DroidpyPlatform.hasHost("missing"), "missing host should be absent");
        check(DroidpyPlatform.hostCount() == 2,
                "host count mismatch: " + DroidpyPlatform.hostCount());
        boolean duplicateRejected = false;
        try {
            DroidpyPlatform.registerHost("app", (method, args) -> null);
        } catch (IllegalArgumentException expected) {
            duplicateRejected = true;
        }
        check(duplicateRejected, "duplicate host registration should fail");

        String[] script = {
            "import droidpy_android as android",
            "assert android.has_host('app') is True",
            "assert android.has_host('missing') is False",
            "assert android.host_count() >= 2",
            "assert android.call_host('app', 'echo', 123) == 123",
            "assert android.call_host('app', 'echo', None) is None",
            "assert android.call_host('app', 'echo', True) is True",
            "assert android.call_host('app', 'echo', 2.5) == 2.5",
            "assert android.call_host('app', 'echo', 'text') == 'text'",
            "assert android.call_host('app', 'echo', b'bytes') == b'bytes'",
            "assert android.call_host('app', 'echo', [1, 2, 3]) == [1, 2, 3]",
            "assert android.call_host('app', 'echo', {'k': 'v'}) == {'k': 'v'}",
            "assert android.call_host('app', 'add', 20, 22) == 42",
            "assert android.call_host('app', 'args_list', 'a', 1, None, True) == ['a', 1, None, True]",
            "assert android.call_host('app', 'reenter') == 'Hello, Reenter!'",
            "assert android.call_host('ui', 'is_main') is True",
            "assert android.call_host('ui', 'reenter') == 'Hello, UI!'",
            "try:",
            "    android.call_host('app', 'fail')",
            "    raise AssertionError('host failure missing')",
            "except RuntimeError as error:",
            "    assert 'host boom' in str(error), str(error)",
            "try:",
            "    android.call_host('app', 'bad')",
            "    raise AssertionError('host value error missing')",
            "except ValueError as error:",
            "    assert 'bad host arg' in str(error), str(error)",
            "try:",
            "    android.call_host('app', 'unknown_method')",
            "    raise AssertionError('unknown method error missing')",
            "except ValueError as error:",
            "    assert 'unknown app method' in str(error), str(error)",
            "try:",
            "    android.call_host('missing', 'echo')",
            "    raise AssertionError('missing host error missing')",
            "except ValueError as error:",
            "    assert 'unknown host callback' in str(error), str(error)",
            "try:",
            "    android.call_host('app', 'bad_result')",
            "    raise AssertionError('bad result error missing')",
            "except TypeError as error:",
            "    assert 'unsupported Java callback result type' in str(error), str(error)",
            "try:",
            "    android.call_host('app', 'echo', object())",
            "    raise AssertionError('bad argument error missing')",
            "except TypeError:",
            "    pass",
            "for index in range(1000):",
            "    assert android.call_host('app', 'echo', index) == index",
            "assert android.call_host('app', 'echo', 'ok') == 'ok'",
        };
        try (DroidpyScope scope = DroidpyScope.open()) {
            DroidpyObject globals = DroidpyBridge.newDict();
            DroidpyBridge.module("builtins").callAttr(
                    "exec", String.join("\n", script), globals);
        }

        int refsBefore = DroidpyBridge.liveCallbackRefCount();
        for (int index = 0; index < 500; index++) {
            try (DroidpyScope scope = DroidpyScope.open()) {
                DroidpyObject wrapped = DroidpyBridge.wrapCallback(
                        new DocumentCallbackSink(), "onResult");
                check(wrapped != null, "wrapped callback missing");
            }
        }
        int refsAfter = DroidpyBridge.liveCallbackRefCount();
        check(refsAfter == refsBefore,
                "callback global reference leak: " + refsBefore + " -> " + refsAfter);

        check(DroidpyPlatform.unregisterHost("app"), "unregister app failed");
        check(!DroidpyPlatform.unregisterHost("app"), "double unregister should be false");
        check(DroidpyPlatform.unregisterHost("ui"), "unregister ui failed");
        check(DroidpyPlatform.hostCount() == 0,
                "host count after unregister: " + DroidpyPlatform.hostCount());
        String[] afterScript = {
            "import droidpy_android as android",
            "assert android.has_host('app') is False",
            "assert android.host_count() == 0",
            "try:",
            "    android.call_host('app', 'echo', 1)",
            "    raise AssertionError('unregistered host still callable')",
            "except ValueError:",
            "    pass",
        };
        try (DroidpyScope scope = DroidpyScope.open()) {
            DroidpyObject globals = DroidpyBridge.newDict();
            DroidpyBridge.module("builtins").callAttr(
                    "exec", String.join("\n", afterScript), globals);
        }
        for (int index = 0; index < 250; index++) {
            DroidpyPlatform.registerHost("churn", (method, args) -> null);
            check(DroidpyPlatform.hasHost("churn"), "churn host missing");
            check(DroidpyPlatform.unregisterHost("churn"), "churn unregister failed");
        }
        DroidpyPlatform.registerHost("one", (method, args) -> null);
        DroidpyPlatform.registerHost("two", (method, args) -> null);
        DroidpyPlatform.clearHosts();
        check(DroidpyPlatform.hostCount() == 0,
                "host registry leaked: " + DroidpyPlatform.hostCount());
        return "types=ok reenter=ok main=ok errors=ok stress=1000 callbackRefs="
                + refsBefore + "->" + refsAfter;
    }

    private static String pyString(String value) {
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'";
    }

    private void runBackgroundStart(String dataDir) {
        try {
            File directory = new File(dataDir);
            new File(directory, "background.json").delete();
            File heartbeat = new File(directory, "background-heartbeat.txt");
            heartbeat.delete();
            HelloClient.initialize(getApplicationContext());
            DroidpyPlatform.setActivity(this);
            DroidpyPlatform.clearHosts();
            DroidpyPlatform.registerHost("background", (method, args) -> {
                log(String.valueOf(args[0]));
                return null;
            });
            String script = String.join("\n",
                    "import droidpy_android as android",
                    "from droidpy_recovery import JobJournal",
                    "journal = JobJournal(" + pyString(dataDir) + ", filename='background.json')",
                    "journal.begin('bg-job', kind='background', "
                            + "payload={'label': 'long job'}, state='running')",
                    "journal.update('bg-job', progress=0.25, stage='working')",
                    "android.call_host('background', 'log', "
                            + "'DROIDPY_BACKGROUND_JOURNAL state=running')");
            try (DroidpyScope scope = DroidpyScope.open()) {
                DroidpyObject globals = DroidpyBridge.newDict();
                DroidpyBridge.module("builtins").callAttr("exec", script, globals);
            }
            check(DroidpyForegroundService.start(
                            getApplicationContext(),
                            "bg-job",
                            "Background job",
                            "Running"),
                    "background foreground service start rejected");
            log("DROIDPY_BACKGROUND_START notifications="
                    + DroidpyForegroundService.notificationsAllowed(
                            getApplicationContext()));
            new Thread(() -> {
                int tick = 0;
                while (true) {
                    try {
                        tick++;
                        byte[] payload = (tick + " " + System.currentTimeMillis())
                                .getBytes(StandardCharsets.UTF_8);
                        writeBytes(heartbeat, payload);
                        DroidpyForegroundService.update(
                                getApplicationContext(),
                                "bg-job",
                                "Background job",
                                "tick " + tick);
                        if (tick % 2 == 0) {
                            log("DROIDPY_BACKGROUND_TICK " + tick);
                        }
                        Thread.sleep(1000);
                    } catch (InterruptedException stop) {
                        break;
                    } catch (Throwable error) {
                        log("DROIDPY_BACKGROUND_RESULT: FAIL "
                                + Log.getStackTraceString(error));
                        break;
                    }
                }
            }, "droidpy-background-demo").start();
        } catch (Throwable error) {
            log("DROIDPY_BACKGROUND_RESULT: FAIL " + Log.getStackTraceString(error));
        }
    }

    private void runBackgroundRecover(String dataDir) {
        try {
            File heartbeat = new File(dataDir, "background-heartbeat.txt");
            check(heartbeat.isFile() && heartbeat.length() > 0,
                    "background heartbeat missing before recovery");
            HelloClient.initialize(getApplicationContext());
            DroidpyPlatform.setActivity(this);
            DroidpyPlatform.clearHosts();
            DroidpyPlatform.registerHost("background", (method, args) -> {
                log(String.valueOf(args[0]));
                return null;
            });
            String script = String.join("\n",
                    "import droidpy_android as android",
                    "from droidpy_recovery import JobJournal",
                    "journal = JobJournal(" + pyString(dataDir) + ", filename='background.json')",
                    "recovered = journal.recover()",
                    "assert len(recovered) == 1, recovered",
                    "job = recovered[0]",
                    "assert job['id'] == 'bg-job', job",
                    "assert job['state'] == 'interrupted', job",
                    "assert job['error'] == 'Interrupted when the app process stopped', job",
                    "assert job['progress'] == 0.25 and job['label'] == 'long job', job",
                    "assert journal.recover() == []",
                    "android.call_host('background', 'log', "
                            + "'DROIDPY_BACKGROUND_RESULT: PASS job=' + job['id'] "
                            + "+ ' state=' + job['state'] "
                            + "+ ' progress=' + str(job['progress']) "
                            + "+ ' error=' + job['error'])");
            try (DroidpyScope scope = DroidpyScope.open()) {
                DroidpyObject globals = DroidpyBridge.newDict();
                DroidpyBridge.module("builtins").callAttr("exec", script, globals);
            }
            check(!DroidpyForegroundService.isRunning(),
                    "foreground service should not be running after force-stop");
        } catch (Throwable error) {
            log("DROIDPY_BACKGROUND_RESULT: FAIL " + Log.getStackTraceString(error));
        }
    }

    private void runBridgeBenchmark() {
        try {
            String token = randomToken();
            String dataDir = getFilesDir().getAbsolutePath() + "/droidpy-demo";
            HelloCore.start(getApplicationContext(), dataDir, token);
            HelloClient.initialize(getApplicationContext());
            for (int index = 0; index < 100; index++) {
                HelloCore.version();
                HelloClient.greet("warmup");
            }
            int iterations = 2000;
            long versionStart = System.nanoTime();
            String version = "";
            for (int index = 0; index < iterations; index++) {
                version = HelloCore.version();
            }
            long versionNs = System.nanoTime() - versionStart;
            long greetStart = System.nanoTime();
            String greeting = "";
            for (int index = 0; index < iterations; index++) {
                greeting = HelloClient.greet("bench");
            }
            long greetNs = System.nanoTime() - greetStart;
            check("0.1.0".equals(version), "unexpected version: " + version);
            check("Hello, bench!".equals(greeting), "unexpected greeting: " + greeting);
            log("DROIDPY_BRIDGE_BENCH: PASS iterations=" + iterations
                    + " version_total_ms=" + (versionNs / 1_000_000L)
                    + " version_us_per_call=" + (versionNs / (1_000L * iterations))
                    + " greet_total_ms=" + (greetNs / 1_000_000L)
                    + " greet_us_per_call=" + (greetNs / (1_000L * iterations)));
        } catch (Throwable error) {
            log("DROIDPY_BRIDGE_BENCH: FAIL " + Log.getStackTraceString(error));
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (!DroidpyPlatform.handleActivityResult(this, requestCode, resultCode, data)) {
            DroidpyDocuments.handleActivityResult(this, requestCode, resultCode, data);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        DroidpyPlatform.setActivity(this);
        final TextView view = new TextView(this);
        view.setText("Starting droidpy demo...");
        setContentView(view);
        final String backgroundMode = getIntent() == null
                ? null
                : getIntent().getStringExtra("background");
        final String benchmarkMode = getIntent() == null
                ? null
                : getIntent().getStringExtra("benchmark");

        new Thread(() -> {
            if (benchmarkMode != null) {
                runBridgeBenchmark();
                return;
            }
            if (backgroundMode != null) {
                String dataDir = getFilesDir().getAbsolutePath() + "/droidpy-demo";
                if ("start".equals(backgroundMode)) {
                    runBackgroundStart(dataDir);
                } else if ("recover".equals(backgroundMode)) {
                    runBackgroundRecover(dataDir);
                } else {
                    log("DROIDPY_BACKGROUND_RESULT: FAIL unknown mode " + backgroundMode);
                }
                return;
            }
            String result = "FAIL";
            String detail = "";
            try {
                String token = randomToken();
                String dataDir = getFilesDir().getAbsolutePath() + "/droidpy-demo";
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
                    log("DROIDPY_TYPED_RESULT: PASS " + typedDetail);
                } catch (Throwable error) {
                    log("DROIDPY_TYPED_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "typed=" + typedDetail + "\n";
                String extrasDetail;
                try {
                    extrasDetail = verifyExtras(MainActivity.this, dataDir);
                    log("DROIDPY_EXTRAS_RESULT: PASS " + extrasDetail);
                } catch (Throwable error) {
                    log("DROIDPY_EXTRAS_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "extras=" + extrasDetail + "\n";
                String platformDetail;
                try {
                    platformDetail = verifyPlatform(MainActivity.this, dataDir);
                    log("DROIDPY_PLATFORM_RESULT: PASS " + platformDetail);
                } catch (Throwable error) {
                    log("DROIDPY_PLATFORM_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "platform=" + platformDetail + "\n";
                String hostDetail;
                try {
                    hostDetail = verifyHostCallbacks(MainActivity.this);
                    log("DROIDPY_HOST_RESULT: PASS " + hostDetail);
                } catch (Throwable error) {
                    log("DROIDPY_HOST_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "host=" + hostDetail + "\n";
                String profileDetail;
                try {
                    profileDetail = verifyProfiling(getApplicationContext());
                    log("DROIDPY_PROFILE_RESULT: PASS " + profileDetail);
                } catch (Throwable error) {
                    log("DROIDPY_PROFILE_RESULT: FAIL " + Log.getStackTraceString(error));
                    throw error;
                }
                detail += "profile=" + profileDetail + "\n";
                if (list.contains("Hello, Android!")) {
                    result = "PASS";
                }
            } catch (Throwable error) {
                detail = Log.getStackTraceString(error);
            }
            log("DROIDPY_TEST_RESULT: " + result);
            final String finalResult = result;
            final String finalDetail = detail;
            runOnUiThread(() -> view.setText("DROIDPY_TEST_RESULT: " + finalResult + "\n" + finalDetail));
        }).start();
    }
}
