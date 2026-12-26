# Rattle @VERSION@ for Apple silicon

This is an experimental compiler for macOS 15 or later. Builds skip proofs.
Keep the compiler, its dynamic library and the seven source crates together
(about @SIZE@ MB unpacked).

From the unpacked directory, check the files and build a program.

```sh
shasum -a 256 -c SHA256SUMS
./rattle --version
./build.sh hello.rt hello
./hello
```

Expect `Hello from Rattle on macOS`. For a project, use Python 3.11 or newer and
the included `cargo-rattle` script.

```sh
package="$PWD"
python3 ./cargo-rattle new demo
cd demo
python3 "$package/cargo-rattle" run --compiler "$package"
```

See `BUILD-INFO.md` for the compiler and library hashes.
[Source at @SHORT@](https://github.com/rattle-foundation/rattle/tree/@COMMIT@).
