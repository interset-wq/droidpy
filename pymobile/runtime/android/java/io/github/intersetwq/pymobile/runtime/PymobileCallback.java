package io.github.intersetwq.pymobile.runtime;

/** Generic Java callback invoked from Python through the JNI bridge. */
public interface PymobileCallback {
    Object call(Object[] args);
}
