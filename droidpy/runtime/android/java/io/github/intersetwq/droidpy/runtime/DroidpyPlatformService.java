package io.github.intersetwq.droidpy.runtime;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

/** Runtime data-sync foreground service used by DroidpyPlatform. */
public final class DroidpyPlatformService extends Service {
    public static final String ACTION_START = "io.github.intersetwq.droidpy.runtime.action.START";
    public static final String ACTION_CANCEL =
            "io.github.intersetwq.droidpy.runtime.action.CANCEL";
    public static final String EXTRA_JOB_ID = "job_id";
    public static final String EXTRA_TITLE = "title";
    public static final String EXTRA_TEXT = "text";

    private static final String TAG = "DroidpyPlatformSvc";
    private static final int NOTIFICATION_ID = 0x50594e;

    public interface CancelListener {
        void onCancel(String jobId);
    }

    private static volatile CancelListener cancelListener;
    private static volatile boolean running;
    private static volatile String lastJobId = "";
    private static volatile String lastTitle = "";
    private static volatile String lastText = "";

    public static void setCancelListener(CancelListener listener) {
        cancelListener = listener;
    }

    public static boolean isRunning() {
        return running;
    }

    public static boolean start(Context context, String jobId, String title, String text) {
        Intent intent = new Intent(context, DroidpyPlatformService.class)
                .setAction(ACTION_START)
                .putExtra(EXTRA_JOB_ID, jobId == null ? "" : jobId)
                .putExtra(EXTRA_TITLE, title == null ? "" : title)
                .putExtra(EXTRA_TEXT, text == null ? "" : text);
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "foreground service start rejected", error);
            return false;
        }
    }

    public static boolean update(Context context, String jobId, String title, String text) {
        if (!running) {
            return start(context, jobId, title, text);
        }
        Intent intent = new Intent(context, DroidpyPlatformService.class)
                .setAction(ACTION_START)
                .putExtra(EXTRA_JOB_ID, jobId == null ? "" : jobId)
                .putExtra(EXTRA_TITLE, title == null ? "" : title)
                .putExtra(EXTRA_TEXT, text == null ? "" : text);
        try {
            context.startService(intent);
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "foreground service update rejected", error);
            return false;
        }
    }

    public static void stop(Context context) {
        context.stopService(new Intent(context, DroidpyPlatformService.class));
    }

    public static boolean cancel(Context context, String jobId) {
        Intent intent = new Intent(context, DroidpyPlatformService.class)
                .setAction(ACTION_CANCEL)
                .putExtra(EXTRA_JOB_ID, jobId == null ? "" : jobId);
        try {
            context.startService(intent);
            return true;
        } catch (RuntimeException error) {
            Log.w(TAG, "foreground service cancel rejected", error);
            return false;
        }
    }

    public static boolean cancel(Context context) {
        return cancel(context, "");
    }

    @Override
    public void onCreate() {
        super.onCreate();
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_CANCEL.equals(intent.getAction())) {
            String jobId = intent.getStringExtra(EXTRA_JOB_ID);
            if (jobId == null || jobId.isEmpty()) {
                jobId = lastJobId;
            }
            CancelListener listener = cancelListener;
            if (listener != null) {
                try {
                    listener.onCancel(jobId);
                } catch (RuntimeException error) {
                    Log.w(TAG, "cancel listener failed", error);
                }
            }
            stopForeground(STOP_FOREGROUND_REMOVE);
            running = false;
            stopSelf();
            return START_NOT_STICKY;
        }
        if (intent != null) {
            String jobId = intent.getStringExtra(EXTRA_JOB_ID);
            String title = intent.getStringExtra(EXTRA_TITLE);
            String text = intent.getStringExtra(EXTRA_TEXT);
            if (jobId != null && !jobId.isEmpty()) {
                lastJobId = jobId;
            }
            if (title != null && !title.isEmpty()) {
                lastTitle = title;
            }
            if (text != null && !text.isEmpty()) {
                lastText = text;
            }
        }
        String title = lastTitle.isEmpty() ? "Background work" : lastTitle;
        String text = lastText.isEmpty() ? "Running in background" : lastText;
        Notification notification = buildNotification(lastJobId, title, text);
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(
                        NOTIFICATION_ID,
                        notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
        } catch (RuntimeException error) {
            Log.w(TAG, "startForeground rejected", error);
            running = false;
            stopSelf(startId);
            return START_NOT_STICKY;
        }
        running = true;
        return START_NOT_STICKY;
    }

    @Override
    public void onTimeout(int startId) {
        handleTimeout(startId);
    }

    @Override
    public void onTimeout(int startId, int foregroundServiceType) {
        handleTimeout(startId);
    }

    private void handleTimeout(int startId) {
        String jobId = lastJobId;
        CancelListener listener = cancelListener;
        if (listener != null) {
            try {
                listener.onCancel(jobId);
            } catch (RuntimeException error) {
                Log.w(TAG, "cancel listener failed", error);
            }
        }
        try {
            stopForeground(STOP_FOREGROUND_REMOVE);
        } catch (RuntimeException error) {
            Log.w(TAG, "stopForeground after timeout failed", error);
        }
        running = false;
        stopSelf(startId);
    }

    @Override
    public void onDestroy() {
        running = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager == null || manager.getNotificationChannel(DroidpyPlatform.CHANNEL_ID) != null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
                DroidpyPlatform.CHANNEL_ID,
                "Droidpy",
                NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Platform notifications");
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    @SuppressWarnings("deprecation")
    private Notification buildNotification(String jobId, String title, String text) {
        Intent cancelIntent = new Intent(this, DroidpyPlatformService.class)
                .setAction(ACTION_CANCEL)
                .putExtra(EXTRA_JOB_ID, jobId);
        int pendingFlags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) {
            pendingFlags |= PendingIntent.FLAG_IMMUTABLE;
        }
        PendingIntent cancelPending =
                PendingIntent.getService(this, NOTIFICATION_ID + 1, cancelIntent, pendingFlags);
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, DroidpyPlatform.CHANNEL_ID)
                : new Notification.Builder(this);
        builder.setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle(title)
                .setContentText(text)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_SERVICE)
                .setPriority(Notification.PRIORITY_LOW)
                .addAction(
                        new Notification.Action.Builder(
                                        android.R.drawable.ic_menu_close_clear_cancel,
                                        "Cancel",
                                        cancelPending)
                                .build());
        Intent openIntent = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (openIntent != null) {
            PendingIntent contentPending = PendingIntent.getActivity(
                    this, NOTIFICATION_ID, openIntent, pendingFlags);
            builder.setContentIntent(contentPending);
        }
        return builder.build();
    }
}
