package io.github.intersetwq.pymobile.spike;

/** Minimal M6 JNI bridge around the official CPython Android runtime. */
public final class PymobileRuntime {
    static {
        System.loadLibrary("pymobile_bridge");
    }

    private PymobileRuntime() {}

    public static native void start(String payloadDir, String nativeLibraryDir);

    public static native String call(String module, String function, String argument);
}
