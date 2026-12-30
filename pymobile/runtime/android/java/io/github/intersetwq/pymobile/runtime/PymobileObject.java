package io.github.intersetwq.pymobile.runtime;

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
public final class PymobileObject implements AutoCloseable {
    private static final ReferenceQueue<PymobileObject> QUEUE = new ReferenceQueue<>();
    private static final Set<HandleRef> REFERENCES =
            Collections.newSetFromMap(new ConcurrentHashMap<>());

    private static final class HandleRef extends PhantomReference<PymobileObject> {
        long id;

        HandleRef(PymobileObject owner, long id) {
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
                        PymobileBridge.nativeRelease(id);
                    }
                } catch (InterruptedException interrupted) {
                    return;
                }
            }
        }, "pymobile-gc");
        cleaner.setDaemon(true);
        cleaner.start();
    }

    private volatile long handle;
    private final HandleRef reference;
    private PymobileScope scope;

    PymobileObject(long handle) {
        this.handle = handle;
        this.reference = new HandleRef(this, handle);
        REFERENCES.add(this.reference);
        this.scope = PymobileScope.current();
        if (this.scope != null) {
            this.scope.register(this);
        }
    }

    public PymobileObject persist() {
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
            PymobileBridge.nativeRelease(value);
        }
    }

    public PymobileObject call(Object... args) {
        return PymobileBridge.call(this, false, null, args);
    }

    public PymobileObject callAttr(String name, Object... args) {
        return PymobileBridge.call(this, true, name, args);
    }

    public PymobileObject getAttr(String name) {
        return PymobileBridge.getAttr(this, name);
    }

    public void setAttr(String name, Object value) {
        PymobileBridge.setAttr(this, name, value);
    }

    public boolean hasAttr(String name) {
        return PymobileBridge.hasAttr(this, name);
    }

    public boolean isNone() {
        return PymobileBridge.nativeIsNone(requireOpen());
    }

    public boolean toBoolean() {
        return PymobileBridge.nativeToBoolean(requireOpen());
    }

    public long toLong() {
        return PymobileBridge.nativeToLong(requireOpen());
    }

    public double toDouble() {
        return PymobileBridge.nativeToDouble(requireOpen());
    }

    public byte[] toByteArray() {
        return PymobileBridge.nativeToBytes(requireOpen());
    }

    @Override
    public String toString() {
        return PymobileBridge.nativeToString(requireOpen());
    }

    public List<PymobileObject> asList() {
        long[] ids = PymobileBridge.nativeAsList(requireOpen());
        List<PymobileObject> result = new ArrayList<>(ids.length);
        for (long id : ids) {
            result.add(new PymobileObject(id));
        }
        return result;
    }

    public Map<PymobileObject, PymobileObject> asMap() {
        long[] ids = PymobileBridge.nativeAsMap(requireOpen());
        Map<PymobileObject, PymobileObject> result = new LinkedHashMap<>();
        for (int i = 0; i + 1 < ids.length; i += 2) {
            result.put(new PymobileObject(ids[i]), new PymobileObject(ids[i + 1]));
        }
        return result;
    }
}
