package io.github.intersetwq.droidpy.spike;

/** Minimal M6 JNI bridge around the official CPython Android runtime. */
public final class DroidpyRuntime {
    static {
        System.loadLibrary("droidpy_bridge");
    }

    private DroidpyRuntime() {}

    public static native void start(String payloadDir, String nativeLibraryDir);

    public static native String call(String module, String function, String argument);
}
