# Comparing a released compiler with a local rebuild

Use the source commit and build commands in the release's `BUILD-INFO.md`. Verify
the download using the release's published checksums separately. Then compare
your locally rebuilt compiler with the one in the package:

```sh
python3 tools/release/compare_compiler.py rattle-x86_64-linux.tar.xz rattle/build/rattle
```

Older Linux `.tar.gz` packages work too. For Windows, give the `.zip` and the
rebuilt `rattle.exe` instead.
The tool reads the package without extracting or running it. It reports **same**
(exit 0), the first differing byte counting from zero (exit 1), or a usage,
file, or archive error (exit 2). It compares the compiler binary, not the
whole package, and does not establish that the package is authentic or verified.

Separately, `bazel test //tests/reproducibility:reproducibility_test` in
`rattle/` builds the same three fixture crates at 1 and 32 threads from two working
folders, with a copy of the core library sources in each folder. The `high`
fixture exceeds the compiler's size limit for staying on one thread, so the
32-thread build allows work to be shared within a user crate. Paths stay fixed
when comparing thread counts. This is a CI regression check, not a second
machine's bootstrap. See issue [#141](https://github.com/rattle-foundation/rattle/issues/141)
for that separate requirement.
