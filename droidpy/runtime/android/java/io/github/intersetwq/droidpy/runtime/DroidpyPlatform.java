package io.github.intersetwq.droidpy.runtime;

import android.Manifest;
import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.UriPermission;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.media.MediaScannerConnection;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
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
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Curated Android platform API exposed to Python through droidpy_android. */
public final class DroidpyPlatform {
    private static final String TAG = "DroidpyPlatform";
    public static final String CHANNEL_ID = "droidpy_platform";
    public static final int NOTIFICATION_ID = 0x50594d;
    private static final int PERMISSION_REQUEST_BASE = 51000;
    private static final int PERMISSION_REQUEST_LIMIT = 60000;

    public interface PermissionCallback {
        void onResult(String permission, boolean granted, boolean permanentlyDenied);
    }

    public interface DocumentCallback {
        void onResult(String uri, String name, String error);
    }

    /** Explicit host callback invoked from Python through droidpy_android.call_host. */
    public interface HostCallback {
        Object call(String method, Object[] args);
    }

    private static final class HostEntry {
        final HostCallback callback;
        final boolean mainThread;

        HostEntry(HostCallback callback, boolean mainThread) {
            this.callback = callback;
            this.mainThread = mainThread;
        }
    }

    private static final class PendingPermission {
        final String permission;
        final PermissionCallback callback;

        PendingPermission(String permission, PermissionCallback callback) {
            this.permission = permission;
            this.callback = callback;
        }
    }

    private static final class PendingDocument {
        final DocumentCallback callback;

        PendingDocument(DocumentCallback callback) {
            this.callback = callback;
        }
    }

    private static volatile Context applicationContext;
    private static volatile Activity activity;
    private static final Map<Integer, PendingPermission> PENDING = new HashMap<>();
    private static final Map<Integer, PendingDocument> PENDING_DOCUMENTS = new HashMap<>();
    private static final Map<String, HostEntry> HOSTS = new HashMap<>();
    private static final long HOST_MAIN_TIMEOUT_SECONDS = 30;
    private static Handler mainHandler;
    private static int nextRequestCode = PERMISSION_REQUEST_BASE;

    private DroidpyPlatform() {}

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

    /** Register an explicit host callback that Python can invoke by name. */
    public static void registerHost(String name, HostCallback callback) {
        registerHost(name, callback, false);
    }

    /** Register an explicit host callback, optionally dispatched on the main thread. */
    public static void registerHost(String name, HostCallback callback, boolean mainThread) {
        String key = normalizeHostName(name);
        if (callback == null) {
            throw new IllegalArgumentException("callback is required");
        }
        synchronized (HOSTS) {
            if (HOSTS.containsKey(key)) {
                throw new IllegalArgumentException("host callback already registered: " + key);
            }
            HOSTS.put(key, new HostEntry(callback, mainThread));
        }
    }

    /** Remove a registered host callback and release the strong reference. */
    public static boolean unregisterHost(String name) {
        String key = name == null ? "" : name.trim();
        if (key.isEmpty()) {
            return false;
        }
        synchronized (HOSTS) {
            return HOSTS.remove(key) != null;
        }
    }

    public static boolean hasHost(String name) {
        String key = name == null ? "" : name.trim();
        if (key.isEmpty()) {
            return false;
        }
        synchronized (HOSTS) {
            return HOSTS.containsKey(key);
        }
    }

    public static int hostCount() {
        synchronized (HOSTS) {
            return HOSTS.size();
        }
    }

    public static void clearHosts() {
        synchronized (HOSTS) {
            HOSTS.clear();
        }
    }

    private static String normalizeHostName(String name) {
        String key = name == null ? "" : name.trim();
        if (key.isEmpty()) {
            throw new IllegalArgumentException("name is required");
        }
        return key;
    }

    private static Handler requireMainHandler() {
        synchronized (HOSTS) {
            if (mainHandler == null) {
                mainHandler = new Handler(Looper.getMainLooper());
            }
            return mainHandler;
        }
    }

    /** Entry point used by the droidpy_android.call_host Python wrapper. */
    public static Object invokeHost(String name, String method, Object[] args) {
        String key = normalizeHostName(name);
        String selector = method == null ? "" : method.trim();
        if (selector.isEmpty()) {
            throw new IllegalArgumentException("method is required");
        }
        HostEntry entry;
        synchronized (HOSTS) {
            entry = HOSTS.get(key);
        }
        if (entry == null) {
            throw new IllegalArgumentException("unknown host callback: " + key);
        }
        final Object[] safeArgs = args == null ? new Object[0] : args;
        if (!entry.mainThread || Looper.myLooper() == Looper.getMainLooper()) {
            return entry.callback.call(selector, safeArgs);
        }
        final Object[] result = new Object[1];
        final Throwable[] failure = new Throwable[1];
        final CountDownLatch latch = new CountDownLatch(1);
        boolean posted = requireMainHandler().post(() -> {
            try {
                result[0] = entry.callback.call(selector, safeArgs);
            } catch (Throwable error) {
                failure[0] = error;
            } finally {
                latch.countDown();
            }
        });
        if (!posted) {
            throw new IllegalStateException("main thread dispatch failed");
        }
        try {
            if (!latch.await(HOST_MAIN_TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
                throw new IllegalStateException(
                        "host callback timed out on main thread: " + key + "." + selector);
            }
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(
                    "interrupted waiting for host callback: " + key + "." + selector, error);
        }
        Throwable error = failure[0];
        if (error != null) {
            if (error instanceof RuntimeException) {
                throw (RuntimeException) error;
            }
            if (error instanceof Error) {
                throw (Error) error;
            }
            throw new RuntimeException(error);
        }
        return result[0];
    }

    private static Context requireContext() {
        Context context = applicationContext;
        if (context == null) {
            throw new IllegalStateException("DroidpyPlatform is not initialized");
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

    public static String networkType() {
        Context context = requireContext();
        if (context.checkSelfPermission(Manifest.permission.ACCESS_NETWORK_STATE)
                != PackageManager.PERMISSION_GRANTED) {
            return "unknown";
        }
        ConnectivityManager manager =
                (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
        if (manager == null) {
            return "unknown";
        }
        Network network = manager.getActiveNetwork();
        if (network == null) {
            return "none";
        }
        NetworkCapabilities capabilities = manager.getNetworkCapabilities(network);
        if (capabilities == null) {
            return "unknown";
        }
        if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
            return "vpn";
        }
        if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
            return "wifi";
        }
        if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) {
            return "ethernet";
        }
        if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
            return "cellular";
        }
        if (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH)) {
            return "bluetooth";
        }
        return "other";
    }

    public static int batteryLevel() {
        Context context = requireContext();
        BatteryManager manager =
                (BatteryManager) context.getSystemService(Context.BATTERY_SERVICE);
        if (manager == null) {
            return -1;
        }
        int value = manager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
        if (value < 0) {
            return -1;
        }
        return Math.min(value, 100);
    }

    public static boolean isCharging() {
        Context context = requireContext();
        BatteryManager manager =
                (BatteryManager) context.getSystemService(Context.BATTERY_SERVICE);
        return manager != null && manager.isCharging();
    }

    public static String appVersion() {
        Context context = requireContext();
        try {
            PackageInfo info = context.getPackageManager()
                    .getPackageInfo(context.getPackageName(), 0);
            return info.versionName == null ? "" : info.versionName;
        } catch (PackageManager.NameNotFoundException error) {
            return "";
        }
    }

    @SuppressWarnings("deprecation")
    public static long appVersionCode() {
        Context context = requireContext();
        try {
            PackageInfo info = context.getPackageManager()
                    .getPackageInfo(context.getPackageName(), 0);
            if (Build.VERSION.SDK_INT >= 28) {
                return info.getLongVersionCode();
            }
            return info.versionCode;
        } catch (PackageManager.NameNotFoundException error) {
            return -1;
        }
    }

    public static String deviceModel() {
        return Build.MODEL == null ? "" : Build.MODEL;
    }

    public static boolean notificationsEnabled() {
        Context context = requireContext();
        if (Build.VERSION.SDK_INT >= 33
                && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                        != PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        ensureChannel(CHANNEL_ID);
        NotificationManager manager = notificationManager();
        return manager != null && manager.areNotificationsEnabled();
    }

    public static boolean createNotificationChannel(String channelId, String name, String importance) {
        if (Build.VERSION.SDK_INT < 26) {
            return false;
        }
        String id = channelId == null ? "" : channelId.trim();
        String title = name == null ? "" : name.trim();
        if (id.isEmpty()) {
            throw new IllegalArgumentException("channelId is required");
        }
        if (title.isEmpty()) {
            throw new IllegalArgumentException("name is required");
        }
        NotificationManager manager = notificationManager();
        if (manager == null) {
            return false;
        }
        NotificationChannel channel = new NotificationChannel(id, title, parseImportance(importance));
        channel.setDescription("Platform notifications");
        manager.createNotificationChannel(channel);
        return manager.getNotificationChannel(id) != null;
    }

    public static boolean notificationChannelExists(String channelId) {
        if (Build.VERSION.SDK_INT < 26) {
            return false;
        }
        String id = channelId == null ? "" : channelId.trim();
        if (id.isEmpty()) {
            return false;
        }
        NotificationManager manager = notificationManager();
        return manager != null && manager.getNotificationChannel(id) != null;
    }

    private static int parseImportance(String importance) {
        String value = importance == null ? "default" : importance.trim().toLowerCase();
        if (value.isEmpty() || "default".equals(value)) {
            return NotificationManager.IMPORTANCE_DEFAULT;
        }
        if ("min".equals(value) || "none".equals(value)) {
            return NotificationManager.IMPORTANCE_MIN;
        }
        if ("low".equals(value)) {
            return NotificationManager.IMPORTANCE_LOW;
        }
        if ("high".equals(value)) {
            return NotificationManager.IMPORTANCE_HIGH;
        }
        throw new IllegalArgumentException(
                "importance must be min, low, default or high: " + importance);
    }

    public static boolean notify(String title, String text) {
        return notifyWithId(title, text, CHANNEL_ID, NOTIFICATION_ID);
    }

    public static boolean notifyWithId(
            String title, String text, String channelId, int notificationId) {
        NotificationManager manager = notificationManager();
        if (manager == null) {
            return false;
        }
        String channel = channelId == null || channelId.trim().isEmpty()
                ? CHANNEL_ID
                : channelId.trim();
        int id = notificationId < 0 ? NOTIFICATION_ID : notificationId;
        ensureChannel(channel);
        try {
            Notification.Builder builder = baseNotificationBuilder(channel, title, text, id)
                    .setAutoCancel(true);
            manager.notify(id, builder.build());
            return manager.areNotificationsEnabled();
        } catch (RuntimeException error) {
            Log.w(TAG, "notification failed", error);
            return false;
        }
    }

    public static void cancelNotification() {
        cancelNotificationWithId(NOTIFICATION_ID);
    }

    public static void cancelNotificationWithId(int notificationId) {
        NotificationManager manager = notificationManager();
        if (manager != null) {
            manager.cancel(notificationId < 0 ? NOTIFICATION_ID : notificationId);
        }
    }

    private static NotificationManager notificationManager() {
        return (NotificationManager) requireContext().getSystemService(Context.NOTIFICATION_SERVICE);
    }

    private static void ensureChannel(String channelId) {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager = notificationManager();
        if (manager == null || manager.getNotificationChannel(channelId) != null) {
            return;
        }
        String name = CHANNEL_ID.equals(channelId) ? "Droidpy" : channelId;
        NotificationChannel channel = new NotificationChannel(
                channelId, name, NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Platform notifications");
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    private static Notification.Builder baseNotificationBuilder(
            String channelId, String title, String text, int notificationId) {
        Context context = requireContext();
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(context, channelId)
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
                    PendingIntent.getActivity(context, notificationId, openIntent, flags));
        }
        return builder;
    }

    public static boolean setClipboard(String text) {
        if (text == null) {
            throw new IllegalArgumentException("text is required");
        }
        Context context = requireContext();
        ClipboardManager manager =
                (ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
        if (manager == null) {
            return false;
        }
        try {
            manager.setPrimaryClip(ClipData.newPlainText("droidpy", text));
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "clipboard write failed", error);
            return false;
        }
    }

    public static String getClipboard() {
        Context context = requireContext();
        ClipboardManager manager =
                (ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
        if (manager == null) {
            return null;
        }
        try {
            ClipData clip = manager.getPrimaryClip();
            if (clip == null || clip.getItemCount() == 0) {
                return null;
            }
            ClipData.Item item = clip.getItemAt(0);
            if (item == null) {
                return null;
            }
            CharSequence text = item.coerceToText(context);
            return text == null ? null : text.toString();
        } catch (RuntimeException error) {
            Log.w(TAG, "clipboard read failed", error);
            return null;
        }
    }

    public static boolean shareText(String text, String title, String mimeType) {
        if (text == null) {
            throw new IllegalArgumentException("text is required");
        }
        Context context = requireContext();
        String type = mimeType == null || mimeType.trim().isEmpty()
                ? "text/plain"
                : mimeType.trim();
        Intent send = new Intent(Intent.ACTION_SEND);
        send.setType(type);
        send.putExtra(Intent.EXTRA_TEXT, text);
        if (title != null && !title.trim().isEmpty()) {
            send.putExtra(Intent.EXTRA_SUBJECT, title);
        }
        Intent chooser = Intent.createChooser(send, "Share text");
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
                    "No foreground activity; call DroidpyPlatform.setActivity(activity)");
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
        return DroidpyPlatformService.start(requireContext(), jobId, title, text);
    }

    public static boolean updateForeground(String jobId, String title, String text) {
        return DroidpyPlatformService.update(requireContext(), jobId, title, text);
    }

    public static void stopForeground() {
        DroidpyPlatformService.stop(requireContext());
    }

    public static boolean isForegroundRunning() {
        return DroidpyPlatformService.isRunning();
    }

    public static boolean cancelForeground() {
        return DroidpyPlatformService.cancel(requireContext());
    }

    public static void setCancelListener(long token) {
        if (token == 0) {
            DroidpyPlatformService.setCancelListener(null);
        } else {
            DroidpyPlatformService.setCancelListener(
                    jobId -> nativeForegroundCancel(token, jobId));
        }
    }

    public static String authority() {
        return requireContext().getPackageName() + ".droidpy.runtime.files";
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

    public static boolean pickDocument(String mime, long token) {
        return startDocumentRequest(buildDocumentIntent(Intent.ACTION_OPEN_DOCUMENT, mime, null), token);
    }

    public static boolean createDocument(String displayName, String mime, long token) {
        String name = displayName == null ? "" : displayName.trim();
        if (name.isEmpty()) {
            throw new IllegalArgumentException("displayName is required");
        }
        String type = mime == null || mime.trim().isEmpty() ? "application/octet-stream" : mime;
        return startDocumentRequest(
                buildDocumentIntent(Intent.ACTION_CREATE_DOCUMENT, type, name), token);
    }

    private static Intent buildDocumentIntent(String action, String mime, String displayName) {
        Intent intent = new Intent(action);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        String[] types = splitMimeTypes(mime);
        if (types.length > 1) {
            intent.setType("*/*");
            intent.putExtra(Intent.EXTRA_MIME_TYPES, types);
        } else {
            intent.setType(types[0]);
        }
        if (displayName != null) {
            intent.putExtra(Intent.EXTRA_TITLE, displayName);
        }
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        return intent;
    }

    private static String[] splitMimeTypes(String mime) {
        String value = mime == null ? "" : mime.trim();
        if (value.isEmpty()) {
            return new String[] {"*/*"};
        }
        String[] raw = value.split(",");
        java.util.ArrayList<String> types = new java.util.ArrayList<>();
        for (String part : raw) {
            String type = part.trim();
            if (!type.isEmpty()) {
                types.add(type);
            }
        }
        if (types.isEmpty()) {
            return new String[] {"*/*"};
        }
        return types.toArray(new String[0]);
    }

    private static boolean startDocumentRequest(Intent intent, long token) {
        final Activity current = activity;
        if (current == null) {
            throw new IllegalStateException(
                    "No foreground activity; call DroidpyPlatform.setActivity(activity)");
        }
        final int requestCode = allocateRequestCode();
        synchronized (PENDING_DOCUMENTS) {
            if (PENDING_DOCUMENTS.containsKey(requestCode)) {
                throw new IllegalStateException(
                        "document request code already pending: " + requestCode);
            }
            PENDING_DOCUMENTS.put(
                    requestCode,
                    new PendingDocument(
                            (uri, name, error) -> nativeDocumentResult(token, uri, name, error)));
        }
        current.runOnUiThread(() -> {
            try {
                current.startActivityForResult(intent, requestCode);
            } catch (RuntimeException error) {
                PendingDocument pending;
                synchronized (PENDING_DOCUMENTS) {
                    pending = PENDING_DOCUMENTS.remove(requestCode);
                }
                if (pending != null) {
                    pending.callback.onResult(null, null, error.toString());
                }
            }
        });
        return true;
    }

    public static boolean handleActivityResult(
            Activity sourceActivity, int requestCode, int resultCode, Intent data) {
        PendingDocument pending;
        synchronized (PENDING_DOCUMENTS) {
            pending = PENDING_DOCUMENTS.remove(requestCode);
        }
        if (pending == null) {
            return false;
        }
        if (resultCode == Activity.RESULT_OK && data != null && data.getData() != null) {
            Uri uri = data.getData();
            int flags = data.getFlags()
                    & (Intent.FLAG_GRANT_READ_URI_PERMISSION
                            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            persistUriPermissionQuiet(uri, flags);
            pending.callback.onResult(uri.toString(), displayName(uri), null);
        } else {
            String error = resultCode == Activity.RESULT_CANCELED
                    ? "cancelled"
                    : "document request failed";
            pending.callback.onResult(null, null, error);
        }
        return true;
    }

    private static void persistUriPermissionQuiet(Uri uri, int flags) {
        if (flags == 0) {
            flags = Intent.FLAG_GRANT_READ_URI_PERMISSION;
        }
        try {
            requireContext().getContentResolver().takePersistableUriPermission(uri, flags);
        } catch (SecurityException error) {
            if ((flags & Intent.FLAG_GRANT_READ_URI_PERMISSION) != 0) {
                try {
                    requireContext().getContentResolver().takePersistableUriPermission(
                            uri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                } catch (SecurityException ignored) {
                    // Provider does not offer persistable permissions.
                }
            }
        }
    }

    private static String displayName(Uri uri) {
        try (Cursor cursor = requireContext().getContentResolver().query(
                uri,
                new String[] {OpenableColumns.DISPLAY_NAME},
                null,
                null,
                null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0) {
                    String value = cursor.getString(index);
                    if (value != null) {
                        return value;
                    }
                }
            }
        } catch (RuntimeException ignored) {
            // Fall back to the URI path segment.
        }
        String last = uri.getLastPathSegment();
        return last == null ? "" : last;
    }

    public static boolean persistUriPermission(String uri, boolean read, boolean write) {
        if (uri == null || uri.trim().isEmpty()) {
            throw new IllegalArgumentException("uri is required");
        }
        int flags = 0;
        if (read) {
            flags |= Intent.FLAG_GRANT_READ_URI_PERMISSION;
        }
        if (write) {
            flags |= Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
        }
        if (flags == 0) {
            throw new IllegalArgumentException("read or write permission is required");
        }
        try {
            requireContext().getContentResolver()
                    .takePersistableUriPermission(Uri.parse(uri), flags);
            return true;
        } catch (SecurityException error) {
            return false;
        }
    }

    public static boolean releaseUriPermission(String uri) {
        if (uri == null || uri.trim().isEmpty()) {
            throw new IllegalArgumentException("uri is required");
        }
        Uri target = Uri.parse(uri);
        ContentResolver resolver = requireContext().getContentResolver();
        try {
            for (UriPermission permission : resolver.getPersistedUriPermissions()) {
                if (!target.equals(permission.getUri())) {
                    continue;
                }
                int flags = 0;
                if (permission.isReadPermission()) {
                    flags |= Intent.FLAG_GRANT_READ_URI_PERMISSION;
                }
                if (permission.isWritePermission()) {
                    flags |= Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
                }
                if (flags != 0) {
                    resolver.releasePersistableUriPermission(permission.getUri(), flags);
                    return true;
                }
            }
        } catch (SecurityException error) {
            return false;
        }
        return false;
    }

    public static long copyContentToFile(String uri, String path) throws IOException {
        if (uri == null || uri.trim().isEmpty()) {
            throw new IllegalArgumentException("uri is required");
        }
        File destination = resolveWritableSharedFile(path);
        try (InputStream input = requireContext().getContentResolver()
                .openInputStream(Uri.parse(uri))) {
            if (input == null) {
                throw new IOException("Content URI is not readable: " + uri);
            }
            File parent = destination.getParentFile();
            if (parent != null && !parent.isDirectory() && !parent.mkdirs()) {
                throw new IOException("cannot create directory: " + parent);
            }
            try (OutputStream output = new FileOutputStream(destination)) {
                return copy(input, output);
            }
        }
    }

    public static long copyFileToContent(String path, String uri) throws IOException {
        if (uri == null || uri.trim().isEmpty()) {
            throw new IllegalArgumentException("uri is required");
        }
        File source = resolveSharedFile(path);
        try (InputStream input = new FileInputStream(source);
                OutputStream output = requireContext().getContentResolver()
                        .openOutputStream(Uri.parse(uri), "w")) {
            if (output == null) {
                throw new IOException("Content URI is not writable: " + uri);
            }
            return copy(input, output);
        }
    }

    private static File resolveWritableSharedFile(String path) {
        Context context = requireContext();
        if (path == null || path.isEmpty()) {
            throw new IllegalArgumentException("path is required");
        }
        try {
            File canonical = new File(path).getCanonicalFile();
            File filesDir = context.getFilesDir().getCanonicalFile();
            File cacheDir = context.getCacheDir().getCanonicalFile();
            if (!isUnder(canonical, filesDir) && !isUnder(canonical, cacheDir)) {
                throw new IllegalArgumentException(
                        "File is outside the app filesDir/cacheDir: " + canonical);
            }
            if (canonical.exists() && !canonical.isFile()) {
                throw new IllegalArgumentException("Not a regular file: " + path);
            }
            return canonical;
        } catch (IOException error) {
            throw new IllegalArgumentException("Cannot resolve file: " + path, error);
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
            return "Droidpy";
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

    private static long copy(InputStream input, OutputStream output) throws IOException {
        byte[] buffer = new byte[16 * 1024];
        long total = 0;
        int read;
        while ((read = input.read(buffer)) >= 0) {
            output.write(buffer, 0, read);
            total += read;
        }
        output.flush();
        return total;
    }

    private static native void nativeRegister();

    private static native void nativePermissionResult(
            long token, String permission, boolean granted, boolean permanentlyDenied);

    private static native void nativeDocumentResult(
            long token, String uri, String name, String error);

    private static native void nativeForegroundCancel(long token, String jobId);
}
