//! Reading the answer to one `query`, as a state machine with no I/O.
//!
//! After `Parse, Bind, Describe, Execute, Sync` the server answers
//! `ParseComplete`, `BindComplete`, then `RowDescription` (or `NoData` for a
//! statement that returns no rows), `DataRow`s, `CommandComplete` (or
//! `EmptyQueryResponse`), and `ReadyForQuery` last ("Extended Query" in the
//! protocol docs).
//!
//! What it keeps, each with a test:
//! - The order is checked. A row before its description, a second
//!   description, a row with the wrong number of columns or a
//!   `ReadyForQuery` in the middle is a protocol error.
//! - After an `ErrorResponse` the server skips to `Sync`: nothing but
//!   notices and `ReadyForQuery` can follow (anything else is a protocol
//!   error), and the machine reads on to that `ReadyForQuery`, so the
//!   connection is in a known state. A fatal
//!   error ends at once: the server closes the connection.
//! - Notices and parameter changes are ignored in any state. `Connection`
//!   intercepts notifications before they reach this machine.
//! - The number of rows and the bytes of their values are limited, each value counting as its bytes and
//!   `CELL_BYTES` more.
//! - COPY is refused here (the COPY operations have their own calls in
//!   `copy`) and `PortalSuspended` (we never ask for a row limit) is refused.

use crate::error::{Error, ServerError};
use crate::message::{Backend, Column, TxStatus};
use crate::row::{Row, Rows};

#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub max_rows: usize,
    /// The sum of the sizes of all values in one result, each value counted as its bytes and `CELL_BYTES` more:
    /// what a NULL or an empty value costs, which is not nothing.
    pub max_bytes: usize,
}

/// What a value counts besides its bytes: twice the 12 that a `Row` keeps for one, whatever it holds. Without it
/// a row of 4,000 NULLs, 16 KB on the wire, is 48 KB in memory and counts as nothing, and a million of them fill
/// the memory of the machine before any limit is reached.
pub const CELL_BYTES: usize = 24;

enum State {
    ParseComplete,
    BindComplete,
    Description,
    Rows,
    Tag,
    /// The command is complete; only `ReadyForQuery` is left.
    Complete,
    /// An error was reported; only `ReadyForQuery` is left.
    Skipping(ServerError),
    /// Done, or failed: nothing more is taken.
    Closed,
}

pub struct Exchange {
    state: State,
    limits: Limits,
    columns: Vec<Column>,
    rows: Vec<Row>,
    bytes: usize,
    tag: String,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Outcome {
    More,
    /// The answer is complete and the connection is at `ReadyForQuery`.
    Done(Result<Rows, ServerError>, TxStatus),
    /// The server said FATAL: it is closing the connection.
    Fatal(ServerError),
}

impl Exchange {
    pub fn new(limits: Limits) -> Exchange {
        Exchange { state: State::ParseComplete, limits, columns: Vec::new(), rows: Vec::new(), bytes: 0, tag: String::new() }
    }

    pub fn on_message(&mut self, message: Backend) -> Result<Outcome, Error> {
        match message {
            Backend::Notice(_) | Backend::Notification { .. } | Backend::ParameterStatus { .. } | Backend::NegotiateProtocolVersion => {
                return Ok(Outcome::More);
            }
            Backend::CopyIn(_) | Backend::CopyOut(_) | Backend::CopyBoth(_) => {
                return Err(Error::Unsupported("the statement started a COPY; use copy_from_stdin or copy_to_stdout"));
            }
            Backend::Error(e) if e.is_fatal() => return Ok(Outcome::Fatal(e)),
            _ => {}
        }
        let wrong = Error::Protocol("a message that does not belong at this point of an answer");
        let state = std::mem::replace(&mut self.state, State::Closed);
        let next = match (state, message) {
            (State::Skipping(e), Backend::ReadyForQuery(status)) => return Ok(Outcome::Done(Err(e), status)),
            (State::Complete, Backend::ReadyForQuery(status)) => {
                let rows = Rows::new(std::mem::take(&mut self.columns), std::mem::take(&mut self.rows), std::mem::take(&mut self.tag));
                return Ok(Outcome::Done(Ok(rows), status));
            }
            (State::Closed | State::Skipping(_), _) => return Err(wrong),
            (_, Backend::Error(e)) => State::Skipping(e),
            (State::ParseComplete, Backend::ParseComplete) => State::BindComplete,
            (State::BindComplete, Backend::BindComplete) => State::Description,
            (State::Description, Backend::NoData) => State::Tag,
            (State::Description, Backend::RowDescription(columns)) => {
                self.columns = columns;
                State::Rows
            }
            (State::Rows, Backend::DataRow(row)) => {
                if row.len() != self.columns.len() {
                    return Err(Error::Protocol("a row has a different number of columns than its description"));
                }
                if self.rows.len() >= self.limits.max_rows {
                    return Err(Error::TooLarge("the number of rows"));
                }
                let size = CELL_BYTES * row.len() + row.size();
                self.bytes = self.bytes.checked_add(size).filter(|&b| b <= self.limits.max_bytes).ok_or(Error::TooLarge("the size of the result"))?;
                self.rows.push(row);
                State::Rows
            }
            (State::Rows | State::Tag, Backend::CommandComplete(tag)) => {
                self.tag = tag;
                State::Complete
            }
            (State::Description | State::Tag, Backend::EmptyQuery) => State::Complete,
            _ => return Err(wrong),
        };
        self.state = next;
        Ok(Outcome::More)
    }
}
