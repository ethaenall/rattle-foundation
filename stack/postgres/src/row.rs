//! Rows and the typed getters. Every value arrives in text format (the
//! client never asks for binary), as the bytes the server sent.

use crate::error::Error;
use crate::message::Column;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Row {
    /// The bytes of the values, one after the other.
    bytes: Vec<u8>,
    /// Where each value starts and ends in `bytes`; `None` is SQL NULL.
    values: Vec<Option<(u32, u32)>>,
}

impl Row {
    /// A row with no values yet, and room for `columns` of them of `size` bytes in all.
    pub(crate) fn with_capacity(columns: usize, size: usize) -> Row {
        Row { bytes: Vec::with_capacity(size), values: Vec::with_capacity(columns) }
    }

    /// Adds the next value. A message has an `i32` length, so `u32` holds every position in its row.
    pub(crate) fn push(&mut self, value: Option<&[u8]>) {
        self.values.push(value.map(|value| {
            let start = self.bytes.len();
            self.bytes.extend_from_slice(value);
            (start as u32, self.bytes.len() as u32)
        }));
    }

    #[cfg(test)]
    pub(crate) fn new(values: Vec<Option<Vec<u8>>>) -> Row {
        let mut row = Row::with_capacity(0, 0);
        for value in &values {
            row.push(value.as_deref());
        }
        row
    }

    /// How many bytes the values have in all.
    pub(crate) fn size(&self) -> usize {
        self.bytes.len()
    }

    pub fn len(&self) -> usize {
        self.values.len()
    }

    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }

    /// The bytes of column `i`: `None` is SQL NULL.
    pub fn get(&self, i: usize) -> Result<Option<&[u8]>, Error> {
        let value = self.values.get(i).ok_or(Error::NoColumn(i))?;
        Ok(value.map(|(start, end)| &self.bytes[start as usize..end as usize]))
    }

    /// Column `i` as text. A value that is not UTF-8 is an error.
    pub fn get_text(&self, i: usize) -> Result<Option<&str>, Error> {
        match self.get(i)? {
            None => Ok(None),
            Some(bytes) => std::str::from_utf8(bytes).map(Some).map_err(|_| Error::BadValue("not UTF-8 text")),
        }
    }

    pub fn get_i64(&self, i: usize) -> Result<Option<i64>, Error> {
        self.get_text(i)?.map(|t| t.parse().map_err(|_| Error::BadValue("not an integer that fits 64 bits"))).transpose()
    }

    pub fn get_i32(&self, i: usize) -> Result<Option<i32>, Error> {
        self.get_text(i)?.map(|t| t.parse().map_err(|_| Error::BadValue("not an integer that fits 32 bits"))).transpose()
    }

    /// A `boolean`: the server writes `t` or `f` (anything else is an error).
    pub fn get_bool(&self, i: usize) -> Result<Option<bool>, Error> {
        match self.get_text(i)? {
            None => Ok(None),
            Some("t") => Ok(Some(true)),
            Some("f") => Ok(Some(false)),
            Some(_) => Err(Error::BadValue("not a boolean (t or f)")),
        }
    }
}

/// The answer to one statement.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rows {
    columns: Vec<Column>,
    rows: Vec<Row>,
    tag: String,
}

impl Rows {
    pub(crate) fn new(columns: Vec<Column>, rows: Vec<Row>, tag: String) -> Rows {
        Rows { columns, rows, tag }
    }

    /// Names and type OIDs; empty for a statement that returns no rows.
    pub fn columns(&self) -> &[Column] {
        &self.columns
    }

    pub fn len(&self) -> usize {
        self.rows.len()
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    pub fn get(&self, i: usize) -> Option<&Row> {
        self.rows.get(i)
    }

    pub fn iter(&self) -> std::slice::Iter<'_, Row> {
        self.rows.iter()
    }

    /// The index of the first column called `name`.
    pub fn column_index(&self, name: &str) -> Option<usize> {
        self.columns.iter().position(|c| c.name == name)
    }

    /// The command tag the server sent, such as `SELECT 3` or `UPDATE 2`.
    /// Empty for an empty query.
    pub fn tag(&self) -> &str {
        &self.tag
    }

    /// The count in the tag of `INSERT`, `UPDATE`, `DELETE`, `SELECT` and
    /// the like; `None` for commands that have none (`CREATE TABLE`, `BEGIN`).
    pub fn rows_affected(&self) -> Option<u64> {
        self.tag.rsplit(' ').next().and_then(|n| n.parse().ok())
    }
}

impl<'a> IntoIterator for &'a Rows {
    type Item = &'a Row;
    type IntoIter = std::slice::Iter<'a, Row>;
    fn into_iter(self) -> Self::IntoIter {
        self.rows.iter()
    }
}
