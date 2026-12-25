// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! Numbers, texts and runs of bytes, as the sections of a checked file have them.

#[inline]
pub fn put_uint(out: &mut Vec<u8>, mut v: u64) {
    loop {
        let b = (v & 0x7f) as u8;
        v >>= 7;
        if v == 0 {
            out.push(b);
            return;
        }
        out.push(b | 0x80);
    }
}

#[inline]
pub fn put_bytes(out: &mut Vec<u8>, b: &[u8]) {
    put_uint(out, b.len() as u64);
    out.extend_from_slice(b);
}

#[inline]
pub fn put_str(out: &mut Vec<u8>, s: &str) {
    put_bytes(out, s.as_bytes());
}

/// A cursor over a binary body (the pack's; the artifact's reads blob borrows it).
pub struct Reader<'a> {
    pub bytes: &'a [u8],
    pub pos: usize,
}

impl<'a> Reader<'a> {
    #[inline]
    pub fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        if self.bytes.len() - self.pos < n {
            return Err(format!("cut short at byte {}", self.pos));
        }
        let s = &self.bytes[self.pos..self.pos + n];
        self.pos += n;
        Ok(s)
    }
    #[inline]
    pub fn uint(&mut self) -> Result<u64, String> {
        match self.bytes.get(self.pos) {
            Some(&b) if b < 0x80 => {
                self.pos += 1;
                Ok(u64::from(b))
            }
            _ => self.long_uint(),
        }
    }
    fn long_uint(&mut self) -> Result<u64, String> {
        let mut v: u64 = 0;
        let mut shift = 0;
        loop {
            let b = self.take(1)?[0];
            if shift >= 64 {
                return Err(format!("an integer too long at byte {}", self.pos));
            }
            // (the tenth byte has room for one bit)
            if shift == 63 && b & 0x7e != 0 {
                return Err(format!("an integer too long at byte {}", self.pos));
            }
            v |= u64::from(b & 0x7f) << shift;
            if b & 0x80 == 0 {
                return Ok(v);
            }
            shift += 7;
        }
    }
    #[inline]
    pub fn hash(&mut self) -> Result<[u8; 32], String> {
        let mut h = [0u8; 32];
        h.copy_from_slice(self.take(32)?);
        Ok(h)
    }
    #[inline]
    pub fn bytes(&mut self) -> Result<&'a [u8], String> {
        let n = self.uint()? as usize;
        self.take(n)
    }
    #[inline]
    pub fn str(&mut self) -> Result<&'a str, String> {
        let b = self.bytes()?;
        std::str::from_utf8(b)
            .map_err(|_| format!("a string that is not UTF-8 before byte {}", self.pos))
    }
}

/// Moves `list` to a block of its own size, for lists of which a check keeps very many. `shrink_to_fit` is not enough: mimalloc leaves a block
/// as it is unless it shrinks to less than half.
pub fn fit<T>(list: &mut Vec<T>) {
    if list.len() < list.capacity() {
        let mut fitted = Vec::with_capacity(list.len());
        fitted.append(list);
        *list = fitted;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn uint(bytes: &[u8]) -> Result<u64, String> {
        Reader { bytes, pos: 0 }.uint()
    }

    #[test]
    fn a_number_of_64_bits_is_read_whole() {
        let mut bytes = Vec::new();
        put_uint(&mut bytes, u64::MAX);
        assert_eq!(bytes.len(), 10);
        assert_eq!(uint(&bytes), Ok(u64::MAX));
        assert_eq!(uint(&[0x80, 0x01]), Ok(128));
    }

    #[test]
    fn a_number_past_64_bits_is_refused() {
        // 2^64: the bit of the tenth byte that is left over
        let mut bytes = vec![0x80; 9];
        bytes.push(0x02);
        assert!(uint(&bytes).is_err());
        // 2^70 and a long run of zero groups
        *bytes.last_mut().unwrap() = 0x40;
        assert!(uint(&bytes).is_err());
        bytes.splice(0..0, [0x80; 2]);
        assert!(uint(&bytes).is_err());
    }
}
