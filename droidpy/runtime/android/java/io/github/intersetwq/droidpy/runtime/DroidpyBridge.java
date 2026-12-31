package io.github.intersetwq.droidpy.runtime;

import android.content.Context;
import android.util.Log;

import java.io.IOException;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;

/** Java side of the droidpy JNI bridge. */
public final class DroidpyBridge {
    private static final String TAG = "DroidpyBridge";

    static {
        System.loadLibrary("droidpy_bridge");
    }

    private static final Object LOCK = new Object();
    private static volatile boolean started = false;
    private static volatile DroidpyPayload.Installed payloadInfo;

    private DroidpyBridge() {}

    public static void initialize(Context context) {
        synchronized (LOCK) {
            if (started) {
                return;
            }
            try {
                DroidpyPayload.Installed payload = DroidpyPayload.install(context);
                payloadInfo = payload;
                Log.i(TAG, "payload id=" + payload.payloadId
                        + " reused=" + payload.reused
                        + " repaired=" + payload.repaired
                        + " totalMs=" + payload.totalMs);
                nativeStart(payload.payloadDir, payload.nativeLibraryDir);
                DroidpyPlatform.initialize(context);
            } catch (IOException error) {
                throw new IllegalStateException(
                        "Unable to install runtime payload: " + error.getMessage(), error);
            }
            started = true;
        }
    }

    public static boolean isStarted() {
        return started;
    }

    static DroidpyPayload.Installed installedPayload() {
        return payloadInfo;
    }

    public static int liveHandleCount() {
        return started ? nativeLiveHandleCount() : 0;
    }

    /** Number of JNI global references held by wrapped Java callbacks. */
    public static int liveCallbackRefCount() {
        return started ? nativeLiveCallbackRefCount() : 0;
    }

    public static void ensureStarted() {
        if (!started) {
            throw new IllegalStateException(
                    "Python runtime is not started; call initialize(context) first");
        }
    }

    public static DroidpyObject module(String name) {
        ensureStarted();
        return new DroidpyObject(nativeModule(name));
    }

    /** Insert a directory (for example an extracted feature core) at sys.path[0]. */
    public static void addSysPath(String directory) {
        ensureStarted();
        if (directory == null || directory.isEmpty()) {
            throw new IllegalArgumentException("directory is required");
        }
        try (DroidpyScope scope = DroidpyScope.open()) {
            DroidpyObject sys = module("sys");
            DroidpyObject path = sys.getAttr("path");
            path.callAttr("insert", 0, directory);
        }
    }

    public static DroidpyObject none() {
        ensureStarted();
        return new DroidpyObject(nativeNone());
    }

    public static DroidpyObject newList() {
        ensureStarted();
        return new DroidpyObject(nativeNewList());
    }

    public static DroidpyObject newDict() {
        ensureStarted();
        return new DroidpyObject(nativeNewDict());
    }

    public static DroidpyObject getClass(String moduleName, String className) {
        return new DroidpyObject(nativeGetClass(moduleName, className));
    }

    public static DroidpyObject enumMember(String moduleName, String enumName, String member) {
        return new DroidpyObject(nativeEnumMember(moduleName, enumName, member));
    }

    public static DroidpyObject fromBytes(byte[] value) {
        ensureStarted();
        return new DroidpyObject(nativeFromBytes(value));
    }

    public static byte[] toBytes(DroidpyObject value) {
        return value.toByteArray();
    }

    private static long toHandle(Object value, List<Long> temporaries) {
        if (value == null) {
            long handle = nativeNone();
            temporaries.add(handle);
            return handle;
        }
        if (value instanceof DroidpyObject) {
            return ((DroidpyObject) value).requireOpen();
        }
        if (value instanceof Boolean) {
            long handle = nativeFromBool((Boolean) value);
            temporaries.add(handle);
            return handle;
        }
        if (value instanceof Byte || value instanceof Short || value instanceof Integer || value instanceof Long) {
            long handle = nativeFromLong(((Number) value).longValue());
            temporaries.add(handle);
            return handle;
        }
        if (value instanceof Float || value instanceof Double) {
            long handle = nativeFromDouble(((Number) value).doubleValue());
            temporaries.add(handle);
            return handle;
        }
        if (value instanceof CharSequence) {
            long handle = nativeFromString(value.toString());
            temporaries.add(handle);
            return handle;
        }
        if (value instanceof byte[]) {
            long handle = nativeFromBytes((byte[]) value);
            temporaries.add(handle);
            return handle;
        }
        throw new IllegalArgumentException("Unsupported Python bridge value: " + value.getClass().getName());
    }

    private static long[] toHandles(Object[] args, List<Long> temporaries) {
        long[] handles = new long[args.length];
        for (int i = 0; i < args.length; i++) {
            handles[i] = toHandle(args[i], temporaries);
        }
        return handles;
    }

    private static void releaseTemporaries(List<Long> temporaries) {
        for (long handle : temporaries) {
            nativeRelease(handle);
        }
    }

    static DroidpyObject call(DroidpyObject target, boolean useAttr, String name, Object... args) {
        ensureStarted();
        long targetHandle = target.requireOpen();
        List<Long> temporaries = new ArrayList<>();
        try {
            long[] handles = toHandles(args, temporaries);
            long result = useAttr
                    ? nativeCallAttr(targetHandle, name, handles)
                    : nativeCall(targetHandle, handles);
            return new DroidpyObject(result);
        } finally {
            releaseTemporaries(temporaries);
        }
    }

    static DroidpyObject getAttr(DroidpyObject target, String name) {
        ensureStarted();
        return new DroidpyObject(nativeGetAttr(target.requireOpen(), name));
    }

    static void setAttr(DroidpyObject target, String name, Object value) {
        ensureStarted();
        long targetHandle = target.requireOpen();
        List<Long> temporaries = new ArrayList<>();
        try {
            long handle = toHandle(value, temporaries);
            nativeSetAttr(targetHandle, name, handle);
        } finally {
            releaseTemporaries(temporaries);
        }
    }

    static boolean hasAttr(DroidpyObject target, String name) {
        ensureStarted();
        return nativeHasAttr(target.requireOpen(), name);
    }

    public static DroidpyObject wrapCallback(Object callback, String methodName) {
        if (callback == null) {
            return none();
        }
        Method method = findCallbackMethod(callback.getClass(), methodName);
        DroidpyCallback proxy = args -> {
            try {
                return method.invoke(callback, args);
            } catch (InvocationTargetException error) {
                Throwable cause = error.getCause();
                if (cause instanceof RuntimeException) {
                    throw (RuntimeException) cause;
                }
                if (cause instanceof Error) {
                    throw (Error) cause;
                }
                throw new RuntimeException(cause);
            } catch (IllegalAccessException error) {
                throw new RuntimeException(error);
            }
        };
        return new DroidpyObject(nativeWrapCallback(proxy));
    }

    private static Method findCallbackMethod(Class<?> callbackClass, String methodName) {
        for (Method candidate : callbackClass.getMethods()) {
            if (candidate.getName().equals(methodName)
                    && !candidate.isBridge()
                    && !candidate.isSynthetic()) {
                return candidate;
            }
        }
        throw new IllegalArgumentException(
                "Callback " + callbackClass.getName() + " has no method " + methodName);
    }

    static native void nativeStart(String payloadDir, String nativeLibraryDir);

    static native long nativeModule(String name);

    static native long nativeNone();

    static native long nativeNewList();

    static native long nativeNewDict();

    static native long nativeGetClass(String moduleName, String className);

    static native long nativeEnumMember(String moduleName, String enumName, String member);

    static native long nativeFromBool(boolean value);

    static native long nativeFromLong(long value);

    static native long nativeFromDouble(double value);

    static native long nativeFromString(String value);

    static native long nativeFromBytes(byte[] value);

    static native long nativeGetAttr(long handle, String name);

    static native void nativeSetAttr(long handle, String name, long valueHandle);

    static native boolean nativeHasAttr(long handle, String name);

    static native long nativeCall(long callableHandle, long[] argHandles);

    static native long nativeCallAttr(long targetHandle, String name, long[] argHandles);

    static native boolean nativeIsNone(long handle);

    static native boolean nativeToBoolean(long handle);

    static native long nativeToLong(long handle);

    static native double nativeToDouble(long handle);

    static native String nativeToString(long handle);

    static native byte[] nativeToBytes(long handle);

    static native long[] nativeAsList(long handle);

    static native long[] nativeAsMap(long handle);

    static native long nativeWrapCallback(DroidpyCallback callback);

    static native void nativeRelease(long handle);

    static native int nativeLiveHandleCount();

    static native int nativeLiveCallbackRefCount();
}
