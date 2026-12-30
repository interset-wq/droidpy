package io.github.intersetwq.droidpy.runtime;

import java.util.ArrayList;

/** Per-thread lifetime scope for temporary Python object handles created by generated code. */
public final class DroidpyScope implements AutoCloseable {
    private static final ThreadLocal<DroidpyScope> CURRENT = new ThreadLocal<>();

    private final DroidpyScope previous;
    private final ArrayList<DroidpyObject> objects = new ArrayList<>();
    private boolean closed = false;

    private DroidpyScope(DroidpyScope previous) {
        this.previous = previous;
    }

    public static DroidpyScope open() {
        DroidpyScope scope = new DroidpyScope(CURRENT.get());
        CURRENT.set(scope);
        return scope;
    }

    static DroidpyScope current() {
        return CURRENT.get();
    }

    static void register(DroidpyObject object) {
        DroidpyScope scope = CURRENT.get();
        if (scope != null && !scope.closed) {
            scope.objects.add(object);
        }
    }

    void unregister(DroidpyObject object) {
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
            DroidpyObject object = objects.remove(objects.size() - 1);
            object.close();
        }
    }
}
