package io.github.intersetwq.pymobile.runtime;

import android.content.Context;
import android.util.Log;

import java.io.IOException;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;

/** Java side of the pymobile JNI bridge. */
public final class PymobileBridge {
    private static final String TAG = "PymobileBridge";

    static {
        System.loadLibrary("pymobile_bridge");
    }

    private static final Object LOCK = new Object();
    private static volatile boolean started = false;

    private PymobileBridge() {}

    public static void initialize(Context context) {
        synchronized (LOCK) {
            if (started) {
                return;
            }
            try {
                PymobilePayload.Installed payload = PymobilePayload.install(context);
                Log.i(TAG, "payload id=" + payload.payloadId
                        + " reused=" + payload.reused
                        + " repaired=" + payload.repaired
                        + " totalMs=" + payload.totalMs);
                nativeStart(payload.payloadDir, payload.nativeLibraryDir);
                PymobilePlatform.initialize(context);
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

    public static int liveHandleCount() {
        return started ? nativeLiveHandleCount() : 0;
    }

    public static void ensureStarted() {
        if (!started) {
            throw new IllegalStateException(
                    "Python runtime is not started; call initialize(context) first");
        }
    }

    public static PymobileObject module(String name) {
        ensureStarted();
        return new PymobileObject(nativeModule(name));
    }

    /** Insert a directory (for example an extracted feature core) at sys.path[0]. */
    public static void addSysPath(String directory) {
        ensureStarted();
        if (directory == null || directory.isEmpty()) {
            throw new IllegalArgumentException("directory is required");
        }
        try (PymobileScope scope = PymobileScope.open()) {
            PymobileObject sys = module("sys");
            PymobileObject path = sys.getAttr("path");
            path.callAttr("insert", 0, directory);
        }
    }

    public static PymobileObject none() {
        ensureStarted();
        return new PymobileObject(nativeNone());
    }

    public static PymobileObject newList() {
        ensureStarted();
        return new PymobileObject(nativeNewList());
    }

    public static PymobileObject newDict() {
        ensureStarted();
        return new PymobileObject(nativeNewDict());
    }

    public static PymobileObject getClass(String moduleName, String className) {
        return new PymobileObject(nativeGetClass(moduleName, className));
    }

    public static PymobileObject enumMember(String moduleName, String enumName, String member) {
        return new PymobileObject(nativeEnumMember(moduleName, enumName, member));
    }

    public static PymobileObject fromBytes(byte[] value) {
        ensureStarted();
        return new PymobileObject(nativeFromBytes(value));
    }

    public static byte[] toBytes(PymobileObject value) {
        return value.toByteArray();
    }

    private static long toHandle(Object value, List<Long> temporaries) {
        if (value == null) {
            long handle = nativeNone();
            temporaries.add(handle);
            return handle;
        }
        if (value instanceof PymobileObject) {
            return ((PymobileObject) value).requireOpen();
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

    static PymobileObject call(PymobileObject target, boolean useAttr, String name, Object... args) {
        ensureStarted();
        long targetHandle = target.requireOpen();
        List<Long> temporaries = new ArrayList<>();
        try {
            long[] handles = toHandles(args, temporaries);
            long result = useAttr
                    ? nativeCallAttr(targetHandle, name, handles)
                    : nativeCall(targetHandle, handles);
            return new PymobileObject(result);
        } finally {
            releaseTemporaries(temporaries);
        }
    }

    static PymobileObject getAttr(PymobileObject target, String name) {
        ensureStarted();
        return new PymobileObject(nativeGetAttr(target.requireOpen(), name));
    }

    static void setAttr(PymobileObject target, String name, Object value) {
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

    static boolean hasAttr(PymobileObject target, String name) {
        ensureStarted();
        return nativeHasAttr(target.requireOpen(), name);
    }

    public static PymobileObject wrapCallback(Object callback, String methodName) {
        if (callback == null) {
            return none();
        }
        Method method = findCallbackMethod(callback.getClass(), methodName);
        PymobileCallback proxy = args -> {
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
        return new PymobileObject(nativeWrapCallback(proxy));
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

    static native long nativeWrapCallback(PymobileCallback callback);

    static native void nativeRelease(long handle);

    static native int nativeLiveHandleCount();
}
