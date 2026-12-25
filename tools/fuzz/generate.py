#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Write a random small program that both rustc and Rattle's Rust dialect should accept.

    python3 tools/fuzz/generate.py SEED

The same seed gives the same program. The program ends by itself and prints its state. One seed in five may panic (overflow,
division by zero, bad index, `unwrap` of `None`); the others cannot. The text has no `#![dialect(Rust)]` line: run.py adds it.
"""
import math
import random
import struct
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from gen_refs import MAX_LEN, Refs  # noqa: E402
from gen_abi import Abi  # noqa: E402
from gen_closures import Closures  # noqa: E402
from gen_counted import Counted  # noqa: E402
from gen_edges import Edges  # noqa: E402
from gen_effects import Effects  # noqa: E402
from gen_patterns import Patterns  # noqa: E402
from gen_kernels import Kernels  # noqa: E402
from gen_more import More  # noqa: E402
from gen_text import Text  # noqa: E402
from gen_traits import Traits  # noqa: E402
from gen_unsafe import Unsafe  # noqa: E402

INTS = {"i8": 8, "i16": 16, "i32": 32, "i64": 64, "u8": 8, "u16": 16, "u32": 32, "u64": 64,
        "i128": 128, "u128": 128, "isize": 64, "usize": 64}
NARROW = ["i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64"]
MAX_VEC = MAX_LEN
# Groups of constructs. A seed takes each group with probability FEATURE_P, so that a construct that Rattle refuses
# spoils only the seeds that have it. `generate(seed, allowed)` leaves out the groups that are not in `allowed`.
FEATURES = ["ints", "intops", "floats", "refs", "slices", "strings", "fmt", "closures", "traits", "dyn", "drop", "order", "consts",
            "atomics", "collections", "unsafe", "layout", "patterns", "abi", "kernels", "counted", "captures"]
# Groups that came later. A seed takes them by a draw of its own (`edge_rng`), so that a seed that takes none of them makes the
# program that it made before they existed.
EDGE_FEATURES = ["shifts", "casts", "tryops", "flow", "exits"]
MORE_FEATURES = ["recenums", "wheres", "implargs", "updates", "threads"]  # the next five, drawn from `more_rng` in the same way
FEATURES = FEATURES + EDGE_FEATURES + MORE_FEATURES
FLOAT_KINDS = ["flet", "fassign", "fcompound", "fprint", "fif", "fto"]
REFS_KINDS = ["rscalar", "rarray", "rstruct", "rswap"]
SLICE_KINDS = ["sread", "swrite", "spattern", "sdestructure"]
TEXT_KINDS = ["tlet", "tset", "tmut", "tint", "tprint", "tmatch", "tchar", "tparse"]
FMT_KINDS = ["fmt", "fmtc", "fmtb"]
CLOSURE_KINDS = ["cchain", "ccollect", "cmut", "cmove", "cfn"]
TRAIT_KINDS = ["gtrait", "gops"]
DYN_KINDS = ["dbox", "drc"]
EFFECT_KINDS = {"dropk": "drop_statement", "order": "order_statement", "shadow": "shadow_statement", "consts": "consts_statement",
                "atomic": "atomic_statement", "collect": "collection_statement", "unsafek": "unsafe_statement",
                "layoutk": "layout_statement", "patternk": "patterns_statement", "abik": "abi_statement", "kernelk": "kernel_statement",
                "countedk": "counted_statement", "capturek": "capture_statement",
                "shiftk": "shifts_statement", "castk": "casts_statement", "tryk": "tryops_statement", "flowk": "flow_statement",
                "exitk": "exits_statement", "recenumk": "recenums_statement", "wherek": "wheres_statement",
                "implargk": "implargs_statement", "updatek": "updates_statement", "threadk": "threads_statement"}
FEATURE_P = 0.5


class Floats:
    """The group `floats`: f32 and f64 with the operations that every compiler must give bit for bit."""

    def float_literal(self, ft):
        rng = self.rng
        pick = rng.randrange(10)
        if pick == 0:
            return rng.choice([f"{ft}::MAX", f"{ft}::MIN", f"{ft}::MIN_POSITIVE", f"{ft}::EPSILON", f"{ft}::INFINITY",
                               f"{ft}::NEG_INFINITY", f"{ft}::NAN"])
        if pick == 1:
            special = ["0.0", "-0.0", "1.0", "0.5", "0.1", "3.0", "255.0", "65536.0", "1e10", "16777217.0", "9007199254740993.0",
                       "2147483648.0", "4294967296.0", "18446744073709551616.0", "1.5e300", "-1e-300", "5e-324", "1e-45", "0.3",
                       "123456789.125", "-7.5", "100.0", "1e38", "3.4028236e38"]
            text = rng.choice([s for s in special if ft == "f64" or s not in ("1.5e300", "3.4028236e38")])
            return f"({text}{ft})" if text.startswith("-") else text + ft
        if pick <= 6:
            value = rng.choice([-1, 1]) * rng.random() * 10 ** rng.randint(-12, 12)
        elif pick == 7:
            value = float(rng.randint(-5000, 5000)) + rng.choice([0.0, 0.25, 0.5, 0.75])
        else:
            value = struct.unpack("<d", struct.pack("<Q", rng.getrandbits(64)))[0]
            if not math.isfinite(value):
                value = 1.0
        if ft == "f32":
            try:
                value = struct.unpack("<f", struct.pack("<f", value))[0]
            except OverflowError:
                value = 1.0
        # Digits that a literal may have more of than the type can hold: the parser has to round them correctly.
        text = rng.choice([repr(value), format(value, ".25e"), format(value, ".17g"), format(value, ".9g")])
        if "." not in text and "e" not in text and "inf" not in text and "nan" not in text:
            text += ".0"
        return f"({text}{ft})" if text.startswith("-") else f"{text}{ft}"

    def fatom(self, scope, ft, depth):
        found = [name for name, other, _ in scope.floats if other == ft]
        if found and self.chance(0.65):
            return self.rng.choice(found)
        if self.chance(0.2):
            return f"(({self.expr(scope, self.ty(), max(depth - 1, 0))}) as {ft})"
        return self.float_literal(ft)

    def fexpr(self, scope, ft, depth):
        if depth <= 0 or self.chance(0.3):
            return self.fatom(scope, ft, depth)
        rng, d = self.rng, depth - 1
        other = "f32" if ft == "f64" else "f64"
        kind = rng.randrange(13)
        if kind <= 3:
            return f"({self.fexpr(scope, ft, d)} {rng.choice(['+', '-', '*', '/', '+', '*', '%'])} {self.fexpr(scope, ft, d)})"
        a = self.fexpr(scope, ft, d)
        if kind == 4:
            return f"({a}).{rng.choice(['sqrt', 'abs', 'floor', 'ceil', 'trunc', 'round', 'round_ties_even', 'signum', 'recip', 'fract', 'to_degrees', 'to_radians'])}()"
        if kind == 5:
            return f"(-({a}))"
        if kind == 6:
            return f"(({self.expr(scope, self.ty(), d)}) as {ft})"
        if kind == 7:
            return f"(({self.fexpr(scope, other, d)}) as {ft})"
        if kind == 8:
            return f"(if {self.fcond(scope, d)} {{ {a} }} else {{ {self.fexpr(scope, ft, d)} }})"
        if kind == 9:
            return f"({a}).mul_add({self.fexpr(scope, ft, d)}, {self.fexpr(scope, ft, d)})"
        if kind == 10:
            bits = "u64" if ft == "f64" else "u32"
            return f"{ft}::from_bits({self.expr(scope, bits, d)})"
        if kind == 11:
            return f"({a} * {a})"
        return f"(({a}) as {ft})"

    def fcond(self, scope, depth):
        rng, ft = self.rng, self.rng.choice(["f32", "f64"])
        a = self.fexpr(scope, ft, max(depth, 0))
        kind = rng.randrange(5)
        if kind <= 1:
            return f"({a} {rng.choice(['<', '<=', '>', '>=', '==', '!='])} {self.fexpr(scope, ft, max(depth, 0))})"
        if kind == 2:
            return f"({a}).{rng.choice(['is_nan', 'is_finite', 'is_infinite', 'is_normal', 'is_subnormal'])}()"
        if kind == 3:
            ordering = rng.choice(["Less", "Equal", "Greater"])
            return f"(({a}).partial_cmp(&{self.fexpr(scope, ft, max(depth, 0))}) == Some(std::cmp::Ordering::{ordering}))"
        t = self.ty()
        return f"((({a}) as {t}) {rng.choice(['>', '<', '==', '!='])} {self.literal(t)})"

    def float_cast(self, scope, t, a, b, d):
        """An int of type t from a float, by `as`: saturating, and NaN gives 0."""
        return f"(({self.fexpr(scope, self.rng.choice(['f32', 'f64']), d)}) as {t})"

    def float_items(self):
        return ["fn fb64(x: f64) -> u64 {", "    if x.is_nan() { 0x7ff8000000000000 } else { x.to_bits() }", "}", "",
                "fn fb32(x: f32) -> u32 {", "    if x.is_nan() { 0x7fc00000 } else { x.to_bits() }", "}", ""]

    def float_statement(self, kind, scope, depth, loops, ret):
        rng, d = self.rng, depth - 1
        mutable = [(n, ft) for n, ft, may in scope.floats if may]
        if kind == "flet":
            ft, name = rng.choice(["f32", "f64"]), self.name("f")
            line = f"let mut {name}: {ft} = {self.fexpr(scope, ft, 3)};"
            scope.floats.append((name, ft, True))
            return [line]
        if kind == "fassign" and mutable:
            name, ft = rng.choice(mutable)
            return [f"{name} = {self.fexpr(scope, ft, 3)};"]
        if kind == "fcompound" and mutable:
            name, ft = rng.choice(mutable)
            return [f"{name} {rng.choice(['+=', '-=', '*=', '/=', '%='])} {self.fexpr(scope, ft, 2)};"]
        if kind == "fprint" and scope.floats:
            lines = []
            for _ in range(rng.randint(1, 3)):
                name, ft, _ = rng.choice(scope.floats)
                shape = rng.choice(["bits", "bits", "{}", "{:?}", "{:.3}", "{:e}", "{:10.2}", "{:+.1}", "{:.0}", "{:E}"])
                if shape == "bits":
                    lines.append(f'println!("pf{self.name("")} {{}}", fb{ft[1:]}({name}));')
                else:
                    lines.append(f'println!("pf{self.name("")} {shape}", {name});')
            return lines
        if kind == "fif":
            lines = [f"if {self.fcond(scope, 2)} {{"] + self.nested(self.block(scope, d, loops, ret, rng.randint(1, 2)))
            if self.chance(0.5):
                lines += ["} else {"] + self.nested(self.block(scope, d, loops, ret, rng.randint(1, 2)))
            return lines + ["}"]
        if kind == "fto":
            targets = [(text, t) for text, t, may in scope.scalars if may]
            if targets:
                text, t = rng.choice(targets)
                return [f"{text} = {self.float_cast(scope, t, None, None, 2)};"]
        return []

    def float_main(self, scope):
        lines = []
        for _ in range(self.rng.randint(2, 4)):
            ft, name = self.rng.choice(["f32", "f64"]), self.name("f")
            lines.append(f"let mut {name}: {ft} = {self.float_literal(ft)};")
            scope.floats.append((name, ft, True))
        return lines

    def float_final(self, scope):
        return [f'println!("{name} {{}}", fb{ft[1:]}({name}));' for name, ft, _ in scope.floats]


class Scope:
    """The names that an expression may read here."""

    def __init__(self):
        self.scalars = []  # (text, type, may be assigned)
        self.arrays = []   # (name, type, length)
        self.vecs = []     # (name, type)
        self.structs = []  # (name, index of the struct, is a `&mut`)
        self.enums = []    # (name, index of the enum, may be assigned)
        self.floats = []   # (name, type, may be assigned)
        self.strs = []     # (name, may be assigned): a String

    def copy(self):
        other = Scope()
        for key, value in vars(self).items():
            setattr(other, key, list(value))
        return other


class Generator(Floats, Refs, Text, Closures, Counted, Traits, Effects, Unsafe, Patterns, Abi, Kernels, Edges, More):
    def __init__(self, seed, allowed=None):
        self.rng = random.Random(seed)
        self.risky = self.rng.random() < 0.2
        self.items = {}         # name of a template -> its lines: declared once, when a statement first needs it
        self.families = {}      # number of a family of traits -> its two types
        self.const_made, self.const_names, self.static_names = None, [], []
        self.layout_made, self.layouts, self.reprs = None, [], []
        self.pat_enums = []
        self.abi_structs, self.abi_fns, self.abi_rec = [], [], None
        # One draw for every group, allowed or not, so that `allowed` changes no other choice of the seed.
        taken = {name for name in FEATURES[:-len(EDGE_FEATURES) - len(MORE_FEATURES)] if self.rng.random() < FEATURE_P}
        self.edge_rng = random.Random(f"edges-{seed}")
        taken |= {name for name in EDGE_FEATURES if self.edge_rng.random() < FEATURE_P}
        self.more_rng = random.Random(f"more-{seed}")
        taken |= {name for name in MORE_FEATURES if self.more_rng.random() < FEATURE_P}
        self.exit_made = False
        self.features = taken if allowed is None else taken & set(allowed)
        self.names = 0
        self.structs = []  # [(field, type)], the last field "arr" is [type; 3]
        self.enums = []    # [(variant, kind, [types])]
        self.helpers = []  # (name, [types of scalars], struct by value, struct by &mut, enum, return type)

    def extra_kinds(self, depth):
        kinds = []
        if "floats" in self.features:
            kinds += ["flet", "fassign", "fassign", "fcompound", "fprint", "fto"] + (["fif"] if depth > 0 else [])
        if "refs" in self.features:
            kinds += ["rscalar", "rscalar", "rarray", "rarray", "rstruct", "rswap"]
        if "slices" in self.features:
            kinds += ["sread", "sread", "swrite", "spattern", "sdestructure"]
        if "strings" in self.features:
            kinds += ["tlet", "tset", "tmut", "tmut", "tint", "tprint", "tmatch", "tchar", "tparse"]
        if "fmt" in self.features:
            kinds += ["fmt", "fmt", "fmtc", "fmtc", "fmtb"]
        if "closures" in self.features:
            kinds += ["cchain", "cchain", "ccollect", "cmut", "cmove", "cfn", "cfn"]
        if "traits" in self.features:
            kinds += ["gtrait", "gtrait", "gops", "gops"]
        if "dyn" in self.features:
            kinds += ["dbox", "drc"]
        if "drop" in self.features and not self.risky:
            kinds += ["dropk", "dropk"]  # a panic aborts in Rattle, and unwinds (dropping) in rustc: the programs do not panic
        if "order" in self.features:
            kinds += ["order", "order", "shadow"]
        if "consts" in self.features:
            kinds += ["consts"]
        if "atomics" in self.features:
            kinds += ["atomic"]
        if "collections" in self.features:
            kinds += ["collect"]
        if "unsafe" in self.features:
            kinds += ["unsafek", "unsafek", "unsafek"]
        if "layout" in self.features:
            kinds += ["layoutk", "layoutk"]
        if "patterns" in self.features:
            kinds += ["patternk", "patternk", "patternk"]
        if "abi" in self.features:
            kinds += ["abik", "abik", "abik"]
        if "kernels" in self.features:
            kinds += ["kernelk", "kernelk"]
        if "counted" in self.features:
            kinds += ["countedk", "countedk"]
        if "captures" in self.features:
            kinds += ["capturek", "capturek"]
        for name, kind in (("shifts", "shiftk"), ("casts", "castk"), ("tryops", "tryk"), ("flow", "flowk"), ("exits", "exitk"), ("recenums", "recenumk"), ("wheres", "wherek"),
                           ("implargs", "implargk"), ("updates", "updatek"), ("threads", "threadk")):
            if name in self.features:
                kinds += [kind, kind]
        return kinds

    def extra_statement(self, kind, scope, depth, loops, ret):
        if kind in FLOAT_KINDS:
            return self.float_statement(kind, scope, depth, loops, ret)
        if kind in REFS_KINDS:
            return self.refs_statement(kind, scope, depth, loops, ret)
        if kind in SLICE_KINDS:
            return self.slices_statement(kind, scope, depth, loops, ret)
        if kind in TEXT_KINDS:
            return self.text_statement(kind, scope, depth, loops, ret)
        if kind in FMT_KINDS:
            return self.fmt_statement(kind, scope, depth, loops, ret)
        if kind in CLOSURE_KINDS:
            return self.closures_statement(kind, scope, depth, loops, ret)
        if kind in TRAIT_KINDS:
            return self.traits_statement(kind, scope, depth, loops, ret)
        if kind in DYN_KINDS:
            return self.dyn_statement(kind, scope, depth, loops, ret)
        return getattr(self, EFFECT_KINDS[kind])(kind, scope, depth, loops, ret)

    def reg(self, key, lines):
        self.items.setdefault(key, lines)

    def extra_main(self, scope):
        return (self.float_main(scope) if "floats" in self.features else []) + (self.text_main(scope) if "strings" in self.features else [])

    def extra_final(self, scope):
        return (self.float_final(scope) if "floats" in self.features else []) + (self.text_final(scope) if "strings" in self.features else [])

    def extra_items(self):
        lines = (self.float_items() if {"floats", "strings", "abi", "kernels"} & self.features else []) + (
            self.text_items() if "strings" in self.features else [])
        for text in self.items.values():
            lines += text
        return lines

    def name(self, prefix):
        self.names += 1
        return f"{prefix}{self.names}"

    def chance(self, p):
        return self.rng.random() < p

    def ty(self):
        return self.rng.choice(list(INTS) if "ints" in self.features else NARROW)

    # Expressions

    def literal(self, t):
        bits, signed = INTS[t], t[0] == "i"
        low = -(1 << (bits - 1)) if signed else 0
        high = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
        pick = self.rng.randrange(6)
        if pick == 0:
            return f"{t}::MAX" if not signed or self.chance(0.5) else f"{t}::MIN"
        if pick == 1:
            value = self.rng.randint(low, high)
        elif pick == 2:
            value = (1 << self.rng.randrange(bits)) + self.rng.randint(-1, 1)
        else:
            value = self.rng.randint(-9 if signed else 0, 9)
        value = max(low, min(high, value))
        if value == low and signed:
            return f"{t}::MIN"
        return f"({value}{t})" if value < 0 else f"{value}{t}"

    def index(self, scope, length, depth):
        t = self.ty()
        return f"((({self.expr(scope, t, depth)}) as usize) % {length})"

    def place(self, scope, depth):
        """A value that is read from the state, with its type."""
        found = [(text, t) for text, t, _ in scope.scalars]
        for name, t, length in scope.arrays:
            found.append((f"{name}[{self.rng.randrange(length)}]", t))
        for name, k, _ in scope.structs:
            for field, t in self.structs[k]:
                text = f"{name}.{field}[{self.rng.randrange(3)}]" if field == "arr" else f"{name}.{field}"
                found.append((text, t))
        if depth > 0:
            for name, t, length in scope.arrays:
                found.append((f"{name}[{self.index(scope, length, depth - 1)}]", t))
            for name, t in scope.vecs:
                at = self.index(scope, MAX_VEC, depth - 1)
                if self.chance(0.5):
                    found.append((f"{name}.get({at}).copied().unwrap_or({self.literal(t)})", t))
                else:
                    found.append((f"(if {name}.is_empty() {{ {self.literal(t)} }} else {{ {name}[{at} % {name}.len()] }})", t))
                found.append((f"({name}.len() as {t})", t))
        return self.rng.choice(found) if found else None

    def atom(self, scope, t, depth):
        if self.chance(0.75):
            picked = self.place(scope, depth)
            if picked:
                text, other = picked
                return text if other == t else f"(({text}) as {t})"
        return self.literal(t)

    def expr(self, scope, t, depth):
        if depth <= 0 or self.chance(0.3):
            return self.atom(scope, t, depth)
        d = depth - 1
        a, b = self.expr(scope, t, d), self.expr(scope, t, d)
        bits = INTS[t]
        extras = [name for name, group in (("int_op", "intops"), ("float_cast", "floats"), ("string_int", "strings")) if group in self.features]
        kind = self.rng.randrange(13 + len(extras))
        if kind >= 13:
            return getattr(self, extras[kind - 13])(scope, t, a, b, d)
        if kind == 0:
            return f"({a}).wrapping_{self.rng.choice(['add', 'sub', 'mul'])}({b})"
        if kind == 1:
            op = self.rng.choice(["add", "sub", "mul", "div", "rem"])
            return f"({a}).checked_{op}({b}).unwrap_or({self.atom(scope, t, d)})"
        if kind == 2:
            return f"(({a}) {self.rng.choice(['&', '|', '^'])} ({b}))"
        if kind == 3:
            amount = f"((({b}) as u32) % {bits})"
            if self.chance(0.5):
                return f"(({a}) {self.rng.choice(['<<', '>>'])} {amount})"
            method = self.rng.choice(["wrapping_shl", "wrapping_shr", "rotate_left", "rotate_right"])
            return f"({a}).{method}(({b}) as u32)"
        if kind == 4:
            # Neither 0 nor -1, so neither a division by zero nor MIN / -1.
            divisor = self.rng.choice([1, 2, 3, 5, 7, 10, 16, 100] + ([-2, -3, -7] if t[0] == "i" else []))
            text = f"({divisor}{t})" if divisor < 0 else f"{divisor}{t}"
            return f"(({a}) {self.rng.choice(['/', '%'])} {text})"
        if kind == 5:
            # Plain operators on small values, which the overflow checks see and let through.
            op = self.rng.choice(["+", "*", "-"])
            if op == "-" and t[0] == "u":
                return f"((({a}) | 8{t}) - (({b}) & 7{t}))"
            return f"((({a}) & 7{t}) {op} (({b}) & 7{t}))"
        if kind == 6:
            return f"({a}).saturating_{self.rng.choice(['add', 'sub', 'mul'])}({b})"
        if kind == 7:
            return f"(if {self.cond(scope, d)} {{ {a} }} else {{ {b} }})"
        if kind == 8:
            return self.rng.choice([f"(!({a}))", f"({a}).wrapping_neg()", f"(({a}).count_ones() as {t})"])
        if kind == 9:
            return f"({a}).{self.rng.choice(['min', 'max'])}({b})"
        if kind == 10:
            other = self.ty()
            return f"(({self.expr(scope, other, d)}) as {t})"
        if kind == 11:
            return f"({a}).overflowing_{self.rng.choice(['add', 'sub', 'mul'])}({b}).0"
        return f"({a}).wrapping_pow((({b}) as u32) % 8)"

    def int_op(self, scope, t, a, b, d):
        """One of the less common integer methods, on operands of type `t`; the value has type `t`."""
        rng, signed, bits = self.rng, t[0] == "i", INTS[t]
        pick = rng.randrange(13)
        if pick == 0:
            return f"(({a}).{rng.choice(['leading_zeros', 'trailing_zeros', 'count_zeros', 'leading_ones', 'trailing_ones'])}() as {t})"
        if pick == 1:
            return f"({a}).{rng.choice(['swap_bytes', 'reverse_bits', 'to_be', 'to_le'])}()"
        if pick == 2:
            return f"{t}::from_{rng.choice(['be', 'le', 'ne'])}_bytes(({a}).to_{rng.choice(['be', 'le', 'ne'])}_bytes())"
        if pick == 3:
            return f"(({a}).abs_diff({b}) as {t})"
        if pick == 4:
            return f"(({a}).{rng.choice(['rem_euclid', 'div_euclid'])}({rng.choice([1, 2, 3, 5, 7, 10, 16, 100, 127])}{t}))"
        if pick == 5:
            amount = f"((({b}) as u32) % 6)"
            return rng.choice([f"({a}).checked_pow({amount}).unwrap_or({self.atom(scope, t, d)})",
                               f"({a}).saturating_pow({amount})", f"({a}).overflowing_pow({amount}).0"])
        if pick == 6:
            amount = f"((({b}) as u32) % {2 * bits})"
            way = rng.choice(["shl", "shr"])
            if self.chance(0.5):
                return f"({a}).checked_{way}({amount}).unwrap_or({self.atom(scope, t, d)})"
            return f"({a}).overflowing_{way}({amount}).0"
        if pick == 7:
            if signed:
                return rng.choice([f"({a}).signum()", f"({a}).wrapping_abs()", f"(({a}).unsigned_abs() as {t})",
                                   f"({a}).saturating_neg()", f"({a}).saturating_abs()", f"({a}).overflowing_neg().0",
                                   f"({a}).overflowing_abs().0", f"({a}).checked_neg().unwrap_or({self.atom(scope, t, d)})",
                                   f"({a}).checked_abs().unwrap_or({self.atom(scope, t, d)})",
                                   f"(({a}).{rng.choice(['is_negative', 'is_positive'])}() as {t})"])
            return rng.choice([f"(({a}).is_power_of_two() as {t})",
                               f"({a}).checked_next_power_of_two().unwrap_or({self.atom(scope, t, d)})",
                               f"({a}).wrapping_neg()", f"({a}).overflowing_neg().0"])
        if pick == 8:
            return f"(({a}).checked_{rng.choice(['ilog2', 'ilog10'])}().unwrap_or(7) as {t})"
        if pick == 9:
            other = self.ty()
            return f"(<{other}>::try_from({a}).unwrap_or({self.literal(other)}) as {t})"
        if pick == 10:
            small, big = rng.choice([("u8", "u16"), ("u8", "i32"), ("i8", "i64"), ("u16", "u64"), ("u32", "i128"),
                                     ("u64", "u128"), ("i32", "i64"), ("u8", "char")])
            if big == "char":
                return f"(char::from({self.expr(scope, 'u8', d)}) as {t})"
            return f"(<{big}>::from({self.expr(scope, small, d)}) as {t})"
        if pick == 11:
            c = self.atom(scope, t, d)
            return f"({a}).clamp(({b}).min({c}), ({b}).max({c}))"
        if signed:
            return f"(({a}).cmp(&({b})) as i8 as {t})"
        divisor = rng.choice([1, 2, 3, 5, 7, 10, 16, 100])
        return rng.choice([f"({a}).div_ceil({divisor}{t})", f"({a}).checked_next_multiple_of({divisor}{t}).unwrap_or(0)",
                           f"(({a}).cmp(&({b})) as i8 as {t})"])

    def risky_expr(self, scope, t):
        """An expression that panics for some values."""
        a, b = self.expr(scope, t, 1), self.expr(scope, t, 1)
        pick = self.rng.randrange(4)
        if pick == 0:
            return f"(({a}) {self.rng.choice(['+', '-', '*'])} ({b}))"
        if pick == 1:
            return f"(({a}) {self.rng.choice(['/', '%'])} ({b}))"
        if pick == 2:
            return f"({a}).checked_{self.rng.choice(['add', 'sub', 'mul'])}({b}).unwrap()"
        indexed = [(n, other) for n, other, _ in scope.arrays] + scope.vecs
        if not indexed:
            return f"(({a}) + ({b}))"
        name, other = self.rng.choice(indexed)
        return f"({name}[(({a}) as usize) % 16] as {t})"

    def cond(self, scope, depth):
        t = self.ty()
        kind = self.rng.randrange(7 if depth > 0 else 3)
        a, b = self.expr(scope, t, depth - 1), self.expr(scope, t, depth - 1)
        if kind < 3:
            return f"(({a}) {self.rng.choice(['<', '<=', '>', '>=', '==', '!='])} ({b}))"
        if kind == 3:
            return f"({self.cond(scope, depth - 1)} {self.rng.choice(['&&', '||'])} {self.cond(scope, depth - 1)})"
        if kind == 4:
            return f"(!{self.cond(scope, depth - 1)})"
        if kind == 5:
            return f"({a}).checked_{self.rng.choice(['add', 'sub', 'mul', 'div'])}({b}).is_none()"
        return f"({a}).overflowing_{self.rng.choice(['add', 'sub', 'mul'])}({b}).1"

    # Values of structs and enums

    def struct_value(self, scope, k):
        fields = []
        for field, t in self.structs[k]:
            if field == "arr":
                fields.append(f"arr: [{', '.join(self.expr(scope, t, 1) for _ in range(3))}]")
            else:
                fields.append(f"{field}: {self.expr(scope, t, 2)}")
        return f"S{k} {{ {', '.join(fields)} }}"

    def enum_value(self, scope, k):
        variant, kind, types = self.rng.choice(self.enums[k])
        values = [self.expr(scope, t, 2) for t in types]
        if kind == "unit":
            return f"E{k}::{variant}"
        if kind == "tuple":
            return f"E{k}::{variant}({', '.join(values)})"
        return f"E{k}::{variant} {{ x: {values[0]}, y: {values[1]} }}"

    # Statements. `loops` holds (label, may `break` without a value), `ret` the return type of a helper.

    def block(self, scope, depth, loops, ret, count):
        inner = scope.copy()
        lines = []
        for _ in range(count):
            lines += self.statement(inner, depth, loops, ret)
        return lines

    def nested(self, lines):
        return ["    " + line for line in lines]

    def statement(self, scope, depth, loops, ret):
        rng = self.rng
        if self.risky and self.chance(0.06):
            targets = [(text, t) for text, t, mutable in scope.scalars if mutable]
            if targets:
                text, t = rng.choice(targets)
                return [f"{text} = {self.risky_expr(scope, t)};"]
        kinds = ["assign", "assign", "assign", "compound", "let", "print", "struct", "enum", "array", "vec"]
        if depth > 0:
            kinds += ["if", "if", "match_int", "match_enum", "match_checked", "for", "while", "loop", "iterate", "call", "call"]
        if loops:
            kinds += ["jump"]
        if ret and depth < 2:
            kinds += ["return"]
        extra = self.extra_kinds(depth)
        kind = rng.choice(kinds + extra)
        if kind in extra:
            return self.extra_statement(kind, scope, depth, loops, ret)
        d = depth - 1
        mutable = [(text, t) for text, t, may in scope.scalars if may]

        if kind == "assign" and mutable:
            text, t = rng.choice(mutable)
            return [f"{text} = {self.expr(scope, t, 3)};"]
        if kind == "compound" and mutable:
            text, t = rng.choice(mutable)
            value = self.expr(scope, t, 2)
            if self.chance(0.5):
                return [f"{text} {rng.choice(['^=', '&=', '|='])} {value};"]
            return [f"{text} = {text}.wrapping_{rng.choice(['add', 'sub', 'mul'])}({value});"]
        if kind == "let":
            t, name = self.ty(), self.name("v")
            line = f"let mut {name}: {t} = {self.expr(scope, t, 3)};"
            scope.scalars.append((name, t, True))
            return [line]
        if kind == "print":
            picked = [p for p in (self.place(scope, 1) for _ in range(rng.randint(1, 4))) if p]
            if picked:
                holes = " ".join("{}" for _ in picked)
                return [f'println!("p{self.name("")} {holes}", {", ".join(text for text, _ in picked)});']
        if kind == "struct" and scope.structs:
            name, k, is_ref = rng.choice(scope.structs)
            target = f"*{name}" if is_ref else name
            pick = rng.randrange(4)
            if pick == 0:
                return [f"{target} = {self.struct_value(scope, k)};"]
            same = [(n, r) for n, other, r in scope.structs if other == k and n != name]
            if pick == 1 and same:
                source, source_ref = rng.choice(same)
                return [f"{target} = {'*' if source_ref else ''}{source};"]
            field, t = rng.choice(self.structs[k])
            value = self.expr(scope, t, 3)
            if field == "arr":
                return ["{", f"    let at = {self.index(scope, 3, 1)};", f"    let value = {value};",
                        f"    {name}.arr[at] = value;", "}"]
            return [f"{name}.{field} = {value};"]
        if kind == "enum":
            targets = [(n, k) for n, k, may in scope.enums if may]
            if targets:
                name, k = rng.choice(targets)
                return [f"{name} = {self.enum_value(scope, k)};"]
        if kind == "array" and scope.arrays:
            name, t, length = rng.choice(scope.arrays)
            if self.chance(0.2):
                return ["{", f"    let i = {self.index(scope, length, 1)};", f"    let j = {self.index(scope, length, 1)};",
                        f"    {name}.swap(i, j);", "}"]
            return ["{", f"    let at = {self.index(scope, length, 2)};", f"    let value = {self.expr(scope, t, 3)};",
                    f"    {name}[at] = value;", "}"]
        if kind == "vec" and scope.vecs:
            return self.vec_statement(scope, *rng.choice(scope.vecs))
        if kind == "if":
            lines = [f"if {self.cond(scope, 2)} {{"] + self.nested(self.block(scope, d, loops, ret, rng.randint(1, 3)))
            if self.chance(0.3):
                lines += [f"}} else if {self.cond(scope, 2)} {{"] + self.nested(self.block(scope, d, loops, ret, rng.randint(1, 2)))
            if self.chance(0.5):
                lines += ["} else {"] + self.nested(self.block(scope, d, loops, ret, rng.randint(1, 2)))
            return lines + ["}"]
        if kind == "match_int":
            t = self.ty()
            modulus = rng.randint(4, 9)
            low = -(modulus - 1) if t[0] == "i" else 0
            cut = rng.randint(2, modulus - 1)
            arms = [f"0{t}", f"1{t} if {self.cond(scope, 1)}", f"{cut}{t}..={modulus}{t}", f"1{t} | {cut}{t}", "_"]
            if low < 0:
                arms.insert(0, f"{low}{t}..=-1{t}")
            lines = [f"match ({self.expr(scope, t, 2)}) % {modulus}{t} {{"]
            for arm in arms:
                lines += [f"    {arm} => {{"] + self.nested(self.nested(self.block(scope, d, loops, ret, 1))) + ["    }"]
            return lines + ["}"]
        if kind == "match_enum" and scope.enums:
            name, k, _ = rng.choice(scope.enums)
            lines = [f"match {name} {{"]
            for variant, shape, types in self.enums[k]:
                binds = [self.name("b") for _ in types]
                inner = scope.copy()
                inner.scalars += [(b, t, False) for b, t in zip(binds, types)]
                pattern = f"E{k}::{variant}"
                if shape == "tuple":
                    pattern += f"({', '.join(binds)})"
                elif shape == "named":
                    pattern += f" {{ x: {binds[0]}, y: {binds[1]} }}"
                if types and self.chance(0.35):
                    lines += [f"    {pattern} if {self.cond(inner, 1)} => {{"]
                    lines += self.nested(self.nested(self.block(inner, d, loops, ret, 1))) + ["    }"]
                lines += [f"    {pattern} => {{"] + self.nested(self.nested(self.block(inner, d, loops, ret, 2))) + ["    }"]
            return lines + ["}"]
        if kind == "match_checked":
            t, bind = self.ty(), self.name("b")
            op = rng.choice(["add", "sub", "mul", "div", "rem"])
            inner = scope.copy()
            inner.scalars.append((bind, t, False))
            lines = [f"match ({self.expr(scope, t, 2)}).checked_{op}({self.expr(scope, t, 2)}) {{", f"    Some({bind}) => {{"]
            lines += self.nested(self.nested(self.block(inner, d, loops, ret, 2))) + ["    }", "    None => {"]
            return lines + self.nested(self.nested(self.block(scope, d, loops, ret, 1))) + ["    }", "}"]
        if kind == "for":
            label, var = f"'l{self.name('')}", self.name("i")
            inner = scope.copy()
            inner.scalars.append((var, "u32", False))
            backwards = self.chance(0.2)
            span = f"0u32..{rng.randint(1, 5)}u32"
            span = f"({span}).rev()" if backwards else span
            lines = [f"{label}: for {var} in {span} {{"]
            return lines + self.nested(self.block(inner, d, loops + [(label, True)], ret, rng.randint(1, 3))) + ["}"]
        if kind == "while":
            label, var = f"'l{self.name('')}", self.name("c")
            inner = scope.copy()
            inner.scalars.append((var, "u32", False))
            extra = f" && {self.cond(scope, 1)}" if self.chance(0.3) else ""
            body = [f"{var} += 1;"] + self.block(inner, d, loops + [(label, True)], ret, rng.randint(1, 3))
            return [f"let mut {var}: u32 = 0;", f"{label}: while {var} < {rng.randint(1, 5)}{extra} {{"] + self.nested(body) + ["}"]
        if kind == "loop":
            label, var, result, t = f"'l{self.name('')}", self.name("c"), self.name("v"), self.ty()
            inner = scope.copy()
            inner.scalars.append((var, "u32", False))
            # The exit comes first, so that a `continue` cannot run past it.
            body = [f"{var} += 1;", f"if {var} > {rng.randint(1, 4)} {{", f"    break {label} {self.expr(inner, t, 2)};", "}"]
            body += self.block(inner, d, loops + [(label, False)], ret, rng.randint(1, 3))
            lines = [f"let mut {var}: u32 = 0;", f"let mut {result}: {t} = {label}: loop {{"] + self.nested(body) + ["};"]
            scope.scalars.append((result, t, True))
            return lines
        if kind == "iterate":
            return self.iterate(scope, d, loops, ret)
        if kind == "call" and self.helpers and mutable:
            return self.call(scope, rng.choice(self.helpers), mutable)
        if kind == "jump":
            label, breaks = rng.choice(loops)
            jump = rng.choice(["break", "continue"]) if breaks else "continue"
            return [f"if {self.cond(scope, 2)} {{", f"    {jump} {label};", "}"]
        if kind == "return":
            return [f"if {self.cond(scope, 2)} {{", f"    return {self.expr(scope, ret, 2)};", "}"]
        return []

    def vec_statement(self, scope, name, t):
        value = self.expr(scope, t, 3)
        at = self.index(scope, MAX_VEC, 1)
        kind = self.rng.randrange(7)
        if kind == 0:
            return [f"if {name}.len() < {MAX_VEC} {{", f"    let value = {value};", f"    {name}.push(value);", "}"]
        if kind == 1:
            targets = [(text, other) for text, other, may in scope.scalars if may]
            if targets:
                text, other = self.rng.choice(targets)
                return [f"match {name}.pop() {{", f"    Some(x) => {text} = x as {other},",
                        f"    None => {text} = {self.literal(other)},", "}"]
        if kind == 2:
            return [f"if !{name}.is_empty() {{", f"    let at = {at} % {name}.len();", f"    let value = {value};",
                    f"    {name}[at] = value;", "}"]
        if kind == 3:
            return [f"if {name}.len() < {MAX_VEC} {{", f"    let at = {at} % ({name}.len() + 1);", f"    let value = {value};",
                    f"    {name}.insert(at, value);", "}"]
        if kind == 4:
            return [f"if !{name}.is_empty() {{", f"    let at = {at} % {name}.len();", f"    {name}.remove(at);", "}"]
        if kind == 5:
            return ["{", f"    let keep = {at};", f"    {name}.truncate(keep);", "}"]
        return [f"if !{name}.is_empty() {{", f"    let i = {at} % {name}.len();",
                f"    let j = {self.index(scope, MAX_VEC, 1)} % {name}.len();", f"    {name}.swap(i, j);", "}"]

    def iterate(self, scope, depth, loops, ret):
        sources = [("array", n, t) for n, t, _ in scope.arrays] + [("vec", n, t) for n, t in scope.vecs]
        if not sources:
            return []
        shape, name, t = self.rng.choice(sources)
        # The loop borrows the collection, so its body does not see it.
        inner = scope.copy()
        inner.arrays = [a for a in inner.arrays if a[0] != name]
        inner.vecs = [v for v in inner.vecs if v[0] != name]
        label, item = f"'l{self.name('')}", self.name("x")
        if self.chance(0.5):
            inner.scalars.append((f"(*{item})", t, True))
            lines = [f"{label}: for {item} in {name}.iter_mut() {{"]
        else:
            inner.scalars.append((f"(*{item})", t, False))
            lines = [f"{label}: for {item} in {name}.iter() {{"]
        body = self.block(inner, depth, loops + [(label, True)], ret, self.rng.randint(1, 3))
        return lines + self.nested(body) + ["}"]

    def call(self, scope, helper, mutable):
        name, params, by_value, by_ref, enum, result = helper
        args = [self.expr(scope, t, 2) for t in params]
        values = [f"{'*' if r else ''}{n}" for n, k, r in scope.structs if k == by_value]
        args.append(self.rng.choice(values) if values and self.chance(0.6) else self.struct_value(scope, by_value))
        enums = [n for n, k, _ in scope.enums if k == enum]
        args.append(self.rng.choice(enums) if enums and self.chance(0.6) else self.enum_value(scope, enum))
        refs = [f"&mut *{n}" if r else f"&mut {n}" for n, k, r in scope.structs if k == by_ref]
        lines = ["{"]
        if not refs:
            lines.append(f"    let mut tmp = {self.struct_value(scope, by_ref)};")
            refs = ["&mut tmp"]
        for i, arg in enumerate(args):
            lines.append(f"    let arg{i} = {arg};")
        passed = ", ".join([f"arg{i}" for i in range(len(args))] + [self.rng.choice(refs)])
        text, t = self.rng.choice(mutable)
        lines.append(f"    let got = {name}({passed});")
        lines.append(f"    {text} = got as {t};")
        lines.append(f'    println!("r {{}}", got);')
        return lines + ["}"]

    # The program

    def derive(self):
        return "Clone, Copy, Debug" if "fmt" in self.features else "Clone, Copy"

    def declare(self):
        lines = []
        for k in range(self.rng.randint(1, 2)):
            fields = [(f"f{i}", self.ty()) for i in range(self.rng.randint(1, 5))] + [("arr", self.ty())]
            self.structs.append(fields)
            lines += [f"#[derive({self.derive()})]", f"struct S{k} {{"]
            lines += [f"    {f}: [{t}; 3]," if f == "arr" else f"    {f}: {t}," for f, t in fields]
            lines += ["}", ""]
        for k in range(self.rng.randint(1, 2)):
            variants = [("A", "unit", []), ("B", "tuple", [self.ty()]), ("C", "tuple", [self.ty(), self.ty()]),
                        ("D", "named", [self.ty(), self.ty()])]
            variants = variants[:self.rng.randint(2, 4)]
            self.enums.append(variants)
            lines += [f"#[derive({self.derive()})]", f"enum E{k} {{"]
            for variant, shape, types in variants:
                if shape == "unit":
                    lines.append(f"    {variant},")
                elif shape == "tuple":
                    lines.append(f"    {variant}({', '.join(types)}),")
                else:
                    lines.append(f"    {variant} {{ x: {types[0]}, y: {types[1]} }},")
            lines += ["}", ""]
        return lines

    def helper(self):
        rng = self.rng
        name = f"h{len(self.helpers)}"
        params = [self.ty() for _ in range(rng.randint(1, 4))]
        by_value, by_ref = rng.randrange(len(self.structs)), rng.randrange(len(self.structs))
        enum, result = rng.randrange(len(self.enums)), self.ty()
        scope = Scope()
        scope.scalars = [(f"p{i}", t, True) for i, t in enumerate(params)]
        # Not q, r and e: the templates of the groups bind those names themselves.
        scope.structs = [("hq", by_value, False), ("hr", by_ref, True)]
        scope.enums = [("he", enum, False)]
        signature = [f"mut p{i}: {t}" for i, t in enumerate(params)]
        signature += [f"mut hq: S{by_value}", f"he: E{enum}", f"hr: &mut S{by_ref}"]
        body = []
        for _ in range(rng.randint(2, 5)):
            body += self.statement(scope, 2, [], result)
        body.append(self.expr(scope, result, 3))
        lines = [f"fn {name}({', '.join(signature)}) -> {result} {{"] + self.nested(body) + ["}", ""]
        self.helpers.append((name, params, by_value, by_ref, enum, result))
        return lines

    def main(self):
        rng = self.rng
        scope = Scope()
        body = []
        for _ in range(rng.randint(3, 6)):
            t, name = self.ty(), self.name("v")
            body.append(f"let mut {name}: {t} = {self.literal(t)};")
            scope.scalars.append((name, t, True))
        for _ in range(rng.randint(1, 2)):
            t, name, length = self.ty(), self.name("a"), rng.randint(1, 8)
            body.append(f"let mut {name}: [{t}; {length}] = [{', '.join(self.literal(t) for _ in range(length))}];")
            scope.arrays.append((name, t, length))
        for _ in range(rng.randint(1, 2)):
            t, name = self.ty(), self.name("w")
            body.append(f"let mut {name}: Vec<{t}> = vec![{', '.join(self.literal(t) for _ in range(rng.randint(1, 5)))}];")
            scope.vecs.append((name, t))
        for _ in range(rng.randint(1, 3)):
            k, name = rng.randrange(len(self.structs)), self.name("s")
            body.append(f"let mut {name} = {self.struct_value(scope, k)};")
            scope.structs.append((name, k, False))
        for _ in range(rng.randint(1, 2)):
            k, name = rng.randrange(len(self.enums)), self.name("e")
            body.append(f"let mut {name} = {self.enum_value(scope, k)};")
            scope.enums.append((name, k, True))
        body += self.extra_main(scope)
        for _ in range(rng.randint(6, 14)):
            body += self.statement(scope, 3, [], None)
        return ["fn main() {"] + self.nested(body + self.final_state(scope)) + ["}"]

    def final_state(self, scope):
        lines = [f'println!("{name} {{}}", {name});' for name, _, _ in scope.scalars]
        for name, _, _ in scope.arrays:
            lines += [f"for x in {name}.iter() {{", f'    println!("{name} {{}}", *x);', "}"]
        for name, _ in scope.vecs:
            lines += [f'println!("{name} len {{}}", {name}.len());', f"for x in {name}.iter() {{",
                      f'    println!("{name} {{}}", *x);', "}"]
        for name, k, _ in scope.structs:
            for field, _ in self.structs[k]:
                texts = [f"{name}.arr[{i}]" for i in range(3)] if field == "arr" else [f"{name}.{field}"]
                lines += [f'println!("{text} {{}}", {text});' for text in texts]
        lines += self.extra_final(scope)
        for name, k, _ in scope.enums:
            lines.append(f"match {name} {{")
            for variant, shape, types in self.enums[k]:
                binds = ["x", "y"][:len(types)]
                pattern = f"E{k}::{variant}"
                if shape == "tuple":
                    pattern += f"({', '.join(binds)})"
                elif shape == "named":
                    pattern += " { x, y }"
                holes = "".join(" {}" for _ in binds)
                values = "".join(f", {b}" for b in binds)
                lines.append(f'    {pattern} => println!("{name} {variant}{holes}"{values}),')
            lines.append("}")
        return lines

    def program(self):
        lines = self.declare()
        helpers = []
        for _ in range(self.rng.randint(1, 3)):
            helpers += self.helper()
        main = self.main()
        # The templates that the statements asked for come after all of them are known.
        return "\n".join(lines + self.extra_items() + helpers + main) + "\n"


def generate(seed, allowed=None):
    return Generator(seed, allowed).program()


def main(argv):
    usage = "usage: generate.py SEED [GROUP,GROUP,...|none]"
    if argv in (["-h"], ["--help"]):
        print(usage)
        print("groups: " + ", ".join(FEATURES))
        return 0
    if len(argv) not in (1, 2):
        print(usage, file=sys.stderr)
        return 2
    try:
        seed = int(argv[0])
    except ValueError:
        print(f"generate.py: seed must be an integer: {argv[0]}", file=sys.stderr)
        return 2
    only = None if len(argv) == 1 else [name for name in argv[1].split(",") if name and name != "none"]
    unknown = sorted(set(only or []) - set(FEATURES))
    if unknown:
        print(f"generate.py: unknown group {', '.join(unknown)} (the groups are {', '.join(FEATURES)})", file=sys.stderr)
        return 2
    sys.stdout.write(generate(seed, only))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
