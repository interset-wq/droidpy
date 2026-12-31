package io.github.intersetwq.droidpy.runtime;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.util.Log;

/**
 * Debug-build error formatting for generated droidpy exceptions.
 *
 * Debuggable apps get the Python traceback (from generated DroidpyException
 * properties) and a Java stack trace; release builds get the concise
 * type/message head so internal Python paths do not leak into user-facing UI.
 */
public final class DroidpyDebug {
    private DroidpyDebug() {}

    public static boolean isDebuggable(Context context) {
        if (context == null) {
            return false;
        }
        return (context.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
    }

    public static String format(Context context, Throwable error) {
        return format(error, isDebuggable(context));
    }

    public static String format(Throwable error, boolean includeTraceback) {
        if (error == null) {
            return "";
        }
        String pythonType = readString(error, "getPythonType");
        String pythonMessage = readString(error, "getPythonMessage");
        String pythonTraceback = readString(error, "getPythonTraceback");
        if (pythonType != null || pythonMessage != null) {
            String type = pythonType == null ? "PythonError" : pythonType;
            String message = pythonMessage == null ? "" : pythonMessage;
            String head = message.isEmpty() ? type : type + ": " + message;
            if (includeTraceback
                    && pythonTraceback != null
                    && !pythonTraceback.isEmpty()
                    && !pythonTraceback.equals(head)) {
                return head + "\n" + pythonTraceback;
            }
            return head;
        }
        String message = error.getMessage();
        String head = error.getClass().getSimpleName();
        if (message != null && !message.isEmpty()) {
            head = head + ": " + message;
        }
        if (includeTraceback) {
            String trace = Log.getStackTraceString(error);
            if (!trace.isEmpty()) {
                return head + "\n" + trace.trim();
            }
        }
        return head;
    }

    private static String readString(Throwable error, String getter) {
        try {
            Object value = error.getClass().getMethod(getter).invoke(error);
            return value == null ? null : value.toString();
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            return null;
        }
    }
}
