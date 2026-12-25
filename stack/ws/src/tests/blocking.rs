use super::*;
use crate::blocking::Socket;
use crate::close::CloseCode;
use crate::connection::{Connection, State};
use crate::decode::{Limits, Message};
use std::io::{Cursor, ErrorKind, Read, Write};

/// Reads `input` a few bytes at a time and keeps what is written.
struct Pipe {
    input: Cursor<Vec<u8>>,
    output: Vec<u8>,
}

impl Read for Pipe {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = buf.len().min(3);
        self.input.read(&mut buf[..n])
    }
}

impl Write for Pipe {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.output.write(buf)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// A server's socket that reads `frames`, the first `early` bytes of them
/// as if read with the handshake.
fn server_over(frames: Vec<u8>, early: usize) -> Socket<Pipe> {
    let (first, rest) = frames.split_at(early.min(frames.len()));
    let pipe = Pipe { input: Cursor::new(rest.to_vec()), output: Vec::new() };
    Socket::new(pipe, Connection::server(Limits::new(1 << 20)), first.to_vec())
}

fn written(socket: Socket<Pipe>) -> Vec<u8> {
    socket.into_inner().output
}

#[test]
fn recv_gives_messages_in_order_and_answers_pings_and_the_close() {
    let frames = [
        client(TEXT, b"one"),
        client(PING, b"are you there"),
        client(BINARY, &[2, 2]),
        client(TEXT_MORE, b"thr"),
        client(LAST, b"ee"),
        client(CLOSE, b"\x03\xE8bye"),
    ]
    .concat();
    for early in [0, 5, frames.len()] {
        let mut socket = server_over(frames.clone(), early);
        assert_eq!(socket.recv().unwrap(), Some(Message::Text("one".into())));
        assert_eq!(socket.recv().unwrap(), Some(Message::Binary(vec![2, 2])));
        assert_eq!(socket.recv().unwrap(), Some(Message::Text("three".into())));
        assert_eq!(socket.recv().unwrap(), None, "the peer closed");
        assert_eq!(socket.state(), State::Closed);
        assert_eq!(socket.recv().unwrap(), None, "and nothing more is read");
        assert_eq!(socket.send_text("late").unwrap_err().kind(), ErrorKind::NotConnected);
        let out = written(socket);
        assert_eq!(out, [unmasked(PONG, b"are you there"), unmasked(CLOSE, b"\x03\xE8")].concat(), "early {early}");
    }
}

#[test]
fn a_fault_or_an_early_end_is_an_error_and_a_fault_sends_its_close() {
    let mut socket = server_over(unmasked(TEXT, b"not masked"), 0);
    assert_eq!(socket.recv().unwrap_err().kind(), ErrorKind::InvalidData);
    assert_eq!(socket.state(), State::Closed);
    let out = written(socket);
    assert_eq!(&out[..2], &[0x88, out[1]]);
    assert_eq!(&out[2..4], &1002u16.to_be_bytes(), "a protocol error");
    // A stream that ends inside a frame, or before any close.
    for cut in [client(TEXT, b"cut")[..4].to_vec(), Vec::new()] {
        let mut socket = server_over(cut, 0);
        assert_eq!(socket.recv().unwrap_err().kind(), ErrorKind::UnexpectedEof);
    }
}

#[test]
fn close_waits_for_the_peers_close_and_drops_what_comes_before_it() {
    let frames = [client(TEXT, b"in flight"), client(CLOSE, b"\x03\xE8")].concat();
    let mut socket = server_over(frames, 0);
    socket.send_text("hi").unwrap();
    socket.close(CloseCode::NORMAL, "done").unwrap();
    assert_eq!(socket.state(), State::Closed);
    assert_eq!(socket.recv().unwrap(), None);
    let out = written(socket);
    assert_eq!(out, [unmasked(TEXT, b"hi"), unmasked(CLOSE, b"\x03\xE8done")].concat());
    // A peer that hangs up instead of closing: an error, after our close went out.
    let mut socket = server_over(Vec::new(), 0);
    assert_eq!(socket.close(CloseCode::NORMAL, "").unwrap_err().kind(), ErrorKind::UnexpectedEof);
}

/// Takes two bytes of the first write and then times out; later writes are taken whole.
struct Stalls {
    output: Vec<u8>,
    calls: usize,
}

impl Read for Stalls {
    fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
        Ok(0)
    }
}

impl Write for Stalls {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.calls += 1;
        let taken = match self.calls {
            1 => 2,
            2 => return Err(ErrorKind::TimedOut.into()),
            _ => buf.len(),
        };
        self.output.extend_from_slice(&buf[..taken]);
        Ok(taken)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

#[test]
fn nothing_is_written_after_a_write_that_failed() {
    let stream = Stalls { output: Vec::new(), calls: 0 };
    let mut socket = Socket::new(stream, Connection::server(Limits::new(1 << 20)), Vec::new());
    assert_eq!(socket.send_text("first").unwrap_err().kind(), ErrorKind::TimedOut);
    assert_eq!(socket.send_text("second").unwrap_err().kind(), ErrorKind::BrokenPipe);
    assert_eq!(socket.into_inner().output.len(), 2, "a second frame went into the middle of the first");
}
