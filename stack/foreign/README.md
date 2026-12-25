# foreign

The calls into other languages that the stack needs and plain Rust cannot make. Each is one module with its
declarations, its `unsafe` blocks with their `SAFETY` comments, and safe functions around them; the crates that use it
stay free of `unsafe`. It comes before the
crates that use it in `test.sh`, uses no other crate, and has no dependency.

| Module | What | Notes |
|---|---|---|
| `prng` (Windows only) | `process_prng(buf) -> bool` | `ProcessPrng` of `bcryptprimitives.dll`: one call fills the whole buffer; `true` unless the system says 0. An empty buffer is `true` with no call. Windows 8 or later, by the page |
| `webview` (macOS only) | `run(app, program) -> Result<(), Error>`, `quit()` | Windows with the system's web view (AppKit and WebKit, through the Objective-C runtime). `program` answers every request of their pages, hears what happens to them, which item of a menu was chosen and which shortcut of the whole system was pressed (`webview::hotkey`, through Carbon, which is loaded when the first is asked for), and says what to do with them and with the menus (`Act`, `webview::menu`); `app.follow` says which links they may follow. The main thread only; any other gets an error |
| `platform` (macOS only) | `badge(label)`, `declared(key)`, `media_status(media)`, `ask_media(media)` | The Dock icon's label, whether `Info.plist` has a reason, and the permission for the camera and the microphone. `ask_media` is refused without that reason |

On any other system the crate is empty.

`ProcessPrng` is declared with `#[link(name = "bcryptprimitives", kind = "raw-dylib")]`, so `rustc` writes the import
itself: no import library, no build script, no dependency. It is what Rust's own `std` takes its random keys from.
[`crypto::random`](../crypto/README.md#random-bytes) is its only user, and decides what a failure means (an error and a
zeroed buffer): this crate has no logic of its own to get wrong.

`webview` opens the two frameworks with `dlopen` when `run` is called. They are not linked, because every program that
uses `crypto` links this crate too. So does `platform`. Their only user is [`ui-desktop`](../ui-desktop/README.md), which decides what to answer.

## Tests

`stack\test.ps1 foreign` on Windows: an empty buffer, nine sizes up to 70,000 bytes (every 4 KiB must hold a nonzero
byte, and the end must be written), two fills that differ, and a fill of 33 MiB in one call with about half of its bits
set. That last check finds a broken source (zeros, a pattern), nothing finer. On macOS,
`stack/test.sh foreign`: a window off the main thread is refused, and what it was given is dropped; the window itself is
tested by `stack/ui-desktop/test.py`. Outside an app `platform` finds no reason and asks nothing, and leaves the Dock icon
alone without a window; `stack/ui-desktop/native.py` uses it in an app. On Linux the crate has no code, so its test binary has no tests. Nothing here is
proved.
