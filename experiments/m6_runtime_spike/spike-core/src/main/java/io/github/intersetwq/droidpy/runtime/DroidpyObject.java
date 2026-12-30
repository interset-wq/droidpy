package io.github.intersetwq.droidpy.runtime;

import java.lang.ref.PhantomReference;
import java.lang.ref.ReferenceQueue;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/** A Python object reference owned by Java; release explicitly with close() or after GC. */
public final class DroidpyObject implements AutoCloseable {
    private static final ReferenceQueue<DroidpyObject> QUEUE = new ReferenceQueue<>();
    private static final Set<HandleRef> REFERENCES =
            Collections.newSetFromMap(new ConcurrentHashMap<>());

    private static final class HandleRef extends PhantomReference<DroidpyObject> {
        long id;

        HandleRef(DroidpyObject owner, long id) {
            super(owner, QUEUE);
            this.id = id;
        }
    }

    static {
        Thread cleaner = new Thread(() -> {
            while (true) {
                try {
                    HandleRef ref = (HandleRef) QUEUE.remove();
                    REFERENCES.remove(ref);
                    long id;
                    synchronized (ref) {
                        id = ref.id;
                        ref.id = 0;
                    }
                    if (id != 0) {
                        DroidpyBridge.nativeRelease(id);
                    }
                } catch (InterruptedException interrupted) {
                    return;
                }
            }
        }, "droidpy-gc");
        cleaner.setDaemon(true);
        cleaner.start();
    }

    private volatile long handle;
    private final HandleRef reference;
    private DroidpyScope scope;

    DroidpyObject(long handle) {
        this.handle = handle;
        this.reference = new HandleRef(this, handle);
        REFERENCES.add(this.reference);
        this.scope = DroidpyScope.current();
        if (this.scope != null) {
            this.scope.register(this);
        }
    }

    public DroidpyObject persist() {
        if (scope != null) {
            scope.unregister(this);
            scope = null;
        }
        return this;
    }

    long requireOpen() {
        long value = handle;
        if (value == 0) {
            throw new IllegalStateException("Python object handle has already been closed");
        }
        return value;
    }

    @Override
    public void close() {
        long value;
        synchronized (this) {
            value = handle;
            handle = 0;
            if (scope != null) {
                scope.unregister(this);
                scope = null;
            }
            if (value != 0) {
                synchronized (reference) {
                    reference.id = 0;
                }
                REFERENCES.remove(reference);
                reference.clear();
            }
        }
        if (value != 0) {
            DroidpyBridge.nativeRelease(value);
        }
    }

    public DroidpyObject call(Object... args) {
        return DroidpyBridge.call(this, false, null, args);
    }

    public DroidpyObject callAttr(String name, Object... args) {
        return DroidpyBridge.call(this, true, name, args);
    }

    public DroidpyObject getAttr(String name) {
        return DroidpyBridge.getAttr(this, name);
    }

    public void setAttr(String name, Object value) {
        DroidpyBridge.setAttr(this, name, value);
    }

    public boolean hasAttr(String name) {
        return DroidpyBridge.hasAttr(this, name);
    }

    public boolean isNone() {
        return DroidpyBridge.nativeIsNone(requireOpen());
    }

    public boolean toBoolean() {
        return DroidpyBridge.nativeToBoolean(requireOpen());
    }

    public long toLong() {
        return DroidpyBridge.nativeToLong(requireOpen());
    }

    public double toDouble() {
        return DroidpyBridge.nativeToDouble(requireOpen());
    }

    public byte[] toByteArray() {
        return DroidpyBridge.nativeToBytes(requireOpen());
    }

    @Override
    public String toString() {
        return DroidpyBridge.nativeToString(requireOpen());
    }

    public List<DroidpyObject> asList() {
        long[] ids = DroidpyBridge.nativeAsList(requireOpen());
        List<DroidpyObject> result = new ArrayList<>(ids.length);
        for (long id : ids) {
            result.add(new DroidpyObject(id));
        }
        return result;
    }

    public Map<DroidpyObject, DroidpyObject> asMap() {
        long[] ids = DroidpyBridge.nativeAsMap(requireOpen());
        Map<DroidpyObject, DroidpyObject> result = new LinkedHashMap<>();
        for (int i = 0; i + 1 < ids.length; i += 2) {
            result.put(new DroidpyObject(ids[i]), new DroidpyObject(ids[i + 1]));
        }
        return result;
    }
}
