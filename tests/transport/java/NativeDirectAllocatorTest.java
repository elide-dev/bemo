import dev.elide.bemo.transport.FfmTransportNative;
import dev.elide.bemo.transport.NativeDirectByteBufAllocator;
import dev.elide.bemo.transport.TransportNative;
import io.netty.buffer.ByteBuf;
import io.netty.buffer.CompositeByteBuf;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicReference;

/** Netty direct buffers allocated and freed through Bemo's native allocator. */
public final class NativeDirectAllocatorTest {
  public static void main(String[] args) throws Exception {
    verify(new BackendTransport(new FfmTransportNative(Path.of(args[0]))));
  }

  public static void verify(TransportNative api) throws Exception {
    if (!api.supportsNativeAllocation())
      throw new AssertionError("binding does not expose CAP_NATIVE_ALLOC");
    var allocator = new NativeDirectByteBufAllocator(api);
    long baseline = allocator.nativeAllocatedBytes();

    // Raw ABI: aligned, writable, accounted, and invalid sizes allocate nothing.
    long address = api.nativeAllocate(4096);
    if (address == 0 || (address & 15) != 0) throw new AssertionError("unaligned allocation");
    var view = api.nativeView(address, 4096);
    // Netty's NIO-backed buffers (used when Unsafe is unavailable, as in Native Image) need
    // Java's default order; a native-order view silently byte-swaps across reallocation.
    if (view.order() != ByteOrder.BIG_ENDIAN)
      throw new AssertionError("native views must be big-endian, got " + view.order());
    view.putLong(4088, 0x0123456789abcdefL);
    if (view.getLong(4088) != 0x0123456789abcdefL) throw new AssertionError("view lost bytes");
    if (api.nativeAllocatedBytes() < baseline + 4096) throw new AssertionError("not accounted");
    api.nativeFree(address, 4096);
    api.nativeFree(0, 4096);
    if (api.nativeAllocate(0) != 0) throw new AssertionError("zero-byte allocation");

    verifyBuffers(allocator);
    var backend = new TrackingBackend(api);
    var custom = NativeDirectByteBufAllocator.withBackend(backend);
    verifyBuffers(custom);
    verifyFailures(custom, backend);
    if (allocator.nativeAllocatedBytes() != baseline)
      throw new AssertionError("custom allocator leaked native storage");
  }

  private static void verifyBuffers(NativeDirectByteBufAllocator allocator)
      throws InterruptedException {
    long baseline = allocator.nativeAllocatedBytes();
    // Growth reallocates through the native allocator and preserves contents.
    ByteBuf buffer = allocator.directBuffer(8, 1 << 20);
    if (!buffer.isDirect()) throw new AssertionError("expected a direct buffer");
    String kind = buffer.getClass().getSimpleName() + (buffer.hasMemoryAddress() ? "/address" : "");
    // A freshly allocated buffer (before any growth) must already be backed by Bemo's native
    // allocator; the initial allocation may not silently fall back to Netty's direct path.
    if (allocator.nativeAllocatedBytes() < baseline + buffer.capacity())
      throw new AssertionError("fresh direct buffer is not backed by the Bemo native allocator");
    // Write across several reallocations, checking the whole prefix after each one.
    int capacity = buffer.capacity();
    for (int index = 0; index < 4096; index++) {
      buffer.writeInt(index);
      if (buffer.capacity() != capacity) {
        capacity = buffer.capacity();
        verifyPrefix(buffer, index + 1, kind + " after growth to " + capacity);
      }
    }
    verifyPrefix(buffer, 4096, kind);
    if (allocator.nativeAllocatedBytes() < baseline + 4096 * 4)
      throw new AssertionError("grown buffer is not native");
    // Copies and composites draw from the same allocator.
    ByteBuf copy = buffer.copy(0, 64);
    CompositeByteBuf composite = allocator.compositeDirectBuffer();
    composite.addComponent(true, copy.retainedSlice(0, 32));
    composite.addComponent(true, allocator.directBuffer(16).writeLong(7).writeLong(8));
    if (composite.getLong(32) != 7) throw new AssertionError("composite lost bytes");
    composite.release();
    copy.release();
    buffer.release();

    // Zero-capacity buffers own nothing and can still grow.
    ByteBuf empty = allocator.directBuffer(0);
    empty.writeByte(1);
    empty.release();

    // Buffers allocated on one thread are released on another.
    List<ByteBuf> buffers = new ArrayList<>();
    for (int index = 0; index < 256; index++)
      buffers.add(allocator.directBuffer(1024).writeLong(index));
    // These buffers are never grown, so their storage must come from Bemo's native allocator for
    // the whole lifetime (the common request/response case); no part of them is Netty-owned.
    if (allocator.nativeAllocatedBytes() < baseline + (long) buffers.size() * 1024)
      throw new AssertionError(
          "never-grown direct buffers are not backed by the Bemo native allocator");
    var failure = new AtomicReference<Throwable>();
    var done = new CountDownLatch(1);
    Thread release =
        new Thread(() -> {
          try {
            for (int index = 0; index < buffers.size(); index++) {
              if (buffers.get(index).readLong() != index)
                throw new AssertionError("cross-thread buffer lost bytes");
              buffers.get(index).release();
            }
          } catch (Throwable error) {
            failure.set(error);
          } finally {
            done.countDown();
          }
        });
    release.start();
    done.await();
    if (failure.get() != null) throw new AssertionError(failure.get());

    if (allocator.nativeAllocatedBytes() != baseline)
      throw new AssertionError(
          "native allocations leaked: " + (allocator.nativeAllocatedBytes() - baseline) + " bytes");
    System.out.println("Netty direct buffers through Bemo's native allocator passed: " + kind);
  }

  private static void verifyFailures(
      NativeDirectByteBufAllocator allocator, TrackingBackend backend) {
    ByteBuf original = allocator.directBuffer(8).writeLong(123);
    try {
      backend.readOnly = true;
      try {
        original.capacity(64);
        throw new AssertionError("accepted a read-only view");
      } catch (IllegalArgumentException expected) {
        if (allocator.nativeAllocatedBytes() != 8 || original.getLong(0) != 123)
          throw new AssertionError("failed growth leaked storage or lost the original buffer");
      }
    } finally {
      original.release();
    }
    backend.readOnly = false;
    backend.outOfMemory = true;
    try {
      allocator.directBuffer(8);
      throw new AssertionError("accepted a null address");
    } catch (OutOfMemoryError expected) {
      if (allocator.nativeAllocatedBytes() != 0) throw new AssertionError("leaked allocation");
    }
  }

  /** Check address and size pairing independently of Bemo's process-wide accounting. */
  private static final class TrackingBackend implements NativeDirectByteBufAllocator.Backend {
    private final TransportNative api;
    private final ConcurrentHashMap<Long, Integer> allocations = new ConcurrentHashMap<>();
    private boolean readOnly;
    private boolean outOfMemory;

    TrackingBackend(TransportNative api) {
      this.api = api;
    }

    @Override
    public long allocate(int size) {
      if (size <= 0) throw new AssertionError("unexpected allocation size " + size);
      if (outOfMemory) return 0;
      long address = api.nativeAllocate(size);
      if (address == 0 || allocations.putIfAbsent(address, size) != null)
        throw new AssertionError("invalid native allocation");
      return address;
    }

    @Override
    public void free(long address, int size) {
      if (!allocations.remove(address, size)) throw new AssertionError("mismatched native free");
      api.nativeFree(address, size);
    }

    @Override
    public ByteBuffer view(long address, int size) {
      ByteBuffer view = api.nativeView(address, size);
      return readOnly ? view.asReadOnlyBuffer() : view.order(ByteOrder.LITTLE_ENDIAN);
    }

    @Override
    public long liveBytes() {
      return allocations.values().stream().mapToLong(Integer::longValue).sum();
    }
  }

  private static void verifyPrefix(ByteBuf buffer, int count, String context) {
    for (int index = 0; index < count; index++) {
      int value = buffer.getInt(index * 4);
      if (value != index) {
        var nio = buffer.internalNioBuffer(index * 4, 4);
        throw new AssertionError(
            "growth corrupted payload ("
                + context
                + "): int "
                + index
                + " of "
                + count
                + " reads "
                + value
                + " via ByteBuf, "
                + nio.getInt(nio.position())
                + " via NIO view");
      }
    }
  }
}
