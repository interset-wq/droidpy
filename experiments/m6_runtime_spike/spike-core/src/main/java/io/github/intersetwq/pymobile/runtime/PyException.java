package io.github.intersetwq.pymobile.runtime;

/** Exception raised by the pymobile JNI bridge; message is a formatted Python traceback. */
public class PyException extends RuntimeException {
    private static final long serialVersionUID = 1L;

    public PyException(String message) {
        super(message);
    }

    public PyException(String message, Throwable cause) {
        super(message, cause);
    }
}
