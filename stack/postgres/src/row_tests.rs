//! A `DataRow` is read into one buffer for the row. These tests read the same bodies with the code that cut
//! each value into a `Vec` of its own (kept here as the reference), on valid rows and on rows that are broken
//! in every way a peer can break one, and require the same rows or the same refusals.

use crate::error::Error;
use crate::message::{decode_body, Backend};

/// The reader that was there before: one `Vec` for each value.
fn reference(body: &[u8]) -> Result<Vec<Option<Vec<u8>>>, Error> {
    struct Reader<'a>(&'a [u8]);
    impl<'a> Reader<'a> {
        fn take(&mut self, n: usize) -> Result<&'a [u8], Error> {
            if n > self.0.len() {
                return Err(Error::Protocol("a message is shorter than its fields"));
            }
            let (head, rest) = self.0.split_at(n);
            self.0 = rest;
            Ok(head)
        }
    }
    let mut r = Reader(body);
    let b = r.take(2)?;
    let n = i16::from_be_bytes([b[0], b[1]]);
    if n < 0 {
        return Err(Error::Protocol("a negative column count"));
    }
    if n as usize * 4 > r.0.len() {
        return Err(Error::Protocol("a row has more columns than bytes"));
    }
    let mut values = Vec::with_capacity(n as usize);
    for _ in 0..n {
        let b = r.take(4)?;
        let len = i32::from_be_bytes([b[0], b[1], b[2], b[3]]);
        if len == -1 {
            values.push(None);
        } else if len < 0 {
            return Err(Error::Protocol("a negative value length"));
        } else {
            values.push(Some(r.take(len as usize)?.to_vec()));
        }
    }
    if !r.0.is_empty() {
        return Err(Error::Protocol("a message has bytes left over"));
    }
    Ok(values)
}

struct Random(u64);

impl Random {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n.max(1)
    }
}

fn valid(random: &mut Random) -> Vec<u8> {
    let columns = random.below(12) as i16;
    let mut body = columns.to_be_bytes().to_vec();
    for _ in 0..columns {
        match random.below(4) {
            0 => body.extend((-1i32).to_be_bytes()),
            kind => {
                let len = if kind == 1 { 0 } else { random.below(40) as usize };
                body.extend((len as i32).to_be_bytes());
                body.extend((0..len).map(|_| random.next() as u8));
            }
        }
    }
    body
}

/// One of the ways a peer can break a body.
fn broken(random: &mut Random, mut body: Vec<u8>) -> Vec<u8> {
    match random.below(8) {
        0 => body.truncate(random.below(body.len() as u64 + 1) as usize),
        1 => body.extend((0..1 + random.below(6)).map(|_| random.next() as u8)),
        2 => {
            if !body.is_empty() {
                let at = random.below(body.len() as u64) as usize;
                body[at] ^= 1 << random.below(8);
            }
        }
        3 => {
            // A length that is negative, or beyond the message, or that swallows the rest.
            let at = 2 + random.below(body.len().saturating_sub(5) as u64) as usize;
            if at + 4 <= body.len() {
                let len = [i32::MIN, -2, -1, i32::MAX, 0x7fff_fff0, 1 << 24, random.next() as i32][random.below(7) as usize];
                body[at..at + 4].copy_from_slice(&len.to_be_bytes());
            }
        }
        4 => {
            // A count that is wrong, negative, or huge.
            let count = [i16::MIN, -1, 0, 1, i16::MAX, random.next() as i16][random.below(6) as usize];
            if body.len() >= 2 {
                body[..2].copy_from_slice(&count.to_be_bytes());
            }
        }
        5 => body.truncate(random.below(3) as usize),
        6 => body = (0..random.below(60)).map(|_| random.next() as u8).collect(),
        _ => {
            let at = random.below(body.len() as u64 + 1) as usize;
            body.insert(at, random.next() as u8);
        }
    }
    body
}

#[test]
fn a_row_is_read_as_it_was_by_the_code_that_cut_each_value_out() {
    let mut random = Random(0x9e37_79b9_7f4a_7c15);
    let (mut good, mut bad) = (0, 0);
    for case in 0..200_000 {
        let mut body = valid(&mut random);
        if case % 3 != 0 {
            body = broken(&mut random, body);
            if case % 7 == 0 {
                body = broken(&mut random, body);
            }
        }
        let new = decode_body(b'D', &body);
        let old = reference(&body);
        match (&new, &old) {
            (Ok(Backend::DataRow(row)), Ok(values)) => {
                good += 1;
                assert_eq!(row.len(), values.len(), "{body:?}");
                for (i, value) in values.iter().enumerate() {
                    assert_eq!(row.get(i).unwrap(), value.as_deref(), "{body:?} column {i}");
                }
                assert_eq!(row.get(values.len()), Err(Error::NoColumn(values.len())));
                assert_eq!(row.size(), values.iter().flatten().map(Vec::len).sum::<usize>());
            }
            (Err(a), Err(b)) => {
                bad += 1;
                assert_eq!(a, b, "{body:?}");
            }
            _ => panic!("the new reader and the old one differ on {body:?}: {new:?} against {old:?}"),
        }
    }
    // (The test must see both kinds, and plenty.)
    assert!(good > 50_000 && bad > 50_000, "{good} rows and {bad} refusals");
}

#[test]
fn a_row_of_empty_values_and_nulls_keeps_one_empty_buffer_and_counts_its_cells() {
    let mut body = 100i16.to_be_bytes().to_vec();
    for i in 0..100 {
        body.extend(if i % 2 == 0 { (-1i32).to_be_bytes() } else { 0i32.to_be_bytes() });
    }
    let Ok(Backend::DataRow(row)) = decode_body(b'D', &body) else { panic!("a row") };
    assert_eq!((row.len(), row.size()), (100, 0));
    assert_eq!(row.get(0).unwrap(), None);
    assert_eq!(row.get(1).unwrap(), Some(&b""[..]));
}

#[test]
fn a_negative_value_length_other_than_minus_one_is_refused_as_before() {
    for length in [-2i32, -3, -255, -65_536, i32::MIN + 1, i32::MIN] {
        for cells_before in 0..3u16 {
            let mut body = (cells_before + 1).to_be_bytes().to_vec();
            for _ in 0..cells_before {
                body.extend_from_slice(&1i32.to_be_bytes());
                body.push(b'x');
            }
            body.extend_from_slice(&length.to_be_bytes());
            body.extend_from_slice(b"padding that a wrong length could take");
            let new = decode_body(b'D', &body);
            let old = reference(&body);
            assert_eq!(new.as_ref().err(), old.as_ref().err(), "{length} after {cells_before} cells");
            assert!(new.is_err(), "{length} after {cells_before} cells");
        }
    }
    // -1 alone is NULL.
    let mut body = 1u16.to_be_bytes().to_vec();
    body.extend_from_slice(&(-1i32).to_be_bytes());
    assert!(matches!(decode_body(b'D', &body), Ok(Backend::DataRow(row)) if row.len() == 1 && row.get(0) == Ok(None)));
}
