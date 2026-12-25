//! Windows with the system's web view on macOS: AppKit and WebKit, called through the Objective-C runtime.
//!
//! `run` opens the windows its `Program` asks for, asks it for every page and file they load, tells it what
//! happens to them, and returns when the last one is closed. Nothing here listens on a port: a view asks for
//! URLs of the program's own scheme, and WebKit hands each request to this process on the main thread. What to
//! answer, which links a view may follow and whether a window may close belong to the caller
//! (`ui_desktop::windows`); one thing is decided here, that closing the last window ends the event loop.
//!
//! The frameworks are opened with `dlopen` when `run` is called, not linked: every program that uses `crypto`
//! links this crate, and none of them should load WebKit.
//!
//! Every Objective-C object here is used on the main thread only: `run` refuses any other thread, and AppKit
//! and WebKit call the methods below on the main thread.

pub mod hotkey;
pub mod menu;

use std::cell::{Cell, RefCell};
use std::ffi::{CStr, c_char, c_int, c_void};
use std::ptr::{null, null_mut};

/// What all windows of the program share.
pub struct App<'a> {
    /// The program's name in its menu.
    pub title: &'a str,
    /// `false` keeps the program out of the Dock.
    pub visible: bool,
    /// The scheme `Program::serve` answers for, lowercase and not one that WebKit handles itself (`http`, `file`).
    pub scheme: &'a str,
    /// The first page of every window, a URL of `scheme`.
    pub url: &'a str,
    /// Asked before a view goes to a URL; `true` when the user clicked a link to it.
    pub follow: fn(&str, bool) -> Follow,
}

/// The window to open.
pub struct Window {
    pub title: String,
    /// Of the content, without the title bar, in points.
    pub size: (f64, f64),
    /// The smallest content size the user can drag the window to.
    pub min_size: (f64, f64),
    pub resizable: bool,
    /// `false` leaves out the title bar and its buttons; the page takes their place.
    pub title_bar: bool,
    /// `false` keeps the window off the screen; its page still runs.
    pub visible: bool,
    /// The window this one stays in front of and moves with.
    pub parent: Option<u64>,
}

/// What the program wants done to one of its windows.
pub enum Act {
    Open(Window),
    Title(String),
    /// Of the content, in points.
    Size(f64, f64),
    /// Of the top left corner of the window, in points from the top left of the main screen.
    Position(f64, f64),
    /// 1 is the page's own size. macOS 11 and later.
    Zoom(f64),
    OnTop(bool),
    FullScreen(bool),
    Minimized(bool),
    /// Bring it to the front and give it the keyboard.
    Focus,
    /// Run this JavaScript in the page.
    Script(String),
    /// What a click on its close button does.
    AskToClose,
    Close,
    /// Show this menu at the pointer.
    Popup(menu::Menu),
    /// The menus of the menu bar, after the program's own. This and the two below are the program's, whatever the
    /// window.
    Bar(Vec<menu::Menu>),
    Icon(Option<menu::Icon>),
    /// Choose the item with this number, as a click on it would.
    Choose(u64),
    /// Have a shortcut work while another program is in front. This and the two below are the program's too.
    Hold(hotkey::Hotkey),
    /// End the shortcut with this number.
    LetGo(u64),
    /// Do what a press of the shortcut with this number does.
    Press(u64),
}

/// What happened to a window.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Happened {
    /// The new size of the content.
    Resized(f64, f64),
    /// The new place, as in `Act::Position`.
    Moved(f64, f64),
    Focused,
    Blurred,
    /// The user wants to close it. It stays open until `Act::Close`.
    CloseAsked,
    /// It is gone.
    Closed,
}

/// The program behind the windows. It names each window with a number of its own.
pub trait Program {
    /// Answers one request of the page in `window`.
    fn serve(&mut self, window: u64, request: &Request<'_>) -> Response;
    fn happened(&mut self, window: u64, what: Happened);
    /// The user chose the menu item with this number.
    fn chosen(&mut self, item: u64);
    /// The user pressed the shortcut with this number, in whatever program.
    fn pressed(&mut self, hotkey: u64);
    /// `Act::Hold` did nothing for the shortcut with this number.
    fn refused(&mut self, hotkey: u64, why: hotkey::Refusal);
    /// The next thing to do, until there is nothing left. Asked after every call above, once the window has
    /// its answer.
    fn next(&mut self) -> Option<(u64, Act)>;
}

/// What to do with a URL the page wants to go to.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Follow {
    /// Open it in the view.
    Here,
    /// Leave the page as it is and give the URL to the system, which opens the program it belongs to.
    Outside,
    /// Do nothing.
    Refuse,
}

/// What the page asked for.
pub struct Request<'a> {
    pub method: &'a str,
    pub url: &'a str,
    pub body: &'a [u8],
}

pub struct Response {
    pub status: u16,
    pub content_type: String,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    /// AppKit only works on the program's main thread.
    NotMainThread,
    /// `run` was called again while it runs.
    AlreadyRunning,
    /// AppKit or WebKit could not be opened.
    NoFramework,
}

pub(crate) type Id = *mut c_void;
pub(crate) type Sel = *const c_void;
pub(crate) type Class = *mut c_void;
type Method = *const c_void;
/// What a method answers as `BOOL`. On Intel it is a `signed char`, which may hold any value, and a Rust `bool` of
/// anything but 0 and 1 is undefined.
pub(crate) type Bool = i8;

#[repr(C)]
#[derive(Clone, Copy)]
struct Point {
    x: f64,
    y: f64,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Rect {
    origin: Point,
    size: Point,
}

/// The head of a block, by the published block ABI: the function comes after the class and two words.
#[repr(C)]
struct Block {
    class: *const c_void,
    flags: c_int,
    reserved: c_int,
    invoke: unsafe extern "C" fn(*mut Block, isize),
}

#[link(name = "objc", kind = "dylib")]
unsafe extern "C" {
    fn objc_getClass(name: *const c_char) -> Class;
    fn objc_allocateClassPair(parent: Class, name: *const c_char, extra: usize) -> Class;
    fn objc_registerClassPair(class: Class);
    fn class_addMethod(class: Class, name: Sel, method: Method, types: *const c_char) -> Bool;
    fn sel_registerName(name: *const c_char) -> Sel;
    pub(crate) fn objc_autoreleasePoolPush() -> *mut c_void;
    pub(crate) fn objc_autoreleasePoolPop(pool: *mut c_void);
}

unsafe extern "C" {
    pub(crate) fn dlopen(path: *const c_char, mode: c_int) -> *mut c_void;
}
pub(crate) const RTLD_LAZY: c_int = 1;

// `objc_msgSend` has no one signature: each call has to go through the exact type of the method it reaches.
// One declaration for each shape used below, named after its arguments.
#[allow(clashing_extern_declarations)]
unsafe extern "C" {
    #[link_name = "objc_msgSend"]
    pub(crate) fn send(to: Id, sel: Sel) -> Id;
    #[link_name = "objc_msgSend"]
    pub(crate) fn send_id(to: Id, sel: Sel, a: Id) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_id_id(to: Id, sel: Sel, a: Id, b: Id) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_id_bool(to: Id, sel: Sel, a: Id, b: bool) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_id_sel_id(to: Id, sel: Sel, a: Id, b: Sel, c: Id) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_int(to: Id, sel: Sel, a: isize) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_bool(to: Id, sel: Sel, a: bool) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_f64(to: Id, sel: Sel, a: f64) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_id_int(to: Id, sel: Sel, a: Id, b: isize) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_sel_for_bool(to: Id, sel: Sel, a: Sel) -> Bool;
    #[link_name = "objc_msgSend"]
    fn send_out(to: Id, sel: Sel, into: *mut c_void, size: usize) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_point(to: Id, sel: Sel, a: Point) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_rect_id(to: Id, sel: Sel, a: Rect, b: Id) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_rect_style(to: Id, sel: Sel, a: Rect, style: usize, backing: usize, defer: bool) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_bytes(to: Id, sel: Sel, bytes: *const u8, length: usize) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_bytes_int(to: Id, sel: Sel, bytes: *const u8, length: usize, a: usize) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_id_int_id_id(to: Id, sel: Sel, a: Id, b: isize, c: Id, d: Id) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_event(
        to: Id, sel: Sel, kind: usize, at: Point, flags: usize, time: f64, window: isize, context: Id, subtype: i16,
        data1: isize, data2: isize,
    ) -> Id;
    #[link_name = "objc_msgSend"]
    fn send_id_point_id(to: Id, sel: Sel, a: Id, b: Point, c: Id) -> Bool;
    #[link_name = "objc_msgSend"]
    fn send_for_point(to: Id, sel: Sel) -> Point;
    #[link_name = "objc_msgSend"]
    fn send_for_bool(to: Id, sel: Sel) -> Bool;
    #[link_name = "objc_msgSend"]
    fn send_for_int(to: Id, sel: Sel) -> isize;
    #[link_name = "objc_msgSend"]
    fn send_for_bytes(to: Id, sel: Sel) -> *const u8;
}

/// One open window. The pointers are good while it is in `OPEN`: `open` puts it there with a count on `shown`,
/// which keeps `view`, and that count is only given back after it was taken out.
#[derive(Clone, Copy)]
struct Open {
    window: u64,
    shown: Id,
    view: Id,
    visible: bool,
}

/// What is needed from `App` later. `delegate` lives as long as the program.
#[derive(Clone)]
struct Shared {
    delegate: Id,
    title: String,
    visible: bool,
    scheme: String,
    url: String,
}

thread_local! {
    static PROGRAM: RefCell<Option<Box<dyn Program>>> = const { RefCell::new(None) };
    static OPEN: RefCell<Vec<Open>> = const { RefCell::new(Vec::new()) };
    static SHARED: RefCell<Option<Shared>> = const { RefCell::new(None) };
    static RUNNING: Cell<bool> = const { Cell::new(false) };
    static SETTLING: Cell<bool> = const { Cell::new(false) };
    static FOLLOW: Cell<fn(&str, bool) -> Follow> = const { Cell::new(refuse) };
}

/// The open window whose `NSWindow` or web view this is.
fn which(object: Id) -> Option<Open> {
    OPEN.with_borrow(|open| open.iter().find(|o| o.shown == object || o.view == object).copied())
}

fn named(window: u64) -> Option<Open> {
    OPEN.with_borrow(|open| open.iter().find(|o| o.window == window).copied())
}

/// Calls the program, unless it is gone or this is reached from inside one of its own calls.
fn program<T>(call: impl FnOnce(&mut (dyn Program + 'static)) -> T) -> Option<T> {
    PROGRAM.with(|program| {
        let mut program = program.try_borrow_mut().ok()?;
        Some(call(program.as_deref_mut()?))
    })
}

/// Tells the program, then does what it wants done.
fn tell(object: Id, what: impl FnOnce(Open) -> Happened) {
    if let Some(open) = which(object) {
        let what = what(open);
        program(|program| program.happened(open.window, what));
        settle();
    }
}

/// Does what the program wants done, until it wants nothing more. AppKit calls some of the methods below while
/// it does one of these things; what the program wants then is done by the call already here.
fn settle() {
    if SETTLING.replace(true) {
        return;
    }
    while let Some((window, act)) = program(|program| program.next()).flatten() {
        perform(window, act);
    }
    SETTLING.set(false);
    if OPEN.with_borrow(Vec::is_empty) {
        quit();
    }
}

fn refuse(_: &str, _: bool) -> Follow {
    Follow::Refuse
}

pub(crate) fn class(name: &CStr) -> Class {
    // SAFETY: `name` is a C string; an unknown name gives null.
    unsafe { objc_getClass(name.as_ptr()) }
}

pub(crate) fn sel(name: &CStr) -> Sel {
    // SAFETY: `name` is a C string, which the runtime copies.
    unsafe { sel_registerName(name.as_ptr()) }
}

/// An `NSString` with this text, released with the current pool.
pub(crate) fn string(text: &str) -> Id {
    const UTF8: usize = 4;
    // SAFETY: `NSString` copies `length` bytes, all inside `text`, and a `str` is valid UTF-8.
    unsafe {
        let new = send(class(c"NSString"), sel(c"alloc"));
        let new = send_bytes_int(new, sel(c"initWithBytes:length:encoding:"), text.as_ptr(), text.len(), UTF8);
        send(new, sel(c"autorelease"))
    }
}

/// The text of an `NSString`; empty for null.
///
/// # Safety
/// `from` is null or an `NSString`.
pub(crate) unsafe fn text(from: Id) -> String {
    // SAFETY: by the contract. `UTF8String` is null or a C string that lives as long as the pool.
    unsafe {
        let start = send_for_bytes(from, sel(c"UTF8String"));
        if start.is_null() { String::new() } else { CStr::from_ptr(start.cast()).to_string_lossy().into_owned() }
    }
}

/// `webView:startURLSchemeTask:`: the view wants something from the program.
unsafe extern "C" fn start_task(_: Id, _: Sel, view: Id, task: Id) {
    // SAFETY: WebKit passes a live task on the main thread. Its request, URL, method and body live as long as
    // it; `bytes` points at `length` bytes of the body, which this function only reads before it returns, and
    // is null only for an empty one. The task gets its response, its data and its end once each, in that
    // order, before this method returns, so WebKit cannot have stopped it in between.
    unsafe {
        let request = send(task, sel(c"request"));
        let url = send(request, sel(c"URL"));
        let (method, address) = (text(send(request, sel(c"HTTPMethod"))), text(send(url, sel(c"absoluteString"))));
        let data = send(request, sel(c"HTTPBody"));
        let (bytes, length) = (send_for_bytes(data, sel(c"bytes")), send_for_int(data, sel(c"length")));
        let body = if bytes.is_null() { &[] } else { std::slice::from_raw_parts(bytes, length as usize) };
        let request = Request { method: &method, url: &address, body };
        let answer = which(view).and_then(|open| program(|program| program.serve(open.window, &request)));
        // The window is closing, or a request arrived while another is being answered.
        let answer = answer.unwrap_or(Response { status: 503, content_type: "text/plain".to_owned(), body: Vec::new() });
        let fields = send(class(c"NSMutableDictionary"), sel(c"dictionary"));
        let set = sel(c"setObject:forKey:");
        send_id_id(fields, set, string(&answer.content_type), string("Content-Type"));
        send_id_id(fields, set, string("no-store"), string("Cache-Control"));
        let response = send(class(c"NSHTTPURLResponse"), sel(c"alloc"));
        let init = sel(c"initWithURL:statusCode:HTTPVersion:headerFields:");
        let response = send_id_int_id_id(response, init, url, answer.status as isize, string("HTTP/1.1"), fields);
        let response = send(response, sel(c"autorelease"));
        let data = sel(c"dataWithBytes:length:");
        let data = send_bytes(class(c"NSData"), data, answer.body.as_ptr(), answer.body.len());
        send_id(task, sel(c"didReceiveResponse:"), response);
        send_id(task, sel(c"didReceiveData:"), data);
        send(task, sel(c"didFinish"));
    }
    settle();
}

/// `webView:stopURLSchemeTask:`: nothing to stop, every task ends inside `start_task`.
unsafe extern "C" fn stop_task(_: Id, _: Sel, _: Id, _: Id) {}

/// `webView:decidePolicyForNavigationAction:decisionHandler:`.
unsafe extern "C" fn decide(_: Id, _: Sel, _: Id, action: Id, answer: *mut Block) {
    const CANCEL: isize = 0;
    const ALLOW: isize = 1;
    const LINK_ACTIVATED: isize = 0;
    // SAFETY: WebKit passes a live action and a block that takes one `NSInteger`, to be called once.
    unsafe {
        let url = send(send(action, sel(c"request")), sel(c"URL"));
        let address = text(send(url, sel(c"absoluteString")));
        // No target frame means a new window (`target="_blank"`), which this renderer does not open.
        let in_place = !send(action, sel(c"targetFrame")).is_null();
        let follow = FOLLOW.get()(&address, send_for_int(action, sel(c"navigationType")) == LINK_ACTIVATED);
        if follow == Follow::Outside {
            send_id(send(class(c"NSWorkspace"), sel(c"sharedWorkspace")), sel(c"openURL:"), url);
        }
        ((*answer).invoke)(answer, if in_place && follow == Follow::Here { ALLOW } else { CANCEL });
    }
}

/// The `frame` of a view, a window or a screen. Read as a value object, since a method that returns a struct
/// this large needs another entry to the runtime on Intel.
///
/// # Safety
/// `object` is null or has a `frame`.
unsafe fn frame(object: Id) -> Rect {
    let mut frame = Rect { origin: Point { x: 0.0, y: 0.0 }, size: Point { x: 0.0, y: 0.0 } };
    // SAFETY: by the contract, the value holds an `NSRect`, which is `Rect` field for field, and is written into
    // one of the size given. For null nothing is written.
    unsafe {
        let value = send_id(object, sel(c"valueForKey:"), string("frame"));
        send_out(value, sel(c"getValue:size:"), (&raw mut frame).cast(), size_of::<Rect>());
    }
    frame
}

/// The height of the main screen. AppKit measures up from its bottom left; `Position` is from its top left.
fn screen_height() -> f64 {
    // SAFETY: the first screen, or null when there is none.
    unsafe { frame(send(send(class(c"NSScreen"), sel(c"screens")), sel(c"firstObject"))).size.y }
}

/// `windowShouldClose:`: the program decides, and closes the window itself.
unsafe extern "C" fn should_close(_: Id, _: Sel, window: Id) -> bool {
    tell(window, |_| Happened::CloseAsked);
    false
}

/// `windowWillClose:`.
unsafe extern "C" fn will_close(_: Id, _: Sel, note: Id) {
    // SAFETY: AppKit passes a live notification whose object is the window. The window is let go of here once,
    // since `forget` finds it once, and lives until AppKit is done with it.
    unsafe {
        let window = send(note, sel(c"object"));
        if let Some(open) = forget(window) {
            send(open.shown, sel(c"autorelease"));
            program(|program| program.happened(open.window, Happened::Closed));
            settle();
        }
    }
}

/// Takes a window out of `OPEN`, so that no call about it reaches the program again.
fn forget(shown: Id) -> Option<Open> {
    let open = which(shown)?;
    OPEN.with_borrow_mut(|all| all.retain(|o| o.window != open.window));
    // SAFETY: both are live by the note on `Open`. A window with a parent is taken off it, as AppKit asks.
    unsafe {
        send_id(open.shown, sel(c"setDelegate:"), null_mut());
        send_id(open.view, sel(c"setNavigationDelegate:"), null_mut());
        send_id(send(open.shown, sel(c"parentWindow")), sel(c"removeChildWindow:"), open.shown);
    }
    Some(open)
}

/// `windowDidResize:`.
unsafe extern "C" fn did_resize(_: Id, _: Sel, note: Id) {
    // SAFETY: AppKit passes a live notification whose object is the window; an open one has its view.
    tell(unsafe { send(note, sel(c"object")) }, |open| {
        let size = unsafe { frame(open.view) }.size;
        Happened::Resized(size.x, size.y)
    });
}

/// `windowDidMove:`.
unsafe extern "C" fn did_move(_: Id, _: Sel, note: Id) {
    // SAFETY: as in `did_resize`.
    tell(unsafe { send(note, sel(c"object")) }, |open| {
        let at = unsafe { frame(open.shown) };
        Happened::Moved(at.origin.x, screen_height() - at.origin.y - at.size.y)
    });
}

/// `windowDidBecomeKey:`.
unsafe extern "C" fn did_focus(_: Id, _: Sel, note: Id) {
    // SAFETY: as in `did_resize`.
    tell(unsafe { send(note, sel(c"object")) }, |_| Happened::Focused);
}

/// `windowDidResignKey:`.
unsafe extern "C" fn did_blur(_: Id, _: Sel, note: Id) {
    // SAFETY: as in `did_resize`.
    tell(unsafe { send(note, sel(c"object")) }, |_| Happened::Blurred);
}

/// `applicationWillTerminate:`: AppKit exits the process after this and `run` never returns, so what the
/// program owns is dropped here.
unsafe extern "C" fn will_terminate(_: Id, _: Sel, _: Id) {
    drop(PROGRAM.take());
}

/// The one object that is the scheme handler and every delegate. Its class is made on the first call.
fn delegate() -> Id {
    let name = c"OpenRattleWebView";
    let add = |to: Class, method: &CStr, code: Method, types: &CStr| {
        // SAFETY: `to` is a class being made; `code` has the arguments that `types` lists.
        unsafe { class_addMethod(to, sel(method), code, types.as_ptr()) };
    };
    // SAFETY: a class pair is registered once, after its methods; the object has no fields to set.
    unsafe {
        if class(name).is_null() {
            let new = objc_allocateClassPair(class(c"NSObject"), name.as_ptr(), 0);
            add(new, c"webView:startURLSchemeTask:", start_task as Method, c"v@:@@");
            add(new, c"webView:stopURLSchemeTask:", stop_task as Method, c"v@:@@");
            add(new, c"webView:decidePolicyForNavigationAction:decisionHandler:", decide as Method, c"v@:@@@?");
            add(new, c"windowShouldClose:", should_close as Method, c"B@:@");
            add(new, c"openRattleChosen:", menu::chosen as Method, c"v@:@");
            add(new, c"windowWillClose:", will_close as Method, c"v@:@");
            add(new, c"windowDidResize:", did_resize as Method, c"v@:@");
            add(new, c"windowDidMove:", did_move as Method, c"v@:@");
            add(new, c"windowDidBecomeKey:", did_focus as Method, c"v@:@");
            add(new, c"windowDidResignKey:", did_blur as Method, c"v@:@");
            add(new, c"applicationWillTerminate:", will_terminate as Method, c"v@:@");
            objc_registerClassPair(new);
        }
        send(class(name), sel(c"new"))
    }
}

/// Opens `new` as `window` and loads the first page in it.
fn open(window: u64, new: &Window) {
    // Titled, closable and minimizable; resizable is a bit of its own, and so is a page under the title bar.
    const STYLE: usize = 1 | 2 | 4;
    const RESIZABLE: usize = 8;
    const FULL_SIZE_CONTENT: usize = 1 << 15;
    const BUFFERED: usize = 2;
    const HIDDEN: isize = 1;
    const ABOVE: isize = 1;
    const STEP: f64 = 24.0;
    let before = OPEN.with_borrow(Vec::len) as f64;
    // SAFETY: `run` has opened both frameworks on this, the main thread. Each message has the argument types of
    // its documented method. `shown` is made with a count of its own, kept until `will_close` or the end of
    // `run`; the window keeps the view. The delegate is never released, so it outlives both.
    unsafe {
        let config = send(send(class(c"WKWebViewConfiguration"), sel(c"new")), sel(c"autorelease"));
        let Some((delegate, scheme, url)) =
            SHARED.with_borrow(|shared| shared.as_ref().map(|s| (s.delegate, string(&s.scheme), string(&s.url))))
        else {
            return;
        };
        send_id_id(config, sel(c"setURLSchemeHandler:forURLScheme:"), delegate, scheme);
        let content = Rect { origin: Point { x: 0.0, y: 0.0 }, size: Point { x: new.size.0, y: new.size.1 } };
        let view = send(class(c"WKWebView"), sel(c"alloc"));
        let view = send_rect_id(view, sel(c"initWithFrame:configuration:"), content, config);
        send(view, sel(c"autorelease"));
        send_id(view, sel(c"setNavigationDelegate:"), delegate);

        let style = STYLE
            | if new.resizable { RESIZABLE } else { 0 }
            | if new.title_bar { 0 } else { FULL_SIZE_CONTENT };
        let shown = send(class(c"NSWindow"), sel(c"alloc"));
        let init = sel(c"initWithContentRect:styleMask:backing:defer:");
        let shown = send_rect_style(shown, init, content, style, BUFFERED, false);
        send_bool(shown, sel(c"setReleasedWhenClosed:"), false);
        send_id(shown, sel(c"setTitle:"), string(&new.title));
        if !new.title_bar {
            // A window without a title bar in its style cannot have the keyboard, so this one hides it.
            send_bool(shown, sel(c"setTitlebarAppearsTransparent:"), true);
            send_int(shown, sel(c"setTitleVisibility:"), HIDDEN);
            for button in 0..3 {
                send_bool(send_int(shown, sel(c"standardWindowButton:"), button), sel(c"setHidden:"), true);
            }
        }
        send_point(shown, sel(c"setContentMinSize:"), Point { x: new.min_size.0, y: new.min_size.1 });
        send_id(shown, sel(c"setContentView:"), view);
        send_point(shown, sel(c"setContentSize:"), content.size);
        send_id(shown, sel(c"makeFirstResponder:"), view);
        send(shown, sel(c"center"));
        // Each window a little lower than the one before it, so that none hides another.
        let at = frame(shown).origin;
        send_point(shown, sel(c"setFrameOrigin:"), Point { x: at.x + STEP * before, y: at.y - STEP * before });
        send_id(shown, sel(c"setDelegate:"), delegate);
        OPEN.with_borrow_mut(|open| open.push(Open { window, shown, view, visible: new.visible }));

        let url = send_id(class(c"NSURL"), sel(c"URLWithString:"), url);
        send_id(view, sel(c"loadRequest:"), send_id(class(c"NSURLRequest"), sel(c"requestWithURL:"), url));
        if new.visible {
            if let Some(parent) = new.parent.and_then(named) {
                send_id_int(parent.shown, sel(c"addChildWindow:ordered:"), shown, ABOVE);
            }
            focus(shown);
        }
    }
}

/// # Safety
/// `shown` is a live `NSWindow`.
unsafe fn focus(shown: Id) {
    // SAFETY: by the contract.
    unsafe {
        send_id(shown, sel(c"makeKeyAndOrderFront:"), null_mut());
        let app = send(class(c"NSApplication"), sel(c"sharedApplication"));
        send_bool(app, sel(c"activateIgnoringOtherApps:"), true);
    }
}

fn perform(window: u64, act: Act) {
    const FULL_SCREEN: isize = 1 << 14;
    const FLOATING: isize = 3;
    let Some(shared) = SHARED.with_borrow(Clone::clone) else { return };
    // SAFETY: `run` has opened AppKit on this, the main thread, and its pool is there. `delegate` has the method
    // that a menu's items call, and is never released.
    unsafe {
        match &act {
            Act::Open(new) => return open(window, new),
            Act::Icon(icon) => return menu::icon(icon.as_ref(), shared.visible, shared.delegate),
            Act::Choose(item) => return menu::choose(*item),
            Act::Hold(new) => {
                if let Err(why) = hotkey::hold(new) {
                    program(|program| program.refused(new.number, why));
                }
                return;
            }
            Act::LetGo(old) => return hotkey::let_go(|number| number == *old),
            Act::Press(number) => return hotkey::press(*number),
            _ => {}
        }
    }
    let act = match act {
        // SAFETY: as above.
        Act::Bar(menus) => return unsafe { menu::bar(&shared.title, menus, shared.delegate) },
        act => act,
    };
    // Closed in the meantime.
    let Some(Open { shown, view, visible, .. }) = named(window) else { return };
    // SAFETY: both are live by the note on `Open`, and each message has the argument types of its documented
    // method. `setPageZoom:` is only sent where the system has it. `close` leads to `will_close`, and the count
    // given back there lasts until the pool is popped, so `shown` is live until this returns.
    unsafe {
        match act {
            Act::Open(_) | Act::Bar(_) | Act::Icon(_) | Act::Choose(_) | Act::Hold(_) | Act::LetGo(_) | Act::Press(_) => {}
            Act::Title(title) => _ = send_id(shown, sel(c"setTitle:"), string(&title)),
            Act::Size(x, y) => _ = send_point(shown, sel(c"setContentSize:"), Point { x, y }),
            Act::Position(x, y) => {
                _ = send_point(shown, sel(c"setFrameTopLeftPoint:"), Point { x, y: screen_height() - y });
            }
            Act::Zoom(zoom) => {
                if send_sel_for_bool(view, sel(c"respondsToSelector:"), sel(c"setPageZoom:")) != 0 {
                    send_f64(view, sel(c"setPageZoom:"), zoom);
                }
            }
            Act::OnTop(on) => _ = send_int(shown, sel(c"setLevel:"), if on { FLOATING } else { 0 }),
            // The first three would put a window kept off the screen on it, and the last would wait for the user.
            Act::FullScreen(_) | Act::Minimized(_) | Act::Focus | Act::Popup(_) if !visible => {}
            Act::Popup(menu) => menu::popup(&menu, shared.delegate),
            Act::FullScreen(on) => {
                if (send_for_int(shown, sel(c"styleMask")) & FULL_SCREEN != 0) != on {
                    send_id(shown, sel(c"toggleFullScreen:"), null_mut());
                }
            }
            Act::Minimized(true) => _ = send_id(shown, sel(c"miniaturize:"), null_mut()),
            Act::Minimized(false) => _ = send_id(shown, sel(c"deminiaturize:"), null_mut()),
            Act::Focus => focus(shown),
            Act::Script(code) => {
                _ = send_id_id(view, sel(c"evaluateJavaScript:completionHandler:"), string(&code), null_mut());
            }
            Act::AskToClose => _ = send_id(shown, sel(c"performClose:"), null_mut()),
            Act::Close => _ = send(shown, sel(c"close")),
        }
    }
}

/// Opens the windows that `program` asks for, each showing `app.url`, and hands it every request they make, on
/// this thread. Returns once the last window is closed or `quit` is called. When the user quits the program
/// instead (its menu, the Dock, logging out), macOS ends the process: `program` is dropped first, and `run`
/// does not return.
pub fn run(app: &App<'_>, program: Box<dyn Program>) -> Result<(), Error> {
    const APP_KIT: &CStr = c"/System/Library/Frameworks/AppKit.framework/AppKit";
    const WEB_KIT: &CStr = c"/System/Library/Frameworks/WebKit.framework/WebKit";
    const REGULAR: isize = 0;
    const ACCESSORY: isize = 1;
    // SAFETY: `dlopen` gets C strings and its answer is checked, so every class used here exists. The thread is
    // the main one, which AppKit needs. Each message has the argument types of its documented method. The pool
    // is popped after the last use of anything autoreleased in it. The delegate outlives the windows that point
    // at it: it is never released, and each window lets go of it before `run` returns.
    unsafe {
        if dlopen(APP_KIT.as_ptr(), RTLD_LAZY).is_null() || dlopen(WEB_KIT.as_ptr(), RTLD_LAZY).is_null() {
            return Err(Error::NoFramework);
        }
        if send_for_bool(class(c"NSThread"), sel(c"isMainThread")) == 0 {
            return Err(Error::NotMainThread);
        }
        if RUNNING.replace(true) {
            return Err(Error::AlreadyRunning);
        }
        let pool = objc_autoreleasePoolPush();
        PROGRAM.set(Some(program));
        FOLLOW.set(app.follow);
        let delegate = delegate();
        SHARED.set(Some(Shared {
            delegate,
            title: app.title.to_owned(),
            visible: app.visible,
            scheme: app.scheme.to_owned(),
            url: app.url.to_owned(),
        }));
        let shared = send(class(c"NSApplication"), sel(c"sharedApplication"));
        send_int(shared, sel(c"setActivationPolicy:"), if app.visible { REGULAR } else { ACCESSORY });
        send_id(shared, sel(c"setDelegate:"), delegate);

        settle();
        send(shared, sel(c"run"));

        for open in OPEN.with_borrow(Clone::clone) {
            forget(open.shown);
            send(open.shown, sel(c"close"));
            send(open.shown, sel(c"release"));
        }
        menu::icon(None, false, null_mut());
        hotkey::let_go(|_| true);
        send_id(shared, sel(c"setDelegate:"), null_mut());
        objc_autoreleasePoolPop(pool);
    }
    drop(PROGRAM.take());
    SHARED.set(None);
    RUNNING.set(false);
    Ok(())
}

/// Whether `run` has a window open on this thread, which is then the main one.
pub(crate) fn is_open() -> bool {
    RUNNING.get()
}

/// Ends the event loop, so that `run` closes every window and returns. Safe to call while a request is being
/// answered: the answer is delivered first. Does nothing when no window is open on this thread.
pub fn quit() {
    const APPLICATION_DEFINED: usize = 15;
    if !RUNNING.get() {
        return;
    }
    let none = Point { x: 0.0, y: 0.0 };
    // SAFETY: `RUNNING` is only true on the main thread, after AppKit was opened. The loop looks at `stop:`
    // after its next event, so one is posted.
    unsafe {
        let app = send(class(c"NSApplication"), sel(c"sharedApplication"));
        send_id(app, sel(c"stop:"), null_mut());
        let kind = sel(c"otherEventWithType:location:modifierFlags:timestamp:windowNumber:context:subtype:data1:data2:");
        let event = send_event(class(c"NSEvent"), kind, APPLICATION_DEFINED, none, 0, 0.0, 0, null_mut(), 0, 0, 0);
        send_id_bool(app, sel(c"postEvent:atStart:"), event, true);
    }
}
