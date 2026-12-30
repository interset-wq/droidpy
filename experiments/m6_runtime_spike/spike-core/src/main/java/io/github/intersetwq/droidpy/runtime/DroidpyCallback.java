package io.github.intersetwq.droidpy.runtime;

/** Generic Java callback invoked from Python through the JNI bridge. */
public interface DroidpyCallback {
    Object call(Object[] args);
}
