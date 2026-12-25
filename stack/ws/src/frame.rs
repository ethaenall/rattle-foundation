//! What the decoder and the encoder share: the opcodes of RFC 6455 section
//! 5.2, the longest control frame and the mask of section 5.3.

/// A frame's opcode. The ones that RFC 6455 reserves are not here: the
/// decoder refuses them, the encoder cannot write them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Opcode {
    Continuation = 0x0,
    Text = 0x1,
    Binary = 0x2,
    Close = 0x8,
    Ping = 0x9,
    Pong = 0xA,
}

impl Opcode {
    pub(crate) fn from_bits(bits: u8) -> Option<Opcode> {
        Some(match bits {
            0x0 => Opcode::Continuation,
            0x1 => Opcode::Text,
            0x2 => Opcode::Binary,
            0x8 => Opcode::Close,
            0x9 => Opcode::Ping,
            0xA => Opcode::Pong,
            _ => return None,
        })
    }

    /// Control frames have the top bit of the opcode set (section 5.5).
    pub(crate) fn is_control(self) -> bool {
        self as u8 & 0x8 != 0
    }
}

/// The most bytes in the payload of a control frame (section 5.5).
pub(crate) const MAX_CONTROL: usize = 125;

/// Appends `payload` to `out` with the mask of `key` put on or taken off, which is the same (section 5.3).
/// `payload` starts at byte `at` of its frame's payload, which says which byte of the key is next.
pub(crate) fn mask(payload: &[u8], mut key: [u8; 4], at: usize, out: &mut Vec<u8>) {
    key.rotate_left(at % 4);
    let from = out.len();
    out.extend_from_slice(payload);
    // Four bytes at a time, which the compiler turns into wider steps.
    for group in out[from..].chunks_mut(4) {
        for (byte, k) in group.iter_mut().zip(key) {
            *byte ^= k;
        }
    }
}
