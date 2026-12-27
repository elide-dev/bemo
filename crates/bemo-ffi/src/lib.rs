//! The single C boundary consumed by FFM and Native Image.
//! No JVM, JNI, GraalVM, or Elide runtime dependency belongs here.

#![deny(missing_docs)]

#[cfg(not(target_pointer_width = "64"))]
compile_error!("Bemo's ABI requires a 64-bit target");

use std::ffi::c_void;

/// Return the C ABI version before resolving version-specific symbols.
#[unsafe(no_mangle)]
pub extern "C" fn bemo_abi_version() -> u32 {
  bemo::ABI_VERSION
}

/// Return implemented data-plane capability bits.
#[unsafe(no_mangle)]
pub extern "C" fn bemo_capabilities() -> u64 {
  bemo::CAPABILITIES
}

/// Allocate `size` uninitialized bytes, aligned to at least 16, from the transport's allocator.
/// Returns null for zero, sizes over 2^31 - 1, or allocation failure. Any thread may call this.
#[unsafe(no_mangle)]
pub extern "C" fn bemo_alloc(size: u64) -> *mut c_void {
  bemo::abi::bemo_alloc(size)
}

/// Free memory returned by `bemo_alloc` with the same size; null is ignored.
///
/// # Safety
/// `pointer` must come from `bemo_alloc` with this `size`, be freed once, and not be used after.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bemo_free(pointer: *mut c_void, size: u64) {
  // SAFETY: The caller upholds bemo_free's contract, which bemo::abi::bemo_free shares.
  unsafe { bemo::abi::bemo_free(pointer, size) }
}

/// Bytes currently allocated through `bemo_alloc` and not yet freed, process-wide.
#[unsafe(no_mangle)]
pub extern "C" fn bemo_alloc_live() -> u64 {
  bemo::abi::bemo_alloc_live()
}

/// Decode an unpadded HTTP/2 DATA header, or return zero for the caller's general decoder.
///
/// # Safety
/// For non-null `data` and `length >= 9`, the first nine bytes must be readable during the call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bemo_http2_data_header(data: *const u8, length: u64) -> u64 {
  // SAFETY: The caller upholds the same borrowed-input contract as the core.
  unsafe { bemo::abi::bemo_http2_data_header(data, length) }
}

#[cfg(test)]
mod tests {
  use super::*;

  #[test]
  fn boundary_matches_core() {
    assert_eq!(bemo_abi_version(), bemo::ABI_VERSION);
    assert_eq!(bemo_capabilities(), bemo::CAPABILITIES);
  }

  #[test]
  fn http2_data_header_is_a_non_consuming_probe() {
    let mut header = [0xab, 0xcd, 0xef, 0, 1, 0x92, 0x34, 0x56, 0x78];
    for flags in 0..=u8::MAX {
      header[4] = flags;
      // SAFETY: The local array contains exactly one header and no payload.
      let decoded = unsafe { bemo_http2_data_header(header.as_ptr(), 9) };
      let expected = match flags {
        0 => 0x00ab_cdef_1234_5678,
        1 => 0x00ab_cdef_9234_5678,
        _ => 0,
      };
      assert_eq!(decoded, expected);
    }
    for length in 0..9 {
      // SAFETY: Short inputs must not be dereferenced.
      assert_eq!(unsafe { bemo_http2_data_header(std::ptr::dangling(), length) }, 0);
    }
  }
}

mod guard;
mod transport;
