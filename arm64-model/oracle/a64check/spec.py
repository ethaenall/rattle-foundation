# SPDX-License-Identifier: Apache-2.0
"""Independent A64 instruction words and integer semantics for the test programs.

The evaluator works on the program symbols, without decoding machine words or
calling either processor model. Arithmetic uses Python integers until an A64
register write truncates the result.
"""

_MASK = (1 << 64) - 1
_SIGN = 1 << 63
_N, _Z, _C, _V = 8, 4, 2, 1
_RET = 0xD65F03C0

# All operands are fixed. Conditional branches skip one instruction (+8 bytes).
# BL jumps from the third word to the first word after the frame (+16 bytes).
_WORDS = {
    "a": (0x8B010000,),  # add  x0,x0,x1
    "s": (0xCB010000,),  # sub  x0,x0,x1
    "x": (0xCA010000,),  # eor  x0,x0,x1
    "f": (0xCA003400,),  # eor  x0,x0,x0,lsl #13
    "t": (0x8B000800,),  # add  x0,x0,x0,lsl #2
    "m": (0xCB011C00,),  # sub  x0,x0,x1,lsl #7
    "p": (0xAB010000,),  # adds x0,x0,x1
    "q": (0xEB010000,),  # subs x0,x0,x1
    "k": (0xEA010000,),  # ands x0,x0,x1
    "v": (0xEB01001F,),  # cmp  x0,x1
    "e": (0x54000040, 0x91000400),  # b.eq / add x0,x0,#1
    "l": (0x5400004B, 0xD1000400),  # b.lt / sub x0,x0,#1
    "b": (0x54000042, 0xCA010000),  # b.cs / eor x0,x0,x1
    "z": (0xB4000040, 0x8B010000),  # cbz x0 / add x0,x0,x1
    "c": (0xA9BF7BFD, 0x910003FD, 0x94000004, 0x8B010000, 0xA8C17BFD, _RET),
}


def _validate(program: str) -> None:
    if type(program) is not str or len(program) > 48 or program.count("c") > 32:
        raise ValueError("expected up to 48 symbols including at most 32 calls")
    for op in program:
        if op not in _WORDS:
            raise ValueError(f"unknown program symbol {op!r}")


def encode(program: str) -> list[int]:
    """Return instruction words in memory order, including the final RET."""
    _validate(program)
    return [word for op in program for word in _WORDS[op]] + [_RET]


def _signed(value: int) -> int:
    return value - (1 << 64) if value & _SIGN else value


def _nz(value: int) -> int:
    return _N if value & _SIGN else _Z if value == 0 else 0


def evaluate(program: str, x: int, y: int, nzcv: int) -> tuple[int, int, int]:
    """Return final X0, the four NZCV bits and the dynamic instruction count."""
    _validate(program)
    if any(type(v) is not int or not 0 <= v <= _MASK for v in (x, y)):
        raise ValueError("expected unsigned 64-bit inputs")
    if type(nzcv) is not int or not 0 <= nzcv < 16:
        raise ValueError("expected a four-bit NZCV value")

    # Each symbol costs one step, plus any fall-through or call overhead.
    steps = len(program) + 1  # include the leaf RET
    frames = 0
    for op in program:
        if op == "a":
            x += y
        elif op == "s":
            x -= y
        elif op == "x":
            x ^= y
        elif op == "f":
            x ^= x << 13
        elif op == "t":
            x += x << 2
        elif op == "m":
            x -= y << 7
        elif op in ("p", "q", "v"):
            add = op == "p"
            signed = _signed(x) + _signed(y) if add else _signed(x) - _signed(y)
            result = (x + y if add else x - y) & _MASK
            carry = x + y > _MASK if add else x >= y  # subtraction sets C on no borrow
            overflow = not -_SIGN <= signed < _SIGN
            nzcv = _nz(result) | (_C if carry else 0) | (_V if overflow else 0)
            if op != "v":  # CMP discards the result
                x = result
        elif op == "k":
            x &= y
            nzcv = _nz(x)  # ANDS clears C and V
        elif op == "e":
            if not nzcv & _Z:
                x += 1
                steps += 1
        elif op == "l":
            if bool(nzcv & _N) == bool(nzcv & _V):
                x -= 1
                steps += 1
        elif op == "b":
            if not nzcv & _C:
                x ^= y
                steps += 1
        elif op == "z":
            if x != 0:
                x += y
                steps += 1
        elif op == "c":
            # The suffix of this program is the callee. Each caller adds the
            # unchanged Y after return, without setting flags.
            frames += 1
            steps += 5  # STP, MOV, BL, ADD, LDP, RET cost six in total
        x &= _MASK
    return (x + frames * y) & _MASK, nzcv, steps
