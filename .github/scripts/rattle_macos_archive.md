# Check a Rattle download on Apple silicon

The [Mac workflow](../workflows/rattle-macos-ci.yml) packs the compiler and
dynamic library it already builds. A second Mac downloads the archive and
the verifier separately. That job has no source checkout. Its inputs are
CI artifacts, and the workflow publishes no release.

## Run the same check

Use macOS 15 or later, the Xcode command line tools and native Python 3.11
or newer. Choose a trusted run. Download and unzip the
`rattle-aarch64-macos` and `rattle-macos-verifier` artifacts into a new
folder. Keep the inner tarball compressed. From that folder, run

```sh
python3 -E -s -B rattle_macos_archive.py rattle-aarch64-macos.tar.gz --report result.json
```

For a release, provide the tarball and its matching `.sha256`, and use
`rattle_macos_archive.py` and `rattle_macos_cases.py` from the same revision.
Pass `--commit` with the full source commit and `--sha256` with an independently
recorded tarball digest, as CI does. The adjacent checksum alone can catch a
damaged download. It cannot authenticate the publisher. The check executes
the downloaded tools under your account.

The verifier checks Python and looks for Clang with `xcrun`. It puts a
simulated browser quarantine mark on a disposable copy of the checked
archive, extracts with macOS tar and runs the documented checksum command.
The compiler and library must both carry the mark. The packaged `doctor`
must report the download and skip launching the compiler. This checks the
quarantine diagnostic. It does not automate Safari, Gatekeeper dialogs or
user approval. No attributes on the original download are changed.

For build and run, the verifier uses a separate, clean extraction of the
same trusted bytes in a fresh temporary folder. It gives the programs a
new home, a system-only search path and no inherited compiler overrides.
It checks every file, the embedded version, arm64 architecture, deployment
target, ad hoc signatures and how the compiler finds the dynamic library.
It runs the packaged example, creates and rebuilds a project, checks the
compiler's response to bad edits and compares incremental results to a fresh
optimized build. The commands must report the Mac proof limit. No executable
is proved by these tests.

## Read the report

Exit status zero means the checks passed. CI retains `mac-report.json` in
`rattle-macos-archive-report`, including on verification failure. Schema 1
records the last phase, package hashes and identity, machine, command names,
elapsed milliseconds and exit codes. Three commands are expected to fail,
diagnosing quarantine, running an ill-typed project and asking for a proof. Their diagnostics must
match. An unexpected result ends the check with `status` set to `failed`.

Startup measures `rattle --version`. Compilation measures `build.sh` building
the shipped example from source to a new output each time. Each measurement
discards one warmup, then takes the median of five samples. Each executable
must run and produce the expected output. Execution and signature checks
are timed separately. These are warm filesystem measurements.

CI uses broad median limits of one second for startup and one minute for builds
to catch stalls on shared runners. For a tighter comparison, repeat on an
idle Mac using a previous passing report.

```sh
python3 -E -s -B rattle_macos_archive.py rattle-aarch64-macos.tar.gz \
    --baseline previous.json --samples 7 --report candidate.json
```

The schema, CPU model, architecture, macOS version and example hash must
match. The tighter check fails when a median exceeds the baseline by both
50% and the noise allowance (20 ms for startup, 500 ms for compilation).
The absolute ceilings still apply. These thresholds are initial budgets.
Keep the raw samples when reporting a slowdown.
