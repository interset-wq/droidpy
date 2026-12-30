package io.github.intersetwq.pymobile.runtime;

import java.util.ArrayList;

/** Per-thread lifetime scope for temporary Python object handles created by generated code. */
public final class PymobileScope implements AutoCloseable {
    private static final ThreadLocal<PymobileScope> CURRENT = new ThreadLocal<>();

    private final PymobileScope previous;
    private final ArrayList<PymobileObject> objects = new ArrayList<>();
    private boolean closed = false;

    private PymobileScope(PymobileScope previous) {
        this.previous = previous;
    }

    public static PymobileScope open() {
        PymobileScope scope = new PymobileScope(CURRENT.get());
        CURRENT.set(scope);
        return scope;
    }

    static PymobileScope current() {
        return CURRENT.get();
    }

    static void register(PymobileObject object) {
        PymobileScope scope = CURRENT.get();
        if (scope != null && !scope.closed) {
            scope.objects.add(object);
        }
    }

    void unregister(PymobileObject object) {
        objects.remove(object);
    }

    @Override
    public void close() {
        if (closed) {
            return;
        }
        closed = true;
        CURRENT.set(previous);
        while (!objects.isEmpty()) {
            PymobileObject object = objects.remove(objects.size() - 1);
            object.close();
        }
    }
}
