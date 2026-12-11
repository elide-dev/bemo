# December 2026 dependency refresh

This refresh moves Bemo to the current release cycle shared with its downstream
consumers: the same GraalVM distribution, native toolchain, Myna release, and
Netty line. It also supersedes the open Dependabot PRs #98, #100, #101, #102,
#103, and #104.

## Dependency changes

| Component | Previous | Updated |
| --- | --- | --- |
| GraalVM SDK and Native Image | 25.5.5-elide.24 | 25.6.0-elide.11 |
| Elide native toolchain | 2026.11.1 (LLVM 23.1.4) | 2026.12.2 (LLVM 23.1.6) |
| Myna | 0.8.0 (`42d7ab4`) | 0.25.0 (`39899e1`) |
| Elide | 1.6.2 | 1.6.4 |
| Rust nightly | 2026-10-09 | 2026-12-09 (LLVM 23.1.7) |
| Netty | 4.2.19.Final | 4.2.22.Final |
| netty-tcnative | 2.0.84.Final | 2.0.87.Final |
| Ktor | 3.6.1 | 3.6.2 |
| Kotlin | 2.4.21 | 2.5.0 |
| Spring Framework | 7.0.10 | 7.1.0 |
| Spring Boot | 4.1.2 | 4.2.0 |
| Reactor | 3.8.8 | 3.9.0 |
| Micronaut (example) | 4.10.30 | 4.10.38 |
| Error Prone | 2.51.0 | 2.53.0 |
| NullAway | 0.14.3 | 0.14.4 |
| Checker Framework | 4.3.0 | 4.5.0 |
| dataflow-nullaway | 4.2.3 | 4.5.0 |
| EISOP dataflow | 3.49.5-eisop1 | 3.55.1-eisop1 |
| JaCoCo | 0.8.15 | 0.8.16 |
| google-java-format | 1.28.0 | 1.37.0 |
| zlib-rs | 0.6.7 (fork) | 0.6.9 (crates.io) |
| ntex-httparse | 2.2.0 (fork) | 2.4.2 (fork) |
| Rustls | 0.23.46 | 0.23.48 |
| h2 | 0.4.20 | 0.4.21 |
| http | 1.5.0 | 1.6.0 |
| flate2 | 1.1.10 | 1.1.11 |
| crc32fast | 1.5.3 | 1.5.6 |
| codspeed-criterion-compat | 5.0.2 | 6.1.0 |
| cargo-nextest / llvm-cov / fuzz / codspeed | 0.9.135 / 0.8.7 / 0.13.1 / 5.0.2 | 0.9.152 / 0.9.4 / 0.13.2 / 6.1.0 |
| cargo-deny / hk / pkl | 0.20.2 / 1.55.0 / 0.32.1 | 0.22.3 / 2.16.0 / 0.33.1 |
| Gradle (examples) | 9.5.1 | 9.9.4 |

GraalVM and toolchain archive digests match the published release digests. All four Cargo
lockfiles were refreshed. CI actions take #100's pins.

### Forks

- **zlib-rs.** Upstream merged the teardown fix (trifectatechfoundation/zlib-rs#555)
  and released it in 0.6.9, so the `jlucaso1` fork pin and its `deny.toml` source
  allowance are gone. `tools/test_git_dependency.py` now asserts a single
  crates.io provider at the exact pin.
- **ntex-httparse.** This moves to `elide-tools/ntex-httparse@elide-2.4.2`, which is
  upstream 2.4.2 plus the AVX-512 scanner commit. The external consumer test
  checks this pin too.
- **compio.** The fork pin is unchanged and remains the latest release.

## Behavior and code changes

- **Chunk sizes.** httparse 2.4.2 rejects whitespace between a chunk size and
  CRLF, following RFC 9112. Bemo used to cut the line at `;` and pass the size
  with that whitespace, so `1 ;ext` failed. Bemo now drops the whitespace with
  the extension. A chunk size followed by whitespace and then CRLF is rejected,
  and a regression test covers both cases.
- **Netty 4.2.21+ write completions.** Starting in 4.2.21, `SslHandler` suspends
  wrapping while encrypted writes are pending, and resumes from a write-promise
  listener. Bemo advances `ChannelOutboundBuffer` from its native completion
  handler, which runs outside Netty's `flush0` re-entry guard. The resumed flush
  could therefore send inline and remove entries while the outer `removeBytes`
  was still walking them, and Netty's assertion failed. `NativeStreamChannel` now
  defers `doWrite` while it advances the buffer, then resumes writing.
  `NativeSslEngineTest` failed every time under 4.2.21 and 4.2.22 before the fix.
  After it, 20 consecutive runs passed.
- **Myna 0.25.** The generator emits `BemoNativesDirectives`, which embeds
  `seam.h` plus a `@CConstant` fingerprint check, and `@CStruct` records. The
  hand-written `View` and `ReceiveOutput` structs are replaced by the generated
  records. Event callback arguments are declared `access=read`, matching the
  `const` pointers in the public headers and Rust exports. `tools/seam.py`
  generates and checks both Java files.
- **Error Prone.** Error Prone excludes only `BemoNativesDirectives.java`. Myna
  emits a single-argument `String.join` when `seam.h` fits in one piece, which
  triggers `StringJoin`. The binding class itself stays checked.
- **Clippy.** The 2026-12-09 nightly adds `unnecessary_box_pin` and
  `new_instead_of_clear`. Test-only handshakes use `pin!`, and the
  span-recycling path keeps its intent of releasing oversized storage.
- **hk.** `hk.pkl` amends hk 2.16.0 and evaluates again, so the pre-commit
  hook runs `make check`. That exposed a latent bug: git exports
  `GIT_INDEX_FILE` and `GIT_DIR` to hooks, and they redirected `tools/seam.py`'s
  git calls away from the Myna checkout, which then looked dirty. Those calls,
  and the temporary repositories in `tools/test_seam.py` and
  `tools/test_git_dependency.py`, now drop git's repository-local environment
  variables, so hook-driven checks cannot write to the enclosing repository.
- **Examples.** The example POMs now pin Bemo 0.5.0. They had drifted to 0.3.0
  and 0.4.0. release-please bumps their `bemo.version` from now on.

## Validation

Passed on macOS ARM64:

- `make build` and `make check`, which includes format verification, Error Prone, NullAway, Checker, `cargo deny`, and the stale-seam check.
- `make test`: 388 Rust tests, fuzz-corpus replay, and every JVM/FFM contract.
- `make test-native-image`: all executables built and passed on the checksummed `25.6.0-elide.11` distribution.
- `python3 tools/test_git_dependency.py`: the external revision-pinned Cargo consumer passed.
- `cargo clippy` across the root, fuzz, and embedder workspaces, and each compression-probe backend.
- `hk validate` with hk 2.16.0.

Linux execution remains CI's qualification scope.
