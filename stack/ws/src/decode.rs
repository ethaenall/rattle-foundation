//! Reading frames (RFC 6455 section 5) from bytes in any split, and putting
//! the fragments of a message back together.
//!
//! Owns: `Decoder`, `Limits`, `Role`, `Event` and `Message`.
//! Never absorbs: the socket, or what to answer to an event (`connection`).
//! The properties it keeps, tested in `tests.rs`: the events are the same
//! however the input is split, down to a byte at a time; a masked frame is
//! required of a client and refused from a server (section 5.1 and 5.3); a
//! reserved bit (RSV1 excepted when `permessage-deflate` is negotiated, see
//! below), a reserved opcode, a length that is not in its shortest
//! form or has its top bit set, a control frame over 125 bytes or without
//! FIN, a continuation with nothing to continue and a new message inside an
//! unfinished one are each refused as soon as the bytes that show them have
//! arrived, before the payload; a control frame may sit between the
//! fragments of a message; a frame or message over its limit is refused
//! when its header is read, before one byte of it is held, so without
//! `permessage-deflate` the decoder never holds more than the message
//! limit, one control payload and a header; text is checked as UTF-8 byte
//! by byte, across fragment borders, and refused at the first byte that
//! cannot be valid; after a close frame no more bytes are accepted, and
//! after an error none are either.
//!
//! With `permessage-deflate` negotiated (`new_deflate`), RSV1 is accepted on
//! the first frame of a data message and the reassembled payload is
//! decompressed before the event is given; RSV1 on a control or continuation
//! frame, or when the extension was not negotiated, is an error. The
//! `max_message` limit applies after decompression. The bytes of a message
//! are held until its last fragment arrives: with the extension on, the
//! compressed payload is bounded by `max_frame` in total, and finishing the
//! message holds it together with the decompressed output of up to
//! `max_message` bytes; a streaming API would need a different return type.

use crate::close::{parse_close, Close, Error};
use crate::frame::{mask, Opcode, MAX_CONTROL};
use crate::utf8::Utf8;

/// Which end of the connection is reading.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    /// Reads frames from a client: they must be masked.
    Server,
    /// Reads frames from a server: they must not be masked.
    Client,
}

/// How much the decoder may hold (RFC 6455 section 10.4).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// The most payload bytes in one data frame.
    pub max_frame: usize,
    /// The most bytes in one message, all its fragments together.
    pub max_message: usize,
}

impl Limits {
    /// A message limit of the caller's, and a frame limit that is the same.
    pub fn new(max_message: usize) -> Limits {
        Limits { max_frame: max_message, max_message }
    }
}

/// A whole data message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Message {
    Text(String),
    Binary(Vec<u8>),
}

/// What the decoder found.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Event {
    /// The last fragment of a message arrived.
    Message(Message),
    /// The peer asks for a pong with this same payload (section 5.5.2).
    Ping(Vec<u8>),
    Pong(Vec<u8>),
    /// The peer starts the closing handshake: with no body, or a code and a
    /// reason. This is the last event; after it the decoder takes no bytes.
    Close(Option<Close>),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
    Text,
    Binary,
}

/// A frame whose header is read and whose payload is coming.
#[derive(Clone, Copy, Debug)]
struct Frame {
    opcode: Opcode,
    fin: bool,
    key: [u8; 4],
    /// Payload bytes not yet read.
    left: usize,
    /// Payload bytes read, which says which byte of the key is next.
    done: usize,
}

#[derive(Clone, Copy, Debug)]
enum Phase {
    Reading,
    /// A close frame was read: nothing may follow.
    Closed,
    Failed(Error),
}

/// Reads frames. See the module doc.
#[derive(Debug)]
pub struct Decoder {
    role: Role,
    limits: Limits,
    phase: Phase,
    /// The header read so far: at most 2 + 8 + 4 bytes.
    head: [u8; 14],
    have: usize,
    frame: Option<Frame>,
    /// The type of the message that is not finished.
    open: Option<Kind>,
    /// The data so far of the message that is not finished.
    message: Vec<u8>,
    utf8: Utf8,
    /// The payload of the control frame in progress.
    control: Vec<u8>,
    /// Whether `permessage-deflate` is negotiated: RSV1 may be set on the
    /// first frame of a data message, and such a message is decompressed.
    deflate: bool,
    /// Whether the message in progress carries RSV1 (its payload is
    /// compressed). Set when the first frame of the message is read.
    compressed: bool,
}

impl Decoder {
    pub fn new(role: Role, limits: Limits) -> Decoder {
        Decoder {
            role,
            limits,
            phase: Phase::Reading,
            head: [0; 14],
            have: 0,
            frame: None,
            open: None,
            message: Vec::new(),
            utf8: Utf8::new(),
            control: Vec::new(),
            deflate: false,
            compressed: false,
        }
    }

    /// A decoder for a connection that negotiated `permessage-deflate`
    /// (RFC 7692): RSV1 is accepted on the first frame of a data message,
    /// and the reassembled payload is decompressed before the event is
    /// given. The `max_message` limit applies after decompression.
    pub fn new_deflate(role: Role, limits: Limits) -> Decoder {
        Decoder { deflate: true, ..Decoder::new(role, limits) }
    }

    /// How many payload bytes the decoder holds now: the message in
    /// progress — up to `max_message` bytes, or `max_frame` compressed
    /// bytes with `permessage-deflate` — and one control payload (125
    /// bytes).
    pub fn buffered(&self) -> usize {
        self.message.len() + self.control.len()
    }

    /// Takes bytes from the front of `input` and returns how many it used,
    /// and an event if one is complete. It stops after an event, so call it
    /// again with the rest; with no event it has used all of `input`. After
    /// an `Err` the connection is to be failed (`connection::Connection::fail`)
    /// and the decoder repeats that error and takes nothing.
    pub fn feed(&mut self, input: &[u8]) -> Result<(usize, Option<Event>), Error> {
        match self.phase {
            Phase::Failed(error) => return Err(error),
            Phase::Closed if !input.is_empty() => {
                return self.fail(Error::Protocol("bytes after a close frame"));
            }
            Phase::Closed => return Ok((0, None)),
            Phase::Reading => {}
        }
        match self.step(input) {
            Ok(done) => Ok(done),
            Err(error) => self.fail(error),
        }
    }

    fn fail(&mut self, error: Error) -> Result<(usize, Option<Event>), Error> {
        self.phase = Phase::Failed(error);
        // Nothing is read after a failure, so nothing needs to be kept.
        self.message = Vec::new();
        self.control = Vec::new();
        Err(error)
    }

    fn step(&mut self, input: &[u8]) -> Result<(usize, Option<Event>), Error> {
        let mut used = 0;
        while used < input.len() {
            let Some(frame) = self.frame.as_mut() else {
                self.head[self.have] = input[used];
                used += 1;
                self.have += 1;
                if let Some(frame) = self.read_head()? {
                    self.have = 0;
                    self.frame = Some(frame);
                    if frame.left == 0 {
                        if let Some(event) = self.finish()? {
                            return Ok((used, Some(event)));
                        }
                    }
                }
                continue;
            };
            let take = frame.left.min(input.len() - used);
            let chunk = &input[used..used + take];
            used += take;
            let (key, done) = (frame.key, frame.done);
            frame.left -= take;
            frame.done += take;
            let finished = frame.left == 0;
            self.payload(chunk, key, done)?;
            if finished {
                if let Some(event) = self.finish()? {
                    return Ok((used, Some(event)));
                }
            }
        }
        Ok((used, None))
    }

    /// Looks at the header bytes that have come, and refuses whatever they
    /// already show to be wrong. `Some` once the header is whole.
    fn read_head(&mut self) -> Result<Option<Frame>, Error> {
        let head = &self.head[..self.have];
        let first = head[0];
        let rsv1 = first & 0x40 != 0;
        if first & 0x30 != 0 || (rsv1 && !self.deflate) {
            return Err(Error::Protocol("a reserved bit is set"));
        }
        let opcode = Opcode::from_bits(first & 0x0F).ok_or(Error::Protocol("a reserved opcode"))?;
        let fin = first & 0x80 != 0;
        if opcode.is_control() && !fin {
            return Err(Error::Protocol("a control frame is fragmented"));
        }
        // RSV1 is only valid on the first frame of a data message.
        if rsv1 && (opcode.is_control() || opcode == Opcode::Continuation) {
            return Err(Error::Protocol("RSV1 on a control or continuation frame"));
        }
        match (opcode, self.open) {
            (Opcode::Continuation, None) => {
                return Err(Error::Protocol("a continuation frame with no message to continue"));
            }
            (Opcode::Text | Opcode::Binary, Some(_)) => {
                return Err(Error::Protocol("a new message inside an unfinished one"));
            }
            _ => {}
        }
        // A new data message: record whether its payload is compressed.
        if self.open.is_none() && !opcode.is_control() {
            self.compressed = rsv1;
        }
        let Some(&second) = head.get(1) else { return Ok(None) };
        let masked = second & 0x80 != 0;
        match (self.role, masked) {
            (Role::Server, false) => return Err(Error::Protocol("a client frame is not masked")),
            (Role::Client, true) => return Err(Error::Protocol("a server frame is masked")),
            _ => {}
        }
        let short = (second & 0x7F) as usize;
        if opcode.is_control() && short > MAX_CONTROL {
            return Err(Error::Protocol("a control frame over 125 bytes"));
        }
        let extra = match short {
            126 => 2,
            127 => 8,
            _ => 0,
        };
        if head.len() < 2 + extra {
            return Ok(None);
        }
        let length = match extra {
            0 => short as u64,
            2 => u16::from_be_bytes([head[2], head[3]]) as u64,
            _ => u64::from_be_bytes([head[2], head[3], head[4], head[5], head[6], head[7], head[8], head[9]]),
        };
        if length >> 63 != 0 {
            return Err(Error::Protocol("a length with its top bit set"));
        }
        // The shortest form: 126 and 127 are for lengths the 7 bits cannot hold (section 5.2).
        if (extra == 2 && length < 126) || (extra == 8 && length < 65536) {
            return Err(Error::Protocol("a length not in its shortest form"));
        }
        if !opcode.is_control() {
            if length > self.limits.max_frame as u64 {
                return Err(Error::TooBig("a frame over the limit"));
            }
            if self.compressed {
                // A compressed payload is bounded by max_frame in total, to
                // prevent memory exhaustion; the message limit applies after
                // decompression.
                if (self.message.len() as u64).saturating_add(length) > self.limits.max_frame as u64 {
                    return Err(Error::TooBig("a compressed message over the limit"));
                }
            } else if (self.message.len() as u64).saturating_add(length) > self.limits.max_message as u64 {
                return Err(Error::TooBig("a message over the limit"));
            }
        }
        let total = 2 + extra + if masked { 4 } else { 0 };
        if head.len() < total {
            return Ok(None);
        }
        let mut key = [0; 4];
        if masked {
            key.copy_from_slice(&head[2 + extra..total]);
        }
        match opcode {
            Opcode::Text => self.open = Some(Kind::Text),
            Opcode::Binary => self.open = Some(Kind::Binary),
            _ => {}
        }
        Ok(Some(Frame { opcode, fin, key, left: length as usize, done: 0 }))
    }

    /// Takes payload bytes of the current frame: unmasks them and holds them.
    fn payload(&mut self, chunk: &[u8], key: [u8; 4], done: usize) -> Result<(), Error> {
        let Some(frame) = self.frame else { return Ok(()) };
        if frame.opcode.is_control() {
            mask(chunk, key, done, &mut self.control);
            return Ok(());
        }
        let before = self.message.len();
        mask(chunk, key, done, &mut self.message);
        if self.open == Some(Kind::Text) && !self.compressed && !self.utf8.push_all(&self.message[before..]) {
            return Err(Error::BadUtf8("invalid UTF-8 in a text message"));
        }
        Ok(())
    }

    /// The current frame is whole: the event it makes, if any.
    fn finish(&mut self) -> Result<Option<Event>, Error> {
        let Some(frame) = self.frame.take() else { return Ok(None) };
        match frame.opcode {
            Opcode::Ping => Ok(Some(Event::Ping(std::mem::take(&mut self.control)))),
            Opcode::Pong => Ok(Some(Event::Pong(std::mem::take(&mut self.control)))),
            Opcode::Close => {
                let close = parse_close(&self.control)?;
                self.control = Vec::new();
                self.phase = Phase::Closed;
                Ok(Some(Event::Close(close)))
            }
            _ if !frame.fin => Ok(None),
            _ => {
                let mut data = std::mem::take(&mut self.message);
                let kind = self.open.take();
                let utf8 = std::mem::replace(&mut self.utf8, Utf8::new());
                let compressed = std::mem::take(&mut self.compressed);
                // A message that carried RSV1 is decompressed here. The
                // size limit applies to the decompressed message: an output
                // over it is `TooBig` (section 10.4), a payload that does
                // not inflate is a protocol error.
                if compressed {
                    data = crate::deflate::decompress(&data, self.limits.max_message).map_err(|error| match error {
                        compress::Error::TooLarge => Error::TooBig("a message over the limit after decompression"),
                        _ => Error::Protocol("a compressed payload that does not inflate"),
                    })?;
                }
                match kind {
                    Some(Kind::Text) if !compressed && !utf8.at_boundary() => {
                        Err(Error::BadUtf8("a text message ends inside a character"))
                    }
                    Some(Kind::Text) => String::from_utf8(data)
                        .map(|text| Some(Event::Message(Message::Text(text))))
                        .map_err(|_| Error::BadUtf8("invalid UTF-8 in a text message")),
                    _ => Ok(Some(Event::Message(Message::Binary(data)))),
                }
            }
        }
    }
}
