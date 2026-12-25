# ui-desktop

Desktop windows for [`ui-state`](../ui-state/README.md) apps.
The app runs in the program itself as native code, with files, threads and sockets at hand, and the system's own web
view shows it. No browser is bundled, nothing is compiled to WebAssembly and no port is opened.

**macOS only for now.** On Windows and Linux the crate builds and `run` answers `Err(Error::Unsupported)`.

```rust
fn main() -> Result<(), ui_desktop::Error> {
    let window = Config::new("Counter").size(420.0, 240.0);
    ui_desktop::run::<Counter>(&window, || 0)
}
```

`Counter` is an ordinary app: the one in [examples/counter.rs](examples/counter.rs) would run in a browser through
[`ui-web`](../ui-web/README.md) with only its `main` changed. To run it:

```sh
STACK_OUT=/tmp/desktop stack/test.sh ui-desktop
cd /tmp/desktop && rustc --edition 2024 -L . --extern ui=libui.rlib --extern ui_state=libui_state.rlib \
  --extern ui_desktop=libui_desktop.rlib PATH/TO/stack/ui-desktop/examples/counter.rs && ./counter
```

| Setting | What |
|---|---|
| `Config::new(title)` | 800 by 600 points, resizable. The title is also the program's name in its menu |
| `size`, `min_size`, `resizable` | Of the page, without the title bar |
| `title_bar(false)` | No title bar and no buttons: a popup, or a page that draws its own |
| `position(x, y)` | From the top left of the main screen; near its middle otherwise |
| `child(true)` | For `open`: stays in front of the window that opens it, moves with it and closes with it, as a dialog does |
| `head(html)` | Styles, scripts and links for the page's `<head>`. Not escaped: never text from a user |
| `asset(path, type, bytes)` | A file the page loads at `path`, kept in the program with `include_bytes!`. Write spaces and accents as they are |
| `visible(false)` | Runs the page with no window on the screen, for a test |
| `quit()` | Closes every window from a handler; `run` returns |

## More windows

`open` starts another app in a window of its own, from a handler of an app that runs in one. Each has its own state;
`run` returns when the last one is closed.

```rust
("settings", _) => {
    let main = ui_desktop::this().unwrap();
    let config = Config::new("Settings").size(320.0, 200.0).child(true);
    state.settings = Some(ui_desktop::open::<Settings>(&config, move || SettingsState::new(main)).unwrap());
}
// On the root element: "data-on-window-closed" and "data-on-window-message", both naming "window".
("window", event) => match WindowEvent::read(&event) {
    Some(WindowEvent::Message { text, .. }) => state.theme = text,
    Some(WindowEvent::Closed { .. }) => state.settings = None,
    _ => {}
},
```

| On a `Window` | What |
|---|---|
| `set_title`, `set_size`, `set_position` | Points, of the page and from the top left of the main screen |
| `set_zoom(factor)` | 1 is the page's own size; between 0.1 and 10 |
| `set_on_top`, `set_full_screen`, `set_minimized`, `focus` | A window that is not `visible` ignores the last three |
| `send(text)` | Hands text to the app in that window |
| `ask_to_close()` | What its close button does, for a page that draws its own |
| `close()` | Closes it without asking |

They are done after the handler's answer, in order. A window that is gone by then is left alone.

| Listener on the app's root element | `WindowEvent` |
|---|---|
| `data-on-window-resize`, `data-on-window-move` | `Resized { width, height }`, `Moved { x, y }` |
| `data-on-window-focus`, `data-on-window-blur` | `Focused`, `Blurred` |
| `data-on-window-close` | `CloseAsked`: the user wants to close it, and `Control::prevent_default` keeps it open |
| `data-on-window-closed` | `Closed { window }`: one that this app opened is gone, and its state is dropped |
| `data-on-window-message` | `Message { from, text }` |
| `data-on-menu` | `Menu { item }`: the user chose the item with this name, in a menu this app set or showed |
| `data-on-shortcut` | `Shortcut { name }`: the user pressed the keys this app registered under this name |
| `data-on-shortcut-refused` | `ShortcutRefused { name, why }`: they do not work, and the app holds nothing under this name |

An event that comes before the window's app has started waits for it; one that comes while the page is being replaced by
another is lost. A window whose app has not started, or did not answer the last time it was asked, closes at once.

## Menus and a tray icon

A menu is a value. An app makes it again whenever what it shows changes, in a handler or in a
[`reactive`](../ui-state/README.md) effect that reads the signals; setting the menu that is there already does nothing.

```rust
graph.effect(move |cx| {
    let save = Item::new("Save", "save").shortcut(&command_s).unwrap().enabled(*cx.read(dirty)?);
    menu::set_menus(vec![Menu::new("File").item(save), Menu::edit(), Menu::window()]);
    None
});
// On the root element: "data-on-menu", naming "menu".
("menu", event) => if let Some(WindowEvent::Menu { item }) = WindowEvent::read(&event) { state.choose(&item) },
```

| In `menu` | What |
|---|---|
| `Menu::new(title)` | `item`, `separator` and `menu`, for a menu inside it, add to its end |
| `Item::new(label, name)` | `shortcut` for keys that work while the program is in front, `enabled`, `checked` |
| `Menu::edit()`, `Menu::window()` | What macOS does itself: copy and paste, minimize and close. The bar has these two until it is set |
| `set_menus(menus)` | The menu bar, after the program's own menu. One for the program: the last app that set it hears of its items |
| `set_tray(Some(Tray::new(title, menu)))` | An icon in the system's menu bar. `image` takes the bytes of a PNG, of which macOS uses the shape |
| `show_menu(menu)` | A menu at the pointer, for `data-on-contextmenu` with `Control::prevent_default` |
| `choose(name)` | Chooses an item as the user would, for a test. One that is not enabled does nothing |

Leave `Menu::edit()` out and Command-C does nothing in a text field. When the window whose app set them closes, the bar
has its first menus again and the tray icon goes.

## Shortcuts that work in every program

An app can ask for keys that reach it whatever program is in front. For keys that work only while this program is in
front, give an item of a menu a `shortcut`.

```rust
shortcuts::register("find", &Shortcut::new("k", COMMAND_SHIFT))?;
// On the root element: "data-on-shortcut" and "data-on-shortcut-refused", both naming "shortcut".
("shortcut", event) => match WindowEvent::read(&event) {
    Some(WindowEvent::Shortcut { .. }) => state.find(),
    Some(WindowEvent::ShortcutRefused { why, .. }) => state.say_why(why),
    _ => {}
},
```

| In `shortcuts` | What |
|---|---|
| `register(name, shortcut)` | Asks for the keys. A name that is there already gets the new ones. `Err(NoSuchKey)` for a key no shortcut can have |
| `unregister(name)` | Gives them back. Closing the window does too |
| `press(name)` | Does what a press of the keys does, for a test. Nothing for keys that were refused or given back |

| `Refusal` | Why the keys do not work |
|---|---|
| `Taken` | macOS uses them, or a program holds them for itself, this one too |
| `NoKey` | The user's keyboard layout has no such key |
| `Failed` | macOS said no for another reason |

The keys are held for this program alone, so no other gets them while it runs. macOS does not tell when another program
holds the same keys without asking for them alone: they are then registered here with no word of it. A letter is looked
up in the keyboard layout in use when it is registered, and stays on that key if the user changes the layout.

## Features of macOS

A component calls a feature of the system through [`ui_desktop::native`](src/native.rs):

```rust
native::call(Badge("3".into()))      // a label on the Dock icon: Ok(Some("3")) is what macOS then shows
native::access(Permission::Camera)   // Undeclared, NotAsked, Refused, Blocked, Allowed or Unsupported
native::ask(Permission::Camera)      // macOS asks the user; look at `access` in a later event
```

A feature is a `Plugin`: a value with one method, `run`, and the list of permissions it `NEEDS`. `call` runs it
only when every one is `Allowed`, and otherwise says which is missing and why. An app adds its own the same way;
[examples/native.rs](examples/native.rs) has one that needs the camera.

The app says in its `app.json` why it wants a permission, and `app package` puts that into the app
([`camera` and `microphone`](../app/README.md#a-macos-app)). Without it, or outside an app, the permission is
`Undeclared` and `ask` does nothing, because macOS ends a program that asks without a reason.

| What is there | What is not |
|---|---|
| The Dock label; how the camera and the microphone stand, and asking for them | Taking a picture or a sound, location, Bluetooth, notifications |
| macOS | iOS and Android, Windows and Linux: every permission is `Unsupported` |
| A plugin's `NEEDS`, checked when it is called | Copying `NEEDS` into `app.json` by itself: you write the reason there |

## How it works

The page is drawn by `ui-web`'s own [`ui.js`](../ui-web/src/ui.js), so events, forms, focus, custom events, logs
(in the web view's console) and `ui_web::script` work as they do in a browser. In a browser `ui.js` calls the app's
WebAssembly exports; here [`desktop.js`](src/desktop.js) turns each call into a request for
`app://localhost/__app/...`, which the web view hands to this process. The requests are synchronous, so a handler can
still cancel a submit or a link, and a slow handler holds up the page, as it does in a browser.

| What it keeps | Why |
|---|---|
| Nothing listens on a port | No other program or site can talk to the app |
| The window opens only the program's own pages, in frames too | No site runs beside the app, where it could call it |
| A clicked `http`, `https` or `mailto` link opens in the user's own browser; every other scheme is refused | A page can't start other programs |
| A handler's cancel reaches the browser in time | A handled submit never leaves the page |
| Closing a window drops its app's state, and `run` returns after the last one | Files and sockets it owns are closed |
| Reloading the page, or going back to it, starts the app again from its first state | As in a browser |
| The app runs for the page itself, never for a copy of it in a frame | A window holds one app, and the page around the frame is using it |
| A second `run` while a window is open answers `Err(AlreadyRunning)` and leaves its app alone | Another window is for `open` |

If the user quits the program instead (Command-Q, the Dock, logging out), macOS ends the process: the app's state is
dropped first, no window is asked, and `run` does not return.

The calls to AppKit and WebKit are in [`foreign::webview`](../foreign/README.md); this crate has no `unsafe`. Both
frameworks, the Objective-C runtime and the declarations in that module are trusted. These are tests, not proofs.

## What it doesn't do yet

Windows and Linux. A file input, `alert` and a link with
`target="_blank"` to one of the app's own pages do nothing. The app only changes in answer to an event: a thread can't
yet update the page by itself.

## Tests

```sh
stack/test.sh ui-desktop
stack/controls.py ui-desktop
python3 -B stack/ui-desktop/test.py          # macOS
python3 -B stack/ui-desktop/native.py        # macOS
```

The first tests every answer to the window without one, on any system. The last opens a real window (off the screen;
`--show` puts it on) with [examples/check.rs](examples/check.rs), where a script in the page clicks, types and submits,
runs a script of the app, loads assets, chooses items of the menu bar and of the tray icon's menu, registers, presses
and gives back a shortcut, asks for one that another program holds, opens a second window that is resized, moved, zoomed
and refuses to close once, puts itself in a frame, tries to leave for another site, goes to another page and back, and
then has the app quit. CI does not run it yet.

`native.py` packages [examples/native.rs](examples/native.rs) with `app package` and runs it off the screen: a component
puts a label on the Dock icon and takes it away, and the camera is declared where the microphone is not. It never asks
for the camera, which would put a question on the screen, so the question itself and the answers `Allowed` and
`Refused` are not tested on a real Mac.

Both scripts passed on an Apple M5 Pro with macOS 27.0.1 on 2026-12-23.
