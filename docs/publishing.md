# Maven and Cargo delivery

## Consume a release

Use **0.3.0** from Maven Central with JDK 22+ and Netty 4.2. The
[installation guide](installation.md) contains complete Maven and Gradle launch
commands, expected responses, platform selection, and compatibility limits.
Qualified classifiers are `linux-x86_64-gnu` (glibc 2.39/Linux x86-64) and
`osx-aarch64` (macOS 15/ARM64). Netty TLS requires the classpath.
The repository's JDK 25/Elide/Rust toolchain is for contributors.

| Artifact | Contents |
| --- | --- |
| `dev.elide.bemo:bemo-api` | Java boundary interface and JSpecify nullness annotations |
| `dev.elide.bemo:bemo-ffm` | FFM adapter; depends on `bemo-api` (which exposes JSpecify) |
| `dev.elide.bemo:bemo-netty` | Stock Netty channels, buffer allocator, event-loop and TLS adapters |
| `dev.elide.bemo:bemo-native-image` | C API adapter; API dependency and provided GraalVM SDK dependencies |
| `bemo-ffm:<platform>` classifier | Cargo shared library, C header, and license notices |
| `bemo-native-image:<platform>` classifier | Cargo static library, C header, and license notices |

Every Java artifact includes its POM, sources, and Javadoc. Native classifiers
use `META-INF/native/<platform>/`. Add both the base FFM JAR and the shared-library
classifier JAR to the runtime classpath. For example, on Linux glibc x86-64:

Define `<bemo.version>0.3.0</bemo.version>` inside your project’s `<properties>`.
Add these entries inside `<dependencies>`:

```xml
<dependency>
  <groupId>dev.elide.bemo</groupId>
  <artifactId>bemo-netty</artifactId>
  <version>${bemo.version}</version>
</dependency>
<dependency>
  <groupId>dev.elide.bemo</groupId>
  <artifactId>bemo-ffm</artifactId>
  <version>${bemo.version}</version>
</dependency>
<dependency>
  <groupId>dev.elide.bemo</groupId>
  <artifactId>bemo-ffm</artifactId>
  <version>${bemo.version}</version>
  <classifier>linux-x86_64-gnu</classifier>
  <scope>runtime</scope>
</dependency>
```

`new dev.elide.bemo.transport.FfmTransportNative()` selects and extracts the
library automatically. The metadata binding in `dev.elide.bemo.ffm` supports
the same no-argument constructor. Explicit `Path` constructors remain available.
See [native loading](native-loading.md) for overrides and class-loader behavior.

## Static linkage

Cargo builds **both** a shared and a static library on every release build:
`libbemo_ffi.so`/`.dylib` (Windows `bemo_ffi.dll`) and `libbemo_ffi.a`
(Windows `bemo_ffi.lib`). The static archive is published separately as
`dev.elide.bemo:bemo-native-image:<version>:<platform>`; it is not an import
library for the shared binary. Both `bemo.h` and `elide_transport.h` are included.
There is no dependency on the FFM classifier for static consumers.

Extract `META-INF/native/<platform>/` from that classifier JAR and give Native
Image `-H:CLibraryPath=<directory>` and
`--native-compiler-options=-I<directory>`. Resolve that directory to an absolute
path (for example `native_dir="$PWD/archive/META-INF/native/osx-aarch64"`),
because the C compiler runs from a temporary working directory. Use the base `bemo-native-image` and
`bemo-api` JARs and the GraalVM SDK at build time. Its `@CLibrary(requireStatic =
true)` binding selects the archive. The linked executable needs no Bemo shared
library or runtime resource extraction. This statically links Bemo; it does not
promise a fully static libc/JDK executable.

A small [release archive probe](../examples/native-probe) downloads 0.3.0 from
Central, compiles Java, links the published archive, checks the ABI, and exercises
buffer and driver ownership. With GraalVM compatible with SDK 25.3.4.1,
`javac`, `native-image`, `jar`, `curl`, and a C/linker toolchain on PATH:

```sh
cd examples/native-probe
sh verify.sh linux-x86_64-gnu
# On Apple Silicon instead:
sh verify.sh osx-aarch64
```

Run only the command matching the current host. Expect `ownership probe passed`.
No Rust, Elide, or Python is required. This is an archive/ownership check, not
an HTTP server. [Launch validation](launch-validation.md) records the tested
Native Image toolchain and platform results.

For a C consumer on Linux, link the extracted archive explicitly, after the
consumer object, and include `-ldl -lpthread -lm`. Platform system libraries are
still required. `python3 tools/verify_package.py` compiles and executes a C
consumer using only the packaged archive and packaged headers, checking both
metadata and transport ownership operations. `make test-native-image` separately
checks the complete statically linked Java transport contracts.

The Maven group is `dev.elide.bemo` and the repository is `elide-dev/bemo`.
Stable releases are available on Maven Central without authentication.
Use `mavenCentral()` in Gradle; Maven includes Central by default.
Snapshots are available from GitHub Packages at
`https://maven.pkg.github.com/elide-dev/bemo` and require authentication.
Qualification targets glibc 2.39/Linux x86-64 and macOS 15/ARM64;
packaging verifies binary requirements and CI runs consumers on those builders.

## Maintainer staging

`make package` stages `build/maven/dev/elide/bemo/` and a platform-specific unsigned
ZIP. `python3 tools/verify_package.py` checks metadata, hashes, class version,
runtime isolation, and loading the packaged native library. This is local
staging; no task uploads or publishes anything.

## GitHub Packages snapshots

After a main push passes verification, `job.packages.yml` downloads the tested
Linux and macOS bundles from that same run and verifies their build attestations.
It merges their Maven repositories, requiring common Java artifacts to be
identical, and publishes all four modules with sources, Javadocs, and both native
classifiers. Maven's pinned deploy plugin only uploads existing artifacts; Cargo
and Elide continue to own all compilation and JAR generation. Publication then
downloads every POM and JAR and checks it against the verified staged bytes.

Snapshot versions publish on verified main pushes using Maven's timestamped
snapshot metadata. Stable versions publish only from the main revision identified
by their release tag; later development commits do not overwrite that version.
The publishing job follows the GitHub release job and uses the release environment
and `GITHUB_TOKEN` with `packages: write`. PR verification receives no publishing
credentials. Stable releases also publish to Maven Central through the separate Central job described below.

For snapshots, consumers add this repository alongside Central:

```xml
<repository>
  <id>github</id>
  <url>https://maven.pkg.github.com/elide-dev/bemo</url>
  <snapshots><enabled>true</enabled></snapshots>
</repository>
```

GitHub's Maven registry requires authentication for public packages too. Configure
the matching server in Maven settings using a classic token with `read:packages`,
or use a workflow token granted access to this package:

```xml
<server>
  <id>github</id>
  <username>${env.GITHUB_USER}</username>
  <password>${env.GITHUB_TOKEN}</password>
</server>
```

See [GitHub's Maven registry documentation](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-apache-maven-registry)
for authentication and repository access.

## Maven Central

Use the Central Publisher Portal API, keeping Cargo and Elide as the producers
of the artifacts. The retired OSSRH endpoints and a Maven compilation lifecycle
are unnecessary here. `tools/publish_central.py` reuses the checked platform
merge, signs the existing artifacts, and exposes separate `prepare`, `upload`,
`status`, `publish`, and `verify` operations. See the
[Publisher API](https://central.sonatype.org/publish/publish-portal-api/).

Before the first release, a maintainer must verify the `dev.elide.bemo` namespace
(or an owning parent namespace) in the Portal, generate a Portal user token,
and make the signing key's public key available on a
[Central-supported key server](https://central.sonatype.org/publish/requirements/gpg/).
Keep the private signing key and token outside the repository and PR workflows.
The Portal token is distinct from a GitHub Packages token.

### Publish an existing release

Central publication uses the bytes from an **immutable GitHub release**. Choose
its stable version; a newer development checkout does not replace that release's
artifacts. To include unreleased code, create a new GitHub release first.

```sh
central_version=0.2.0
python3 tools/publish_central.py fetch --version "$central_version" \
  --source build/central/release
python3 tools/publish_central.py prepare --version "$central_version" \
  --source build/central/release --key "$BEMO_SIGNING_KEY" --without-thinlto
```

`fetch` checks the published release's immutability, resolves its source tag,
verifies GitHub asset digests and the Sigstore-signed checksum list, and verifies
both platform build attestations against that exact main-source commit and
hosted build workflow. It records the release URL, commit and checksums in
`build/central/release/central-release.json`. It does not compile or rebuild.

The original `0.2.0` release has ordinary native classifiers, without ThinLTO.
`--without-thinlto` prepares that historical layout. Omit it for newer releases
with ThinLTO; incomplete classifier pairs are rejected. The default package
build and GitHub Packages publisher continue to require ThinLTO classifiers.

`prepare` merges both platforms, rejects differing common files, signs and
verifies every POM/JAR, regenerates MD5/SHA-1/SHA-256/SHA-512 checksums, and writes
`build/central/bemo-<version>-central.zip` with `dev/` at its root. It requires
no Portal credentials. The PGP key fingerprint is selected with `--key`; local
GPG uses its agent/pinentry. In automation, `BEMO_PGP_PASSPHRASE` supplies the
passphrase to GPG through standard input, never command arguments.

Set `CENTRAL_TOKEN_USERNAME` and `CENTRAL_TOKEN_PASSWORD` from a **Central Portal
user token**, then upload and wait for validation:

```sh
python3 tools/publish_central.py upload --version "$central_version"
# Save the returned UUID as BEMO_DEPLOYMENT_ID.
python3 tools/publish_central.py wait --deployment "$BEMO_DEPLOYMENT_ID" --state VALIDATED
python3 tools/publish_central.py publish --deployment "$BEMO_DEPLOYMENT_ID"
python3 tools/publish_central.py wait --deployment "$BEMO_DEPLOYMENT_ID" --state PUBLISHED
python3 tools/publish_central.py verify --version "$central_version"
```

Uploads use `USER_MANAGED`; `publish` requires `VALIDATED`. `wait` reports Portal
validation errors and times out after 30 minutes by default (`--timeout` adjusts
that limit). `status` remains available for one-shot checks. Final verification
compares every public POM/JAR with the signed bundle. Preserve the ZIP,
`central-release.json` and deployment UUID together. A published version is
immutable; a successful publication POST is not proof that consumers can resolve
it. Use `--bundle` to select a saved ZIP explicitly.

### GitHub Actions

Release Please's merged release PR runs main verification, builds and attests
both platforms, and publishes an immutable GitHub release. The main workflow
then calls [Publish Maven Central](../.github/workflows/on.central.yml) with the
version selected from that tested source revision. Ordinary development pushes,
snapshots, and PR verification do not publish to Central. GitHub Packages runs
alongside Central after the GitHub release completes.

The same workflow can be dispatched from `main` to publish or recover an
existing immutable release:

```sh
gh workflow run on.central.yml --ref main -f version=0.2.0
```

Configure these in the protected GitHub `release` environment:

| Setting | Type | Contents |
| --- | --- | --- |
| `CENTRAL_TOKEN_USERNAME` | Secret | Portal token username |
| `CENTRAL_TOKEN_PASSWORD` | Secret | Portal token password |
| `BEMO_PGP_PRIVATE_KEY` | Secret | ASCII-armored private signing key |
| `BEMO_PGP_PASSPHRASE` | Secret | Signing-key passphrase; empty for an unprotected key |
| `BEMO_SIGNING_KEY` | Variable | Full signing-key fingerprint |

The workflow authenticates the release artifacts and signs them, then calls
`tools/publish_central.py deploy`. It checks for an existing Central version
first and verifies every artifact rather than uploading it again. New versions
use a user-managed deployment: wait for validation, check the expected module
coordinates, request publication, wait for `PUBLISHED`, then verify the public
bytes. A local `deployment.json` records the UUID and artifact hashes before
polling, so interrupted validation can resume without another upload. It preserves the signed bundle, source
manifest, deployment record and state reports as `central-<version>-<run-id>` for
90 days, including on failure. It deletes the imported private key afterward.
PR and main verification do not receive these credentials or run this job.

If validation or publication fails after upload, dispatch Publish Maven Central
on main with the same version and the previous run ID in `resume_run`. The job
restores only the deployment record from a completed main push or manual
Central run. It checks the recorded POM and JAR hashes against a fresh bundle
from the immutable release before resuming. A missing record fails the job.

For local recovery, download the saved evidence
and rerun `deploy` with its signed ZIP and sibling `deployment.json`, or use
`status`, `wait`, and `publish` with the saved UUID. A retry of the original
main release revision can recover Central after GitHub publication: the release
job exposes its version while skipping edits to the already immutable release. Namespace verification and a valid Portal token remain account setup
requirements; the workflow cannot establish namespace ownership on your behalf.

GitHub release Sigstore signatures authenticate the staged ZIPs and provenance;
they do not replace Central's per-POM/JAR PGP signatures. See
[artifact requirements](https://central.sonatype.org/publish/requirements/),
[Portal bundle layout](https://central.sonatype.org/publish/publish-portal-upload/),
and [release automation](releases.md).

Native Image additionally stages `<platform>-thinlto` classifiers. Their
archive, target contracts, and manifest are verified from the staged JAR through
a real ThinLTO ownership consumer. Cross-platform merging and deployment include
these variants alongside the ordinary classifiers; common Java artifacts stay
platform-independent. Staging requires LLVM/Clang/LLD compatible with the pinned
Rust compiler. See [generated seams](generated-seam.md).
