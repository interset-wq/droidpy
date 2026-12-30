package io.github.intersetwq.droidpy.runtime;

/** Exception raised by the droidpy JNI bridge; message is a formatted Python traceback. */
public class PyException extends RuntimeException {
    private static final long serialVersionUID = 1L;

    public PyException(String message) {
        super(message);
    }

    public PyException(String message, Throwable cause) {
        super(message, cause);
    }
}
