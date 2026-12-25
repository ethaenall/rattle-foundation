//! The sessions and the socket loop.
//!
//! Owns: `Live`, the map from session id to a running app, and what one
//! connection does with it, from the hello to the close.
//! Never absorbs: the frame format (`ui_web`) and the WebSocket protocol
//! (`ws`).

use crate::id;
use http::request::Request;
use http::response::Response;
use json::{quote, Value};
use server::{Call, Handler};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use ui_state::events::Event;
use ui_state::runtime::{App, Runtime};
use ws::blocking::Socket;
use ws::close::CloseCode;
use ws::connection::Connection;
use ws::decode::{Limits, Message};
use ws::handshake::{accept, Refusal};

/// The most sessions kept at once, connected or waiting to come back.
pub const MAX_SESSIONS: usize = 10_000;
/// How long a session whose connection dropped waits for it to come back.
pub const KEEP: Duration = Duration::from_secs(5 * 60);
/// The largest message a browser may send: an event, with an input's value.
pub const MAX_MESSAGE: usize = 64 * 1024;

/// What a connection is told whose session another one holds now. `live.js` then asks for that session again.
const MOVED: &str = "the session moved";

/// A server-driven app: its sessions and how to start a new one.
pub struct Live<A: App> {
    start: Box<dyn Fn() -> A::State + Send + Sync>,
    keep: Duration,
    max: usize,
    /// Locked for a look-up alone, never while an app's code runs or while
    /// waiting for a session: one visitor's slow handler holds up nobody else.
    sessions: Mutex<HashMap<String, Kept<A>>>,
    /// Numbers the connections, so a session knows which one holds it.
    connections: AtomicU64,
}

/// A running app.
struct Session<A: App> {
    runtime: Runtime<A>,
    /// How many frames the session has sent: an event names the one it saw.
    seq: u32,
}

/// A session as the map keeps it.
struct Kept<A: App> {
    session: Arc<Mutex<Session<A>>>,
    /// The connection that holds the session.
    owner: u64,
    /// When that connection dropped, if it did.
    left: Option<Instant>,
}

/// What the hello of a connection comes to.
enum Opened {
    /// The session's id and the first frame.
    Session(String, String),
    /// Another connection took the session over while this one waited for it.
    Moved,
    Full,
}

/// What one message from the browser comes to.
enum Step {
    Send(String),
    Ignore,
    /// The session is gone, or another connection holds it now.
    Gone,
}

impl<A> Live<A>
where
    A: App + 'static,
    A::State: Send,
{
    /// An app whose sessions each start with `start()`.
    pub fn new(start: impl Fn() -> A::State + Send + Sync + 'static) -> Live<A> {
        Live { start: Box::new(start), keep: KEEP, max: MAX_SESSIONS, sessions: Mutex::new(HashMap::new()), connections: AtomicU64::new(0) }
    }

    /// Keep a dropped session for `keep`, and hold at most `max` at once.
    pub fn limits(mut self, keep: Duration, max: usize) -> Live<A> {
        self.keep = keep;
        self.max = max;
        self
    }

    /// How many sessions are kept now.
    pub fn sessions(&self) -> usize {
        lock(&self.sessions).len()
    }

    /// The handler for the socket's route: `.route("GET", "/live", live.handler())`.
    pub fn handler(self: &Arc<Self>) -> Handler {
        let live = Arc::clone(self);
        Box::new(move |call: &Call| live.answer(call))
    }

    fn answer(self: &Arc<Self>, call: &Call) -> Response {
        // A page of another site could open the socket in a visitor's
        // browser, with the visitor's cookies.
        if from_elsewhere(call.request) {
            return Response::text(403, "a socket from a page of another site");
        }
        let handshake = match accept(call.request, &[]) {
            Ok(handshake) => handshake,
            Err(Refusal::Version) => return Response::text(426, "this server speaks WebSocket version 13"),
            Err(_) => return Response::text(400, "not a WebSocket handshake"),
        };
        let live = Arc::clone(self);
        handshake.response().switching(move |stream, early| {
            let mut socket = Socket::new(stream, Connection::server(Limits::new(MAX_MESSAGE)), early);
            live.drive(&mut socket);
        })
    }

    /// Runs one connection: the hello, then events until it closes.
    pub fn drive<S: Read + Write>(&self, socket: &mut Socket<S>) {
        let owner = self.connections.fetch_add(1, Ordering::Relaxed);
        let Ok(Some(Message::Text(hello))) = socket.recv() else { return };
        let asked = json::decode(&hello).ok().and_then(|v| v.get("session").and_then(Value::as_str).map(str::to_owned));
        let (id, first) = match self.open(asked.as_deref(), owner) {
            Opened::Session(id, first) => (id, first),
            Opened::Moved => {
                let _ = socket.close(CloseCode::NORMAL, MOVED);
                return;
            }
            Opened::Full => {
                let _ = socket.close(CloseCode::new(1013).unwrap_or(CloseCode::INTERNAL_ERROR), "too many sessions");
                return;
            }
        };
        if socket.send_text(&first).is_ok() {
            loop {
                let data = match socket.recv() {
                    Ok(Some(Message::Binary(data))) => data,
                    Ok(Some(Message::Text(_))) => continue,
                    Ok(None) | Err(_) => break,
                };
                match self.event(&id, owner, &data) {
                    Step::Send(frame) => {
                        if socket.send_text(&frame).is_err() {
                            break;
                        }
                    }
                    Step::Ignore => {}
                    Step::Gone => {
                        let _ = socket.close(CloseCode::NORMAL, MOVED);
                        return;
                    }
                }
            }
        }
        self.leave(&id, owner);
    }

    /// The session `asked` for if it is still kept, now held by `owner`, or
    /// a new one if there is room.
    fn open(&self, asked: Option<&str>, owner: u64) -> Opened {
        if let Some(id) = asked.filter(|id| id::is_id(id))
            && let Some(session) = self.take_over(id, owner)
        {
            // An event of the connection before may still be running.
            let session = lock(&session);
            match self.owner(id) {
                Some(now) if now == owner => return Opened::Session(id.to_owned(), tree_frame(Some(id), &session)),
                // A new session here would lose the visitor's state, and stay behind unused.
                Some(_) => return Opened::Moved,
                // That event's handler panicked, which ended the session.
                None => {}
            }
        }
        if !self.with_sessions(|sessions| self.has_room(sessions)) {
            return Opened::Full;
        }
        let id = id::new();
        let session = Session { runtime: Runtime::new((self.start)()), seq: 0 };
        let frame = tree_frame(Some(&id), &session);
        let mut new = Some(Kept { session: Arc::new(Mutex::new(session)), owner, left: None });
        // Others may have come while this one started.
        let has_room = self.with_sessions(|sessions| {
            let has_room = self.has_room(sessions);
            if has_room && let Some(new) = new.take() {
                sessions.insert(id.clone(), new);
            }
            has_room
        });
        if has_room { Opened::Session(id, frame) } else { Opened::Full }
    }

    fn has_room(&self, sessions: &HashMap<String, Kept<A>>) -> bool {
        sessions.len() < self.max
    }

    /// Runs `with` on the sessions, once those kept too long are out of the map.
    fn with_sessions<T>(&self, with: impl FnOnce(&mut HashMap<String, Kept<A>>) -> T) -> T {
        let now = Instant::now();
        let is_old = |s: &Kept<A>| s.left.is_some_and(|left| now.duration_since(left) >= self.keep);
        let mut sessions = lock(&self.sessions);
        let old: Vec<Kept<A>> = sessions.extract_if(|_, s| is_old(s)).map(|(_, s)| s).collect();
        let result = with(&mut sessions);
        drop(sessions);
        // Dropping a state runs the app's code, so the map is not locked here, and a panic there is no reason
        // to end the connection that came by, which may hold a session by now.
        for kept in old {
            let _ = catch_unwind(AssertUnwindSafe(|| drop(kept)));
        }
        result
    }

    /// The session `id`, if it is still kept, now held by `owner`.
    fn take_over(&self, id: &str, owner: u64) -> Option<Arc<Mutex<Session<A>>>> {
        self.with_sessions(|sessions| {
            let kept = sessions.get_mut(id)?;
            kept.owner = owner;
            kept.left = None;
            Some(Arc::clone(&kept.session))
        })
    }

    /// Which connection holds the session, if it is still there.
    fn owner(&self, id: &str) -> Option<u64> {
        lock(&self.sessions).get(id).map(|s| s.owner)
    }

    fn event(&self, id: &str, owner: u64, data: &[u8]) -> Step {
        let held = lock(&self.sessions).get(id).map(|s| Arc::clone(&s.session));
        let Some(session) = held else { return Step::Gone };
        let mut session = lock(&session);
        // Asked only now: it may have moved, or ended, while this waited for its turn.
        if self.owner(id) != Some(owner) {
            return Step::Gone;
        }
        let Some((seen, frame)) = data.split_first_chunk::<4>() else { return Step::Ignore };
        let Some((path, event)) = ui_web::event(frame) else { return Step::Ignore };
        // `live.js` sends none of these: somebody made it up.
        if matches!(event, Event::Custom { .. }) {
            return Step::Ignore;
        }
        // The path was found in a tree older than the server's: send the
        // whole tree rather than run the event on the wrong element.
        if u32::from_le_bytes(*seen) != session.seq {
            return Step::Send(tree_frame(None, &session));
        }
        let Ok(result) = catch_unwind(AssertUnwindSafe(|| session.runtime.event_at(&path, event))) else {
            // A handler panicked: the state may be half changed, so the
            // session ends rather than go on from it.
            lock(&self.sessions).remove(id);
            return Step::Gone;
        };
        session.seq = session.seq.wrapping_add(1);
        match result.patches {
            Ok(patches) => {
                let (stop, prevent) = (result.control.propagation_stopped(), result.control.default_prevented());
                let mut frame =
                    format!(r#"{{"seq":{},"stop":{stop},"prevent":{prevent},"patches":"#, session.seq);
                ui_web::list(&patches, &mut frame, ui_web::patch);
                frame.push('}');
                Step::Send(frame)
            }
            // The tree shown did not change, but the browser's view of it
            // is the one that counts: send it whole.
            Err(_) => Step::Send(tree_frame(None, &session)),
        }
    }

    /// The connection `owner` dropped: keep its session for `keep`.
    fn leave(&self, id: &str, owner: u64) {
        if let Some(session) = lock(&self.sessions).get_mut(id).filter(|s| s.owner == owner) {
            session.left = Some(Instant::now());
        }
    }
}

fn tree_frame<A: App>(id: Option<&str>, session: &Session<A>) -> String {
    let mut frame = String::from("{");
    if let Some(id) = id {
        frame.push_str("\"session\":");
        quote(id, &mut frame);
        frame.push(',');
    }
    frame.push_str(&format!(r#""seq":{},"tree":"#, session.seq));
    ui_web::tree(session.runtime.shown(), &mut frame);
    frame.push('}');
    frame
}

/// Whether the browser says the page that opened the socket is of
/// another site: an `Origin` whose host and port are not this `Host`.
fn from_elsewhere(request: &Request) -> bool {
    let Some(origin) = request.header("origin") else { return false };
    let site = origin.strip_prefix("https://").or_else(|| origin.strip_prefix("http://"));
    match (site, request.header("host")) {
        (Some(site), Some(host)) => !site.eq_ignore_ascii_case(host),
        _ => true,
    }
}

/// The sessions, even after a panic elsewhere: a session a panic could
/// have left half changed is removed under `catch_unwind`, not here.
fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}
