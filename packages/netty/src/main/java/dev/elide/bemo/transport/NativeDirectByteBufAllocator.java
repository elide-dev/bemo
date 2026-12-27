/*
 * Copyright (c) 2024-2026 Elide Technologies, Inc.
 * SPDX-License-Identifier: Apache-2.0
 */

package dev.elide.bemo.transport;

import io.netty.buffer.AbstractByteBufAllocator;
import io.netty.buffer.ByteBuf;
import io.netty.buffer.ByteBufAllocator;
import io.netty.buffer.UnpooledDirectByteBuf;
import io.netty.buffer.UnpooledUnsafeDirectByteBuf;
import io.netty.util.internal.CleanableDirectBuffer;
import io.netty.util.internal.PlatformDependent;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicLong;
import org.jspecify.annotations.Nullable;

/**
 * Direct buffers backed by Bemo's native allocator or a backend supplied by the embedding
 * application. The same backend owns each allocation from creation through release.
 *
 * <p>Buffers are unpooled in Java and may be released on any thread. Heap buffers come from {@link
 * ByteBufAllocator#DEFAULT}. Unlike {@link NativeByteBufAllocator}, allocations are not charged to
 * a transport owner and need no handle.
 *
 * <p>This allocator relies on Netty 4.2's {@code CleanableDirectBuffer} hook.
 */
public final class NativeDirectByteBufAllocator extends AbstractByteBufAllocator {
  /**
   * Native storage for one allocator. Implementations must support concurrent calls and keep the
   * storage valid until release, including when a different thread releases the buffer.
   */
  public interface Backend {
    /** Allocate a positive number of bytes. Return zero if the allocation fails. */
    long allocate(int size);

    /** Free a nonzero address exactly once with its original allocation size. */
    void free(long address, int size);

    /**
     * Return a writable direct view of exactly these bytes, positioned at zero with limit and
     * capacity equal to {@code size}. The view borrows the storage and must never free it.
     */
    ByteBuffer view(long address, int size);

    /** Bytes this backend has allocated and not yet freed. */
    long liveBytes();
  }

  private record TransportBackend(TransportNative api) implements Backend {
    TransportBackend {
      if (!api.supportsNativeAllocation())
        throw new UnsupportedOperationException("Bemo native allocation is unavailable");
    }

    @Override
    public long allocate(int size) {
      return api.nativeAllocate(size);
    }

    @Override
    public void free(long address, int size) {
      api.nativeFree(address, size);
    }

    @Override
    public ByteBuffer view(long address, int size) {
      return api.nativeView(address, size);
    }

    @Override
    public long liveBytes() {
      return api.nativeAllocatedBytes();
    }
  }

  private final Backend backend;
  private final boolean unsafe = PlatformDependent.hasUnsafe();

  /** Use a transport whose {@link TransportNative#supportsNativeAllocation()} is true. */
  public NativeDirectByteBufAllocator(TransportNative api) {
    this(new TransportBackend(api));
  }

  /** Use an application-owned backend without changing the transport or other allocators. */
  public static NativeDirectByteBufAllocator withBackend(Backend backend) {
    return new NativeDirectByteBufAllocator(backend);
  }

  private NativeDirectByteBufAllocator(Backend backend) {
    super(true);
    this.backend = Objects.requireNonNull(backend, "backend");
  }

  @Override
  protected ByteBuf newDirectBuffer(int initialCapacity, int maxCapacity) {
    return unsafe
        ? new UnsafeBuffer(this, initialCapacity, maxCapacity)
        : new SafeBuffer(this, initialCapacity, maxCapacity);
  }

  @Override
  protected ByteBuf newHeapBuffer(int initialCapacity, int maxCapacity) {
    return ByteBufAllocator.DEFAULT.heapBuffer(initialCapacity, maxCapacity);
  }

  @Override
  public boolean isDirectBufferPooled() {
    return false;
  }

  /** Live bytes reported by the backend, process-wide for Bemo's transport allocator. */
  public long nativeAllocatedBytes() {
    return backend.liveBytes();
  }

  CleanableDirectBuffer allocate(int capacity) {
    if (capacity == 0) return Empty.INSTANCE;
    long address = backend.allocate(capacity);
    if (address == 0)
      throw new OutOfMemoryError("Bemo native allocator could not provide " + capacity + " bytes");
    try {
      // Netty's NIO-backed buffers read and write through this view in big-endian order.
      ByteBuffer view = backend.view(address, capacity);
      if (!view.isDirect()
          || view.isReadOnly()
          || view.capacity() != capacity
          || view.remaining() != capacity
          || (PlatformDependent.hasDirectByteBufferAddress(view)
              && PlatformDependent.directBufferAddress(view) != address)) {
        throw new IllegalArgumentException("Invalid native allocation view");
      }
      return new Allocation(backend, address, capacity, view.order(ByteOrder.BIG_ENDIAN));
    } catch (RuntimeException | Error error) {
      backend.free(address, capacity);
      throw error;
    }
  }

  /** Native memory with exactly one free, whichever thread releases the buffer. */
  private static final class Allocation implements CleanableDirectBuffer {
    private final Backend backend;
    private final AtomicLong address;
    private final int capacity;
    private final ByteBuffer buffer;

    Allocation(Backend backend, long address, int capacity, ByteBuffer buffer) {
      this.backend = backend;
      this.address = new AtomicLong(address);
      this.capacity = capacity;
      this.buffer = buffer;
    }

    @Override
    public ByteBuffer buffer() {
      return buffer;
    }

    @Override
    public void clean() {
      long released = address.getAndSet(0);
      if (released != 0) backend.free(released, capacity);
    }

    @Override
    public boolean hasMemoryAddress() {
      return true;
    }

    @Override
    public long memoryAddress() {
      return address.get();
    }
  }

  /** Zero-capacity buffers own no native memory. */
  private enum Empty implements CleanableDirectBuffer {
    INSTANCE;

    private static final ByteBuffer BUFFER = ByteBuffer.allocateDirect(0);

    @Override
    public ByteBuffer buffer() {
      return BUFFER.duplicate();
    }

    @Override
    public void clean() {}
  }

  private static final class UnsafeBuffer extends UnpooledUnsafeDirectByteBuf {
    // The superclass treats the initial externally supplied buffer as borrowed and frees it here.
    private @Nullable CleanableDirectBuffer initial;

    UnsafeBuffer(NativeDirectByteBufAllocator allocator, int initialCapacity, int maxCapacity) {
      this(allocator, allocator.allocate(initialCapacity), maxCapacity);
    }

    private UnsafeBuffer(
        NativeDirectByteBufAllocator allocator, CleanableDirectBuffer allocation, int maxCapacity) {
      super(allocator, allocation.buffer(), maxCapacity);
      this.initial = allocation;
      setIndex(0, 0);
    }

    @Override
    protected CleanableDirectBuffer allocateDirectBuffer(int capacity) {
      return ((NativeDirectByteBufAllocator) alloc()).allocate(capacity);
    }

    @Override
    public ByteBuf capacity(int capacity) {
      ensureAccessible();
      if (capacity == capacity()) return this;
      super.capacity(capacity);
      releaseInitial();
      return this;
    }

    @Override
    protected void deallocate() {
      try {
        super.deallocate();
      } finally {
        releaseInitial();
      }
    }

    private void releaseInitial() {
      if (initial != null) {
        initial.clean();
        initial = null;
      }
    }
  }

  private static final class SafeBuffer extends UnpooledDirectByteBuf {
    private @Nullable CleanableDirectBuffer initial;

    SafeBuffer(NativeDirectByteBufAllocator allocator, int initialCapacity, int maxCapacity) {
      this(allocator, allocator.allocate(initialCapacity), maxCapacity);
    }

    private SafeBuffer(
        NativeDirectByteBufAllocator allocator, CleanableDirectBuffer allocation, int maxCapacity) {
      super(allocator, allocation.buffer(), maxCapacity);
      this.initial = allocation;
      setIndex(0, 0);
    }

    @Override
    protected CleanableDirectBuffer allocateDirectBuffer(int capacity) {
      return ((NativeDirectByteBufAllocator) alloc()).allocate(capacity);
    }

    @Override
    public ByteBuf capacity(int capacity) {
      ensureAccessible();
      if (capacity == capacity()) return this;
      super.capacity(capacity);
      releaseInitial();
      return this;
    }

    @Override
    protected void deallocate() {
      try {
        super.deallocate();
      } finally {
        releaseInitial();
      }
    }

    private void releaseInitial() {
      if (initial != null) {
        initial.clean();
        initial = null;
      }
    }
  }
}
