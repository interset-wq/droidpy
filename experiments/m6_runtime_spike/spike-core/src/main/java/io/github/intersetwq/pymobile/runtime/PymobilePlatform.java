package io.github.intersetwq.pymobile.runtime;

import android.Manifest;
import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.MediaScannerConnection;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Log;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.HashMap;
import java.util.Map;

/** Curated Android platform API exposed to Python through pymobile_android. */
public final class PymobilePlatform {
    private static final String TAG = "PymobilePlatform";
    public static final String CHANNEL_ID = "pymobile_platform";
    public static final int NOTIFICATION_ID = 0x50594d;
    private static final int PERMISSION_REQUEST_BASE = 51000;
    private static final int PERMISSION_REQUEST_LIMIT = 60000;

    public interface PermissionCallback {
        void onResult(String permission, boolean granted, boolean permanentlyDenied);
    }

    private static final class PendingPermission {
        final String permission;
        final PermissionCallback callback;

        PendingPermission(String permission, PermissionCallback callback) {
            this.permission = permission;
            this.callback = callback;
        }
    }

    private static volatile Context applicationContext;
    private static volatile Activity activity;
    private static final Map<Integer, PendingPermission> PENDING = new HashMap<>();
    private static int nextRequestCode = PERMISSION_REQUEST_BASE;

    private PymobilePlatform() {}

    public static void initialize(Context context) {
        if (context == null) {
            throw new IllegalArgumentException("context is required");
        }
        Context application = context.getApplicationContext();
        applicationContext = application != null ? application : context;
        if (context instanceof Activity) {
            activity = (Activity) context;
        }
        nativeRegister();
    }

    public static void setActivity(Activity current) {
        activity = current;
    }

    private static Context requireContext() {
        Context context = applicationContext;
        if (context == null) {
            throw new IllegalStateException("PymobilePlatform is not initialized");
        }
        return context;
    }

    public static String packageName() {
        return requireContext().getPackageName();
    }

    public static String filesDir() {
        return requireContext().getFilesDir().getAbsolutePath();
    }

    public static String cacheDir() {
        return requireContext().getCacheDir().getAbsolutePath();
    }

    public static int sdkInt() {
        return Build.VERSION.SDK_INT;
    }

    public static boolean isNetworkConnected() {
        Context context = requireContext();
        if (context.checkSelfPermission(Manifest.permission.ACCESS_NETWORK_STATE)
                != PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        ConnectivityManager manager =
                (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
        if (manager == null) {
            return false;
        }
        Network network = manager.getActiveNetwork();
        if (network == null) {
            return false;
        }
        NetworkCapabilities capabilities = manager.getNetworkCapabilities(network);
        return capabilities != null
                && capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
    }

    public static boolean notificationsEnabled() {
        ensureChannel();
        NotificationManager manager = notificationManager();
        return manager != null && manager.areNotificationsEnabled();
    }

    public static boolean notify(String title, String text) {
        NotificationManager manager = notificationManager();
        if (manager == null) {
            return false;
        }
        ensureChannel();
        try {
            Notification.Builder builder = baseNotificationBuilder(title, text)
                    .setAutoCancel(true);
            manager.notify(NOTIFICATION_ID, builder.build());
            return manager.areNotificationsEnabled();
        } catch (RuntimeException error) {
            Log.w(TAG, "notification failed", error);
            return false;
        }
    }

    public static void cancelNotification() {
        NotificationManager manager = notificationManager();
        if (manager != null) {
            manager.cancel(NOTIFICATION_ID);
        }
    }

    private static NotificationManager notificationManager() {
        return (NotificationManager) requireContext().getSystemService(Context.NOTIFICATION_SERVICE);
    }

    private static void ensureChannel() {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager = notificationManager();
        if (manager == null || manager.getNotificationChannel(CHANNEL_ID) != null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID, "Pymobile", NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Platform notifications");
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    private static Notification.Builder baseNotificationBuilder(String title, String text) {
        Context context = requireContext();
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(context, CHANNEL_ID)
                : new Notification.Builder(context);
        builder.setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle(title == null ? "" : title)
                .setContentText(text == null ? "" : text)
                .setOnlyAlertOnce(true);
        Intent openIntent = context.getPackageManager().getLaunchIntentForPackage(
                context.getPackageName());
        if (openIntent != null) {
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) {
                flags |= PendingIntent.FLAG_IMMUTABLE;
            }
            builder.setContentIntent(
                    PendingIntent.getActivity(context, NOTIFICATION_ID, openIntent, flags));
        }
        return builder;
    }

    public static boolean hasPermission(String permission) {
        Context context = requireContext();
        return context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    public static boolean requestPermission(String permission, long token) {
        return requestPermission(permission, allocateRequestCode(), (resultPermission, granted,
                permanentlyDenied) -> nativePermissionResult(
                        token, resultPermission, granted, permanentlyDenied));
    }

    private static int allocateRequestCode() {
        synchronized (PENDING) {
            int code = nextRequestCode++;
            if (nextRequestCode >= PERMISSION_REQUEST_LIMIT) {
                nextRequestCode = PERMISSION_REQUEST_BASE;
            }
            return code;
        }
    }

    public static boolean requestPermission(
            String permission, int requestCode, PermissionCallback callback) {
        if (permission == null || permission.isEmpty() || callback == null) {
            throw new IllegalArgumentException("permission and callback are required");
        }
        Context context = requireContext();
        if (hasPermission(permission, context)) {
            callback.onResult(permission, true, false);
            return true;
        }
        final Activity current = activity;
        if (current == null) {
            throw new IllegalStateException(
                    "No foreground activity; call PymobilePlatform.setActivity(activity)");
        }
        synchronized (PENDING) {
            if (PENDING.containsKey(requestCode)) {
                throw new IllegalStateException(
                        "permission request code already pending: " + requestCode);
            }
            PENDING.put(requestCode, new PendingPermission(permission, callback));
        }
        current.runOnUiThread(() -> {
            try {
                current.requestPermissions(new String[] {permission}, requestCode);
            } catch (RuntimeException error) {
                PendingPermission pending;
                synchronized (PENDING) {
                    pending = PENDING.remove(requestCode);
                }
                if (pending != null) {
                    pending.callback.onResult(pending.permission, false, false);
                }
            }
        });
        return true;
    }

    private static boolean hasPermission(String permission, Context context) {
        return context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED;
    }

    public static boolean handlePermissionResult(
            Activity sourceActivity, int requestCode, String[] permissions, int[] grantResults) {
        PendingPermission pending;
        synchronized (PENDING) {
            pending = PENDING.remove(requestCode);
        }
        if (pending == null) {
            return false;
        }
        boolean granted = grantResults != null
                && grantResults.length > 0
                && grantResults[0] == PackageManager.PERMISSION_GRANTED;
        boolean permanentlyDenied = false;
        if (!granted && sourceActivity != null) {
            permanentlyDenied =
                    !sourceActivity.shouldShowRequestPermissionRationale(pending.permission);
        }
        pending.callback.onResult(pending.permission, granted, permanentlyDenied);
        return true;
    }

    public static boolean startForeground(String jobId, String title, String text) {
        return PymobilePlatformService.start(requireContext(), jobId, title, text);
    }

    public static boolean updateForeground(String jobId, String title, String text) {
        return PymobilePlatformService.update(requireContext(), jobId, title, text);
    }

    public static void stopForeground() {
        PymobilePlatformService.stop(requireContext());
    }

    public static boolean isForegroundRunning() {
        return PymobilePlatformService.isRunning();
    }

    public static boolean cancelForeground() {
        return PymobilePlatformService.cancel(requireContext());
    }

    public static void setCancelListener(long token) {
        if (token == 0) {
            PymobilePlatformService.setCancelListener(null);
        } else {
            PymobilePlatformService.setCancelListener(
                    jobId -> nativeForegroundCancel(token, jobId));
        }
    }

    public static String authority() {
        return requireContext().getPackageName() + ".pymobile.runtime.files";
    }

    public static String contentUri(String path) {
        Context context = requireContext();
        File canonical = resolveSharedFile(path);
        try {
            File filesDir = context.getFilesDir().getCanonicalFile();
            File cacheDir = context.getCacheDir().getCanonicalFile();
            String prefix;
            String relative;
            if (isUnder(canonical, filesDir)) {
                prefix = "f";
                relative = canonical.getPath().substring(filesDir.getPath().length());
            } else if (isUnder(canonical, cacheDir)) {
                prefix = "c";
                relative = canonical.getPath().substring(cacheDir.getPath().length());
            } else {
                throw new IllegalArgumentException(
                        "File is outside the app filesDir/cacheDir: " + canonical);
            }
            Uri.Builder builder = new Uri.Builder()
                    .scheme("content")
                    .authority(authority())
                    .appendPath(prefix);
            for (String part : relative.split(File.separator)) {
                if (!part.isEmpty()) {
                    builder.appendPath(part);
                }
            }
            return builder.build().toString();
        } catch (IOException error) {
            throw new IllegalArgumentException("Cannot resolve file: " + path, error);
        }
    }

    public static boolean openFile(String path, String mime) {
        Context context = requireContext();
        File file = resolveSharedFile(path);
        Uri uri = Uri.parse(contentUri(path));
        String type = mime == null || mime.trim().isEmpty() ? "*/*" : mime;
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setDataAndType(uri, type);
        intent.setClipData(ClipData.newRawUri(file.getName(), uri));
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (!(context instanceof Activity)) {
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        }
        try {
            context.startActivity(intent);
            return true;
        } catch (ActivityNotFoundException error) {
            return false;
        }
    }

    public static boolean shareFile(String path, String mime, String title) {
        Context context = requireContext();
        File file = resolveSharedFile(path);
        Uri uri = Uri.parse(contentUri(path));
        String type = mime == null || mime.trim().isEmpty() ? "*/*" : mime;
        Intent send = new Intent(Intent.ACTION_SEND);
        send.setType(type);
        send.putExtra(Intent.EXTRA_STREAM, uri);
        send.setClipData(ClipData.newRawUri(file.getName(), uri));
        send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (title != null && !title.trim().isEmpty()) {
            send.putExtra(Intent.EXTRA_SUBJECT, title);
        }
        Intent chooser = Intent.createChooser(send, "Share " + file.getName());
        if (!(context instanceof Activity)) {
            chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        }
        try {
            context.startActivity(chooser);
            return true;
        } catch (ActivityNotFoundException error) {
            return false;
        }
    }

    private static File resolveSharedFile(String path) {
        Context context = requireContext();
        if (path == null || path.isEmpty()) {
            throw new IllegalArgumentException("path is required");
        }
        try {
            File canonical = new File(path).getCanonicalFile();
            if (!canonical.isFile()) {
                throw new IllegalArgumentException("File is not available: " + path);
            }
            File filesDir = context.getFilesDir().getCanonicalFile();
            File cacheDir = context.getCacheDir().getCanonicalFile();
            if (!isUnder(canonical, filesDir) && !isUnder(canonical, cacheDir)) {
                throw new IllegalArgumentException(
                        "File is outside the app filesDir/cacheDir: " + canonical);
            }
            return canonical;
        } catch (IOException error) {
            throw new IllegalArgumentException("Cannot resolve file: " + path, error);
        }
    }

    private static boolean isUnder(File file, File root) {
        return file.getPath().startsWith(root.getPath() + File.separator);
    }

    public static String saveToGallery(
            String path, String displayName, String mimeType, String album) throws IOException {
        Context context = requireContext();
        File source = resolveSharedFile(path);
        String name = displayName == null || displayName.trim().isEmpty()
                ? source.getName()
                : displayName.trim();
        String mime = mimeType == null || mimeType.trim().isEmpty()
                ? guessMime(name, source, "application/octet-stream")
                : mimeType.trim();
        boolean video = mime.startsWith("video/");
        String safeAlbum = sanitizeAlbum(album);
        if (Build.VERSION.SDK_INT >= 29) {
            return saveScoped(context, source, name, mime, safeAlbum, video).toString();
        }
        return saveLegacy(context, source, name, mime, safeAlbum, video).toString();
    }

    private static Uri saveScoped(
            Context context, File source, String name, String mime, String album, boolean video)
            throws IOException {
        ContentResolver resolver = context.getContentResolver();
        Uri collection = video
                ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                : MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
        values.put(
                MediaStore.MediaColumns.RELATIVE_PATH,
                (video ? Environment.DIRECTORY_MOVIES : Environment.DIRECTORY_PICTURES)
                        + "/" + album);
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri uri = resolver.insert(collection, values);
        if (uri == null) {
            throw new IOException("MediaStore insert failed");
        }
        try {
            try (InputStream input = new FileInputStream(source);
                    OutputStream output = resolver.openOutputStream(uri)) {
                if (output == null) {
                    throw new IOException("MediaStore output stream is unavailable");
                }
                copy(input, output);
            }
            ContentValues done = new ContentValues();
            done.put(MediaStore.MediaColumns.IS_PENDING, 0);
            resolver.update(uri, done, null, null);
            return uri;
        } catch (IOException | RuntimeException error) {
            try {
                resolver.delete(uri, null, null);
            } catch (RuntimeException ignored) {
                // Best-effort cleanup of a failed pending insert.
            }
            throw error;
        }
    }

    @SuppressWarnings("deprecation")
    private static Uri saveLegacy(
            Context context, File source, String name, String mime, String album, boolean video)
            throws IOException {
        File directory = new File(
                Environment.getExternalStoragePublicDirectory(
                        video ? Environment.DIRECTORY_MOVIES : Environment.DIRECTORY_PICTURES),
                album);
        if (!directory.isDirectory() && !directory.mkdirs()) {
            throw new IOException("cannot create public directory: " + directory);
        }
        File destination = uniqueFile(directory, name);
        try (InputStream input = new FileInputStream(source);
                OutputStream output = new FileOutputStream(destination)) {
            copy(input, output);
        }
        MediaScannerConnection.scanFile(
                context, new String[] {destination.getAbsolutePath()}, new String[] {mime}, null);
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, destination.getName());
        values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
        values.put(MediaStore.MediaColumns.DATA, destination.getAbsolutePath());
        Uri collection = video
                ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                : MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
        try {
            Uri uri = context.getContentResolver().insert(collection, values);
            if (uri != null) {
                return uri;
            }
        } catch (RuntimeException ignored) {
            // Fall back to a file URI after the scanner has indexed the file.
        }
        return Uri.fromFile(destination);
    }

    private static File uniqueFile(File directory, String name) {
        File candidate = new File(directory, name);
        if (!candidate.exists()) {
            return candidate;
        }
        String stem = name;
        String extension = "";
        int dot = name.lastIndexOf('.');
        if (dot > 0) {
            stem = name.substring(0, dot);
            extension = name.substring(dot);
        }
        for (int index = 1; index < 1000; index++) {
            candidate = new File(directory, stem + " (" + index + ")" + extension);
            if (!candidate.exists()) {
                return candidate;
            }
        }
        return new File(directory, System.currentTimeMillis() + "-" + name);
    }

    private static String sanitizeAlbum(String album) {
        String value = album == null ? "" : album.trim();
        value = value.replace('/', '_').replace('\\', '_');
        if (value.isEmpty() || ".".equals(value) || "..".equals(value)) {
            return "Pymobile";
        }
        return value;
    }

    private static String guessMime(String displayName, File source, String fallback) {
        String name = displayName != null && !displayName.isEmpty()
                ? displayName
                : source.getName();
        int dot = name.lastIndexOf('.');
        if (dot > 0 && dot < name.length() - 1) {
            String mime = MimeTypeMap.getSingleton()
                    .getMimeTypeFromExtension(name.substring(dot + 1).toLowerCase());
            if (mime != null) {
                return mime;
            }
        }
        return fallback;
    }

    private static void copy(InputStream input, OutputStream output) throws IOException {
        byte[] buffer = new byte[16 * 1024];
        int read;
        while ((read = input.read(buffer)) >= 0) {
            output.write(buffer, 0, read);
        }
        output.flush();
    }

    private static native void nativeRegister();

    private static native void nativePermissionResult(
            long token, String permission, boolean granted, boolean permanentlyDenied);

    private static native void nativeForegroundCancel(long token, String jobId);
}
