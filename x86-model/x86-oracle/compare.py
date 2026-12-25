#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs x86-64 instructions on this processor (cpu.c) and on the Lean model (Main.lean), and compares.

    compare.py [--count N] [--seed S] [--form NAME ...] [--chip CHIP] [--cc CC] [--oracle PATH] [--show K] [--list]

For each form (a mnemonic with an operand shape, say `add_rr`) it makes N random cases from the seed,
runs them on both, and compares the exception, the six status flags, 15 registers and 32 bytes of memory.
It asks the model twice:
- held to the manual of the processor's vendor. A flag that this leaves open may have either value, and
  the report counts those by form;
- held to the processor's own family, if it is one that the model describes. This leaves nothing open.
  `--chip zen3` asks for a family that the processor does not report, which the model does not claim.
It prints the first difference with the bytes, the text and the states.

Exit status: 0 if every case agrees, 1 if one differs or the model has no answer for it, 2 if the
comparison itself fails (a build, a missing program, the processor stopped on a case)."""
import argparse, os, random, re, shlex, subprocess, sys, tempfile, traceback
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS = {"CF": 1, "PF": 4, "AF": 0x10, "ZF": 0x40, "SF": 0x80, "OF": 0x800}
STATUS = sum(FLAGS.values())
SIZES = (8, 16, 32, 64)
NAMES = "rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15".split()
NUMBERS = [n for n in range(16) if n != 4]  # RSP is the processor's own
# The same addresses as in cpu.c and Main.lean: the instruction, and the memory that a case has, 16 bytes at the
# end of a page and 16 at the start of the next. A state is the 16 registers, then this window as four numbers.
CODE, WINDOW, WORDS = 0x20000000, 0x20010FF0, 4
NAMES += [f"[{WINDOW + 8 * n:#x}]" for n in range(WORDS)]
COMPARED = NUMBERS + list(range(16, 16 + WORDS))
rnd = random.Random()


class HarnessError(Exception):
    pass


class Reg:
    """A register operand: its number in the encoding, its size, and whether it is one of AH, CH, DH and BH."""

    def __init__(self, number, size, high=False):
        self.number, self.size, self.high = number, size, high

    def __str__(self):
        name = NAMES[self.number]
        if self.high:
            return name[1] + "h"
        if self.number >= 8:
            return name + {8: "b", 16: "w", 32: "d", 64: ""}[self.size]
        if self.size == 8:
            return name[1] + "l" if self.number < 4 else name[1:] + "l"
        return {16: name[1:], 32: "e" + name[1:], 64: name}[self.size]

    def code(self):
        return self.number + 4 if self.high else self.number

    def rex(self):
        return self.code() >> 3

    def modrm(self, digit, length):
        return bytes([0xC0 | (digit & 7) << 3 | self.code() & 7])

    def get(self, regs):
        return regs[self.number] >> (8 if self.high else 0) & (1 << self.size) - 1

    def put(self, regs, value):
        shift = 8 if self.high else 0
        mask = (1 << self.size) - 1 << shift
        regs[self.number] = regs[self.number] & ~mask | value << shift & mask


class Mem:
    """An operand in the window, addressed in any way that 64-bit code has without RSP and without FS or GS.
    Making it changes the registers of its address, so the other operands come first."""

    def __init__(self, regs, size, plain=False, whole=False):
        """`plain`: only registers that need no REX prefix, which AH, CH, DH and BH exclude. `whole`: inside one
        cache line, since Linux may slow down or stop a program that locks across two."""
        self.size, length = size, size // 8
        self.at = rnd.choice([at for at in range(8 * WORDS - length + 1) if not whole or not at < 16 < at + length])
        usable = [n for n in NUMBERS if n < 8 or not plain]
        self.kind = rnd.choice(["base", "base", "both", "both", "both", "index", "rip", "constant"])
        self.base = rnd.choice(usable) if self.kind in ("base", "both") else None
        self.index = rnd.choice(usable) if self.kind in ("index", "both") else None
        self.shift = rnd.randrange(4)
        self.narrow = rnd.random() < .15  # the prefix 0x67: a 32-bit address
        self.wide = self.base is None or rnd.random() < .4  # a displacement of four bytes, not of one or none
        self.disp = self.aim(regs)

    def aim(self, regs):
        """Makes the registers give the address. The displacement that this needs."""
        address, scale = WINDOW + self.at, 1 << self.shift
        if self.base is None and self.index is None:
            return address  # for RIP, `modrm` takes off where the instruction ends
        bits = 32 if self.wide else 8
        disp = rnd.choice([0, number(bits), rnd.getrandbits(bits)])
        disp -= (disp >> bits - 1) << bits
        if self.kind == "both" and self.base != self.index:
            regs[self.base] = address - disp - regs[self.index] * scale
        else:  # one register counts `times`, so the displacement gives way until that divides the rest
            times = {"base": 1, "index": scale, "both": 1 + scale}[self.kind]
            step = 1 if disp < 0 else -1
            while (address - disp) % times:
                disp += step
            only = self.index if self.base is None else self.base
            regs[only] = (address - disp) // times
            if self.kind == "index":  # the scale shifts the highest bits out
                regs[only] += rnd.randrange(scale) << 64 - self.shift
        for n in {self.base, self.index} - {None}:
            regs[n] %= 1 << 64
            if self.narrow:  # the upper half does not count
                regs[n] = regs[n] % (1 << 32) | rnd.getrandbits(32) << 32
        return disp

    def rex(self):
        return (self.index or 0) >> 3 << 1 | (self.base or 0) >> 3

    def modrm(self, digit, length):
        """ModRM, SIB and the displacement. `length` is how long the rest of the instruction is."""
        reg = (digit & 7) << 3
        if self.kind == "rip":
            return bytes([reg | 5]) + little(self.disp - CODE - length - 5, 32)
        low = 5 if self.base is None else self.base & 7
        if self.kind == "base" and low != 4:
            rm = [low]
        else:
            rm = [4, self.shift << 6 | (4 if self.index is None else self.index & 7) << 3 | low]
        if self.base is None:
            mod = 0
        elif self.wide:
            mod = 2
        else:
            mod = 1 if self.disp or low == 5 else 0
        disp = little(self.disp, 32 if self.wide else 8) if self.wide or mod else b""
        return bytes([mod << 6 | reg | rm[0], *rm[1:]]) + disp

    def get(self, regs):
        return sum(w << 64 * n for n, w in enumerate(regs[16:])) >> 8 * self.at & (1 << self.size) - 1

    def put(self, regs, value):
        window = sum(w << 64 * n for n, w in enumerate(regs[16:]))
        window ^= (self.get(regs) ^ value) << 8 * self.at
        regs[16:] = [window >> 64 * n & (1 << 64) - 1 for n in range(WORDS)]

    def __str__(self):
        parts = [NAMES[self.base]] if self.base is not None else []
        parts += [f"{NAMES[self.index]}*{1 << self.shift}"] if self.index is not None else []
        parts += [f"{self.disp:#x}"] if self.disp or not parts else []
        how = "rip-relative " * (self.kind == "rip") + "32-bit " * self.narrow
        return f"{ {8: 'byte', 16: 'word', 32: 'dword', 64: 'qword'}[self.size]} {how}[{' + '.join(parts)}]"


class Case:
    def __init__(self, form, code, text, regs, flags):
        self.form, self.code, self.text, self.regs, self.flags = form, code, text, regs, flags

    def line(self):
        return f"{self.code.hex()} {self.flags:x} " + " ".join(f"{r:x}" for r in self.regs)


def number(size):
    """A value of `size` bits: near a boundary, small, or any."""
    top = 1 << size
    edges = [0, 1, 2, top - 1, top - 2, top // 2, top // 2 - 1, top // 2 + 1, 15, 16, 255 % top]
    return rnd.choice([rnd.choice(edges), rnd.getrandbits(size), rnd.getrandbits(rnd.randint(1, size))])


def partner(size, b):
    """A value that carries, borrows, overflows or cancels with `b` exactly at the edge, or any."""
    top = 1 << size
    return rnd.choice([number(size), number(size), b, -b % top, (-b - 1) % top, (b - 1) % top, (b + 1) % top,
                       (top // 2 - b) % top, (b + top // 2) % top, ~b % top])


def registers():
    """The state before a case: 16 registers and the window."""
    regs = [number(64) for _ in range(16 + WORDS)]
    regs[4] = 0
    return regs


def flags():
    return rnd.getrandbits(12) & STATUS


def pick(size, count):
    """`count` register operands that one instruction can have: AH, CH, DH and BH exclude a REX prefix."""
    if size == 8 and rnd.random() < .3:
        return [Reg(rnd.randrange(4), 8, rnd.random() < .6) for _ in range(count)]
    return [Reg(rnd.choice(NUMBERS), size) for _ in range(count)]


def encode(size, opcode, rm, reg, imm=b"", lock=False):
    """`opcode` with `rm`, a register or memory. `reg` is a register, or the digit that extends the opcode."""
    digit = reg if isinstance(reg, int) else reg.code()
    rex = (size == 64) << 3 | (digit >> 3) << 2 | rm.rex()
    # SPL, BPL, SIL and DIL are those only with a REX prefix, which is otherwise there at random.
    low = [r for r in (rm, reg) if isinstance(r, Reg) and r.size == 8 and not r.high and 4 <= r.number < 8]
    high = [r for r in (rm, reg) if isinstance(r, Reg) and r.high]
    want = rex or low or (not high and rnd.random() < .1)
    start = (b"\xF0" * lock + b"\x67" * (isinstance(rm, Mem) and rm.narrow) + b"\x66" * (size == 16)
             + (bytes([0x40 | rex]) if want else b"") + opcode)
    return start + rm.modrm(digit, len(start) + len(imm)) + imm


def little(value, size):
    return (value % (1 << size)).to_bytes(size // 8, "little")


FORMS = {}


def form(name, make):
    def case(size=None):
        code, text, regs = make(size or rnd.choice(SIZES))
        return Case(name, code, text, regs, flags())
    FORMS[name] = case


def in_register(regs, size):
    a, = pick(size, 1)
    a.put(regs, number(size))
    return a


def in_memory(regs, size):
    a = Mem(regs, size)
    a.put(regs, number(size))
    return a


def in_memory_locked(regs, size):
    a = Mem(regs, size, whole=True)
    a.put(regs, number(size))
    return a


def places(locks):
    """Where the operand that an instruction changes can be: a letter for the form, how to make it, LOCK."""
    return [("r", in_register, False), ("m", in_memory, False)] + [("m", in_memory_locked, True)] * locks


def two_registers(mnemonic, base, swapped=True):
    """`base` with a byte or a full operand, and at base + 2 the same with the operands exchanged."""
    def make(size):
        regs, (a, b) = registers(), pick(size, 2)
        y = number(size)
        b.put(regs, y)
        if (a.number, a.high) != (b.number, b.high):
            a.put(regs, partner(size, y))
        if swapped and rnd.random() < .5:
            code = encode(size, bytes([base + 2 + (size > 8)]), b, a)
        else:
            code = encode(size, bytes([base + (size > 8)]), a, b)
        return code, f"{mnemonic} {a}, {b}", regs
    form(mnemonic + "_rr", make)


def register_and_memory(mnemonic, opcode, first, lock=False, least=8):
    """`opcode` is a function of the size. `first` says which operand the text has first, "m" or "r"."""
    def make(size):
        size = max(size, least)
        regs = registers()
        a = in_register(regs, size)
        m = Mem(regs, size, plain=a.high, whole=lock)
        m.put(regs, partner(size, a.get(regs)))
        text = f"{m}, {a}" if first == "m" else f"{a}, {m}"
        return encode(size, opcode(size), m, a, lock=lock), "lock " * lock + f"{mnemonic} {text}", regs
    form(mnemonic + ("_mr" if first == "m" else "_rm") + "_lock" * lock, make)


def constant(size, group, shape):
    """The opcode, the value and its bytes. ADD and the like also have 0x83, a sign-extended byte."""
    if shape == "short" and group == 0x80 and size > 8:
        value = number(8)
        value -= (value >> 7) << 8
        return b"\x83", value, little(value, 8)
    wide = min(size, 32)
    value = number(wide)
    value -= (value >> wide - 1) << wide if size == 64 else 0
    return bytes([group + (size > 8)]), value, little(value, wide)


def with_constant(mnemonic, group, digit, accumulator, locks):
    """`group` is the opcode for bytes."""
    def for_place(place, lock):
        def make(size):
            regs, shape = registers(), rnd.choice(["full", "short"] + ["accumulator"] * (place is in_register))
            opcode, value, imm = constant(size, group, shape)
            if shape == "accumulator":
                a = Reg(0, size)
                code = b"\x66" * (size == 16) + b"\x48" * (size == 64) + bytes([accumulator + (size > 8)]) + imm
            else:
                a = place(regs, size)
                code = encode(size, opcode, a, digit, imm, lock)
            a.put(regs, partner(size, value % (1 << size)))
            return code, "lock " * lock + f"{mnemonic} {a}, {value:#x}", regs
        return make
    for name, place, lock in places(locks):
        form(f"{mnemonic}_{name}i" + "_lock" * lock, for_place(place, lock))


def one_operand(mnemonic, group, digit, locks):
    def for_place(place, lock):
        def make(size):
            regs = registers()
            Reg(0, size).put(regs, number(size))  # for MUL and IMUL
            a = place(regs, size)
            code = encode(size, bytes([group + (size > 8)]), a, digit, lock=lock)
            return code, "lock " * lock + f"{mnemonic} {a}", regs
        return make
    for name, place, lock in places(locks):
        form(f"{mnemonic}_{name}" + "_lock" * lock, for_place(place, lock))


def shift(mnemonic, digit):
    def count(size):
        return rnd.choice([0, 1, 2, size - 1, size, size + 1, 31, 32, 63, 64, 255, rnd.getrandbits(8)]) % 256

    def for_place(place):
        def by_one(size):
            regs = registers()
            a = place(regs, size)
            return encode(size, bytes([0xD0 + (size > 8)]), a, digit), f"{mnemonic} {a}, 1", regs

        def by_constant(size):
            regs, n = registers(), count(size)
            a = place(regs, size)
            return encode(size, bytes([0xC0 + (size > 8)]), a, digit, bytes([n])), f"{mnemonic} {a}, {n}", regs

        def by_cl(size):
            regs, n = registers(), count(size)
            Reg(1, 8).put(regs, n)
            a = place(regs, size)
            if isinstance(a, Reg):  # it may be CL; an address with RCX has to keep it
                Reg(1, 8).put(regs, n)
            return encode(size, bytes([0xD2 + (size > 8)]), a, digit), f"{mnemonic} {a}, cl", regs
        return ("1", by_one), ("i", by_constant), ("cl", by_cl)
    for before, place in ("", in_register), ("m", in_memory):
        for name, make in for_place(place):
            form(f"{mnemonic}_{before}{name}", make)


for digit, mnemonic in enumerate("add or adc sbb and sub xor cmp".split()):
    base, locks = digit << 3, mnemonic != "cmp"
    two_registers(mnemonic, base)
    register_and_memory(mnemonic, lambda size, base=base: bytes([base + (size > 8)]), "m")
    register_and_memory(mnemonic, lambda size, base=base: bytes([base + 2 + (size > 8)]), "r")
    if locks:
        register_and_memory(mnemonic, lambda size, base=base: bytes([base + (size > 8)]), "m", lock=True)
    with_constant(mnemonic, 0x80, digit, base | 4, locks)
two_registers("test", 0x84, swapped=False)
register_and_memory("test", lambda size: bytes([0x84 + (size > 8)]), "m")
with_constant("test", 0xF6, 0, 0xA8, locks=False)
for mnemonic, group, digit in [("inc", 0xFE, 0), ("dec", 0xFE, 1), ("not", 0xF6, 2), ("neg", 0xF6, 3)]:
    one_operand(mnemonic, group, digit, locks=True)
for digit, mnemonic in [(0, "rol"), (1, "ror"), (2, "rcl"), (3, "rcr"), (4, "shl"), (5, "shr"), (7, "sar")]:
    shift(mnemonic, digit)
one_operand("mul", 0xF6, 4, locks=False)
one_operand("imul", 0xF6, 5, locks=False)


def divide(mnemonic, digit, signed):
    """The quotient is any that fits or one around the limits, so that some cases fault by one. A divisor that
    shares a register with the dividend, itself or by its address, leaves both as they come."""
    def dividend(size, divisor):
        top = 1 << size
        low, high = (-top // 2, top // 2) if signed else (0, top)
        if signed:
            divisor -= (divisor >> size - 1) << size
        quotient = rnd.choice([low + number(size), low + number(size), number(size - 1), low, high - 1, high,
                               low - signed])
        rest = rnd.choice([0, abs(divisor) - 1, rnd.randrange(abs(divisor))])
        negative = quotient * divisor < 0 or signed and not quotient and rnd.random() < .5
        return quotient * divisor + (-rest if negative else rest)

    def for_place(place):
        def make(size):
            regs = registers()
            a = place(regs, size)
            divisor = a.get(regs)
            used = {a.number} if isinstance(a, Reg) else {a.base, a.index}
            if divisor and not used & ({0} if size == 8 else {0, 2}):
                value = dividend(size, divisor)
                Reg(0, size).put(regs, value)
                (Reg(0, 8, high=True) if size == 8 else Reg(2, size)).put(regs, value >> size)
            return encode(size, bytes([0xF6 + (size > 8)]), a, digit), f"{mnemonic} {a}", regs
        return make
    form(mnemonic + "_r", for_place(in_register))
    form(mnemonic + "_m", for_place(in_memory))


divide("div", 6, signed=False)
divide("idiv", 7, signed=True)


def imul_rr(size):
    size = max(size, 16)
    regs, (a, b) = registers(), pick(size, 2)
    a.put(regs, number(size))
    b.put(regs, number(size))
    return encode(size, b"\x0F\xAF", b, a), f"imul {a}, {b}", regs


def imul_with_constant(place):
    def make(size):
        size = max(size, 16)
        regs, (a,) = registers(), pick(size, 1)
        b = place(regs, size)
        wide = rnd.choice([8, min(size, 32)])
        value = number(wide)
        value -= (value >> wide - 1) << wide
        code = encode(size, b"\x6B" if wide == 8 else b"\x69", b, a, little(value, wide))
        return code, f"imul {a}, {b}, {value:#x}", regs
    return make


form("imul_rr", imul_rr)
register_and_memory("imul", lambda size: b"\x0F\xAF", "r", least=16)
form("imul_rri", imul_with_constant(in_register))
form("imul_rmi", imul_with_constant(in_memory))


def build(cc, folder):
    out = os.path.join(folder, "cpu.exe")
    command = shlex.split(cc) + ["-O1", "-o", out, os.path.join(HERE, "cpu.c")]
    try:
        r = subprocess.run(command, capture_output=True, text=True)
    except OSError as e:
        raise HarnessError(f"the C compiler does not run: {e}")
    if r.returncode:
        raise HarnessError("cpu.c did not build:\n" + r.stderr[-3000:])
    return out


def run(command, cases):
    try:
        return subprocess.run(command, input="".join(c.line() + "\n" for c in cases), capture_output=True, text=True)
    except OSError as e:
        raise HarnessError(f"{command[0]} does not run: {e}")


def on_processor(cc, cases):
    """The name of the processor, and for each case the exception and then the flags, the registers and the memory."""
    with tempfile.TemporaryDirectory() as folder:
        r = run([build(cc, folder)], cases)
    lines = r.stdout.splitlines()
    if r.returncode or len(lines) != len(cases) + 1:
        at = len(lines) - 1
        case = f"{cases[at].code.hex()}  {cases[at].text}" if 0 <= at < len(cases) else "none"
        raise HarnessError(f"the processor stopped after {max(at, 0)} of {len(cases)} cases, status {r.returncode}; "
                           f"the next was {case}\n{r.stderr[-500:]}")
    return lines[0], [(line.split()[0], [int(x, 16) for x in line.split()[1:]]) for line in lines[1:]]


def held_to(oracle, processor, chip):
    """What to hold the model to: the names of the vendor and, if the model describes it, of the family."""
    m = re.match(r"(GenuineIntel|AuthenticAMD), .*, signature ([0-9a-f]+)", processor)
    if not m:
        raise HarnessError(f"the model has only Intel's and AMD's processors, and this is: {processor}")
    r = run([oracle, "family", m[2]], [])
    if r.returncode or not r.stdout.strip():
        raise HarnessError(f"the model does not name the family of {m[2]}: status {r.returncode}\n{r.stderr[-500:]}")
    family = r.stdout.strip()
    return [{"GenuineIntel": "intel", "AuthenticAMD": "amd"}[m[1]]] + [c for c in [chip or family] if c != "none"]


def on_model(oracle, name, cases):
    """For each case the exception, the bits that are 1 in every outcome and those that are in some, or why there is
    no answer."""
    size = -(-len(cases) // (os.cpu_count() or 1))  # one model for each core
    parts = [cases[i:i + size] for i in range(0, len(cases), size)]
    with ThreadPoolExecutor(len(parts)) as pool:
        done = list(pool.map(lambda part: run([oracle, name], part), parts))
    lines = []
    for part, r in zip(parts, done, strict=True):
        got = r.stdout.splitlines()
        if r.returncode or len(got) != len(part):
            raise HarnessError(f"the model gave {len(got)} answers to {len(part)} cases, status {r.returncode}\n"
                               + r.stderr[-1500:])
        lines += got
    answers = []
    for line in lines:
        if line.startswith("! "):
            answers.append(line[2:])
            continue
        exception, *x = line.split()
        x = [int(n, 16) for n in x]
        half = 1 + 16 + WORDS
        if len(x) != 2 * half:
            raise HarnessError(f"the model gave {len(x)} numbers in place of {2 * half}: {line[:200]}")
        answers.append((exception, x[:half], x[half:]))
    return answers


def differences(real, answer):
    """What differs, and the flags that the model leaves open."""
    if isinstance(answer, str):
        return [f"no answer: {answer}"], 0
    (raised, real), (expected, every, some) = real, answer
    wrong = [f"exception: processor {raised}, model {expected}"] * (raised != expected)
    wrong += [f"{NAMES[i]}: processor {real[1 + i]:#x}, model {every[1 + i]:#x}" + (" (or more)" if every[1 + i] != some[1 + i] else "")
              for i in COMPARED if not real[1 + i] == every[1 + i] == some[1 + i]]
    free = every[0] ^ some[0]
    wrong += [f"{name}: processor {int(bool(real[0] & bit))}, model {int(bool(every[0] & bit))}"
              for name, bit in FLAGS.items() if not free & bit and (real[0] ^ every[0]) & bit]
    return wrong, free


def show(state):
    names = " ".join(n for n, bit in FLAGS.items() if state[0] & bit) or "none"
    return f"flags {names}\n    " + " ".join(f"{NAMES[i]}={state[1 + i]:#x}" for i in COMPARED)


def report(name, forms, count, cases, real, answers, limit):
    """Prints what differs and the counts by form. The number of cases that differ."""
    bad, open_flags, shown = dict.fromkeys(forms, 0), {n: {} for n in forms}, 0
    faults = dict.fromkeys(forms, 0)
    for c, r, m in zip(cases, real, answers, strict=True):
        wrong, free = differences(r, m)
        faults[c.form] += r[0] != "none"
        for flag, bit in FLAGS.items():
            if free & bit:
                open_flags[c.form][flag] = open_flags[c.form].get(flag, 0) + 1
        if not wrong:
            continue
        bad[c.form] += 1
        if shown < limit:
            shown += 1
            print(f"DIFFERENCE from {name} in {c.form}: {c.code.hex()}  {c.text}\n  " + "\n  ".join(wrong))
            print("  before: " + show([c.flags] + c.regs))
            print("  processor after: " + show(r[1]))
            if not isinstance(m, str):
                print("  model after: " + show(m[1]))
    total = sum(bad.values())
    print(f"model of {name}: {len(cases) - total} of {len(cases)} cases agree")
    for n in forms:
        free = ", ".join(f"{k} {v}" for k, v in open_flags[n].items())
        print(f"  {n:11} {count - bad[n]:6} agree" + (f", {bad[n]} differ" if bad[n] else "")
              + (f"; faults: {faults[n]}" if faults[n] else "") + (f"; open: {free}" if free else ""))
    return total


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--count", type=int, default=500, help="cases for each form")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--form", nargs="+", help="only these forms")
    p.add_argument("--chip", help="hold the model to this family, whatever the processor reports")
    p.add_argument("--cc", default=os.environ.get("CC", "gcc" if os.name == "nt" else "cc"), help="C compiler for cpu.c")
    p.add_argument("--oracle", default=os.path.join(HERE, ".lake", "build", "bin", "x86-oracle" + ".exe" * (os.name == "nt")))
    p.add_argument("--show", type=int, default=1, help="how many differences to print in full")
    p.add_argument("--list", action="store_true", help="list the forms and stop")
    a = p.parse_args()
    if a.list:
        print("\n".join(FORMS))
        return 0
    names = a.form or list(FORMS)
    unknown = [n for n in names if n not in FORMS]
    if unknown or a.count < 1:
        raise HarnessError(f"no form {unknown[0]}; --list shows them" if unknown else "--count must be 1 or more")
    if not os.path.exists(a.oracle):
        raise HarnessError(f"there is no {a.oracle}: run `lake build` in {HERE}")
    cases = []
    for n in names:
        rnd.seed(f"{a.seed}/{n}")  # so the cases of a form do not depend on which others run
        cases += [FORMS[n]() for _ in range(a.count)]
    processor, real = on_processor(a.cc, cases)
    print(f"processor: {processor}\nseed {a.seed}, {a.count} cases for each of {len(names)} forms")
    oracle = os.path.abspath(a.oracle)
    held = held_to(oracle, processor, a.chip)
    if len(held) == 1:
        print("the model does not describe this family, so only the manual is compared")
    bad = [report(h, names, a.count, cases, real, on_model(oracle, h, cases), a.show) for h in held]
    return 1 if any(bad) else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except HarnessError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    except Exception:  # Python would exit with 1, which says that a case differs
        traceback.print_exc()
        sys.exit(2)
