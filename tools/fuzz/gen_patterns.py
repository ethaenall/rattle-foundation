# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The group `patterns` of generate.py: enums with payloads of many shapes, and matches over them with nested patterns,
bindings (`x @ 1..=5`), or-patterns, ranges, guards, tuples of scrutinees and binding by reference.

A type is a tuple: ("int", name), ("bool",), ("char",), ("str",), ("opt", T), ("res", T, U), ("tup", [T, ...]), ("arr", T, n)
or ("enum", k). The value of a type is written by `pat_value`; a pattern for it by `pat_pattern`, which returns the pattern and
the bindings it makes, as (name, type)."""

INT_TYPES = ["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "u128", "i128", "usize", "isize"]


class Patterns:
    def pat_type(self, depth, enums_below):
        rng = self.rng
        pick = rng.randrange(10 if depth > 0 else 4)
        if pick <= 1:
            return ("int", rng.choice(INT_TYPES))
        if pick == 2:
            return ("bool",)
        if pick == 3:
            return rng.choice([("char",), ("str",), ("int", "u8")])
        if pick == 4:
            return ("opt", self.pat_type(depth - 1, enums_below))
        if pick == 5:
            return ("res", self.pat_type(depth - 1, enums_below), self.pat_type(depth - 1, enums_below))
        if pick == 6:
            return ("tup", [self.pat_type(depth - 1, enums_below) for _ in range(rng.randint(2, 3))])
        if pick == 7:
            return ("arr", self.pat_type(depth - 1, enums_below), rng.randint(2, 3))
        if pick == 8 and enums_below:
            return ("enum", rng.randrange(enums_below))
        return ("int", rng.choice(INT_TYPES))

    def pat_text(self, t):
        kind = t[0]
        if kind == "int":
            return t[1]
        if kind == "bool":
            return "bool"
        if kind == "char":
            return "char"
        if kind == "str":
            return "&'static str"
        if kind == "opt":
            return f"Option<{self.pat_text(t[1])}>"
        if kind == "res":
            return f"Result<{self.pat_text(t[1])}, {self.pat_text(t[2])}>"
        if kind == "tup":
            return "(" + ", ".join(self.pat_text(x) for x in t[1]) + ",)"
        if kind == "arr":
            return f"[{self.pat_text(t[1])}; {t[2]}]"
        return f"Pm{t[1]}"

    def pat_int(self, t):
        bits = {"u8": 8, "i8": 8, "u16": 16, "i16": 16, "u32": 32, "i32": 32, "u64": 64, "i64": 64, "u128": 128, "i128": 128,
                "usize": 64, "isize": 64}[t]
        value = self.rng.choice([0, 1, 2, 3, 4, 5, 7, 9, 10, 100, 127, 128, 255, 1000])
        if t[0] == "i" and self.chance(0.3):
            return f"-{value}" if value and value < (1 << (bits - 1)) else "0"
        return str(value) if value < (1 << (bits - 1)) else "5"

    def pat_value(self, t, scope):
        rng = self.rng
        kind = t[0]
        if kind == "int":
            lit = self.pat_int(t[1])
            if self.chance(0.3) and scope is not None:
                return f"(({self.expr(scope, 'u8', 1)}) as {t[1]})" if t[1] not in ("u128", "i128") else f"({lit}{t[1]})"
            if self.chance(0.1):
                return f"{t[1]}::{rng.choice(['MAX', 'MIN'])}"
            return f"({lit}{t[1]})" if lit.startswith("-") else f"{lit}{t[1]}"
        if kind == "bool":
            return rng.choice(["true", "false"])
        if kind == "char":
            return rng.choice(["'a'", "'b'", "'m'", "'z'", "'0'", "'5'", "' '", "'\\u{e9}'", "'A'"])
        if kind == "str":
            return rng.choice(['"a"', '"abc"', '""', '"x y"', '"abc"'])
        if kind == "opt":
            return rng.choice(["None", f"Some({self.pat_value(t[1], scope)})"])
        if kind == "res":
            return rng.choice([f"Ok({self.pat_value(t[1], scope)})", f"Err({self.pat_value(t[2], scope)})"])
        if kind == "tup":
            return "(" + ", ".join(self.pat_value(x, scope) for x in t[1]) + ",)"
        if kind == "arr":
            return "[" + ", ".join(self.pat_value(t[1], scope) for _ in range(t[2])) + "]"
        return self.enum_pat_value(t[1], scope)

    def pat_pattern(self, t, binds, nobind=False):
        """A pattern for type t; the bindings that it makes are appended to `binds` as (name, type)."""
        rng = self.rng
        kind = t[0]

        def bind(name_type):
            if nobind:
                return "_"
            binds.append(name_type)
            return name_type[0]

        if kind == "int":
            ty = t[1]
            lit = lambda: self.pat_int(ty)
            pick = rng.randrange(11)
            if pick == 0:
                return "_"
            if pick == 1:
                return bind((self.name("n"), t))
            if pick == 2:
                return lit()
            if pick == 3:
                a = lit()
                return f"{a}..=0" if a.startswith("-") else f"{a}..={min(int(a) + 20, 127 if ty == 'i8' else 1 << 20)}"
            if pick == 4:
                return f"{lit()} | {lit()}" if not nobind else "_"
            if pick == 5:
                if nobind:
                    return "_"
                n = self.name("n")
                binds.append((n, t))
                return f"{n} @ {rng.choice(['0..=9', '(1 | 3 | 5)', '10..=99', '..=4', '2..8', '(100..=255 | 0)'])}" if ty[0] == "u" else \
                    f"{n} @ {rng.choice(['-5..=9', '(1 | 3 | 5)', '0..=100', '..=4', '2..8', '(-100..=-1 | 0)'])}"
            if pick == 6:
                return rng.choice([f"{ty}::MAX", f"{ty}::MIN"])
            if pick == 7:
                return rng.choice(["0..=9", "10..=99", "..=4", "2..8", "3..=3", "1 | 3 | 5"]) if ty[0] == "u" else rng.choice(["-5..=9", "0..=100", "..=4", "..=-1", "2..8"])
            return bind((self.name("n"), t)) if pick in (8, 9) else "_"
        if kind == "bool":
            pick = rng.randrange(4)
            return ["true", "false", "_"][pick] if pick < 3 or nobind else bind((self.name("n"), t))
        if kind == "char":
            pick = rng.randrange(6)
            if pick == 0:
                return "_"
            if pick == 1:
                return bind((self.name("n"), t))
            if pick == 2:
                return rng.choice(["'a'", "'m'", "'\\u{e9}'", "'0'", "' '"])
            if pick == 3:
                return rng.choice(["'a'..='m'", "'0'..='9'", "'A'..='Z'", "'n'..='z'", "'\\u{80}'..='\\u{ff}'", "..='9'"])
            if pick == 4:
                return "'a' | 'b' | '5'"
            return bind((self.name("n"), t)) if not nobind else "_"
        if kind == "str":
            pick = rng.randrange(6)
            return ['"a"', '"abc"', '""', '"x y"', "_"][pick] if pick < 5 or nobind else bind((self.name("n"), t))
        if kind == "opt":
            pick = rng.randrange(4)
            return ["None", "_"][pick] if pick < 2 else f"Some({self.pat_pattern(t[1], binds, nobind)})"
        if kind == "res":
            pick = rng.randrange(4)
            if pick == 3:
                return "_"
            return f"Ok({self.pat_pattern(t[1], binds, nobind)})" if pick < 2 else f"Err({self.pat_pattern(t[2], binds, nobind)})"
        if kind == "tup":
            n = len(t[1])
            shape = rng.randrange(4)
            if shape == 0:
                return "(" + ", ".join(self.pat_pattern(x, binds, nobind) for x in t[1]) + ",)"
            if shape == 1:
                return f"({self.pat_pattern(t[1][0], binds, nobind)}, ..)"
            if shape == 2:
                return f"(.., {self.pat_pattern(t[1][-1], binds, nobind)})"
            return "_"
        if kind == "arr":
            n = t[2]
            shape = rng.randrange(5)
            if shape == 0:
                return "[" + ", ".join(self.pat_pattern(t[1], binds, nobind) for _ in range(n)) + "]"
            if shape == 1:
                return f"[{self.pat_pattern(t[1], binds, nobind)}, ..]"
            if shape == 2:
                return f"[.., {self.pat_pattern(t[1], binds, nobind)}]"
            if shape == 3:
                return f"[{self.pat_pattern(t[1], binds, nobind)}, .., {self.pat_pattern(t[1], binds, nobind)}]"
            return "_"
        # an enum of the program: one variant, or all variants that share nothing
        return self.enum_pattern(t[1], binds, nobind)

    # the enums

    def enum_items(self):
        rng = self.rng
        lines = []
        for k in range(rng.randint(1, 3)):
            variants = []
            for v in range(rng.randint(3, 6)):
                shape = rng.choice(["unit", "tuple", "tuple", "named"])
                if shape == "unit":
                    variants.append((f"V{v}", "unit", []))
                else:
                    fields = [self.pat_type(2, k) for _ in range(rng.randint(1, 3))]
                    variants.append((f"V{v}", shape, fields))
            self.pat_enums.append(variants)
            lines += ["#[derive(Clone, Copy, Debug, PartialEq)]", f"enum Pm{k} {{"]
            for name, shape, fields in variants:
                if shape == "unit":
                    lines.append(f"    {name},")
                elif shape == "tuple":
                    lines.append(f"    {name}({', '.join(self.pat_text(f) for f in fields)}),")
                else:
                    lines.append(f"    {name} {{ " + ", ".join(f"f{i}: {self.pat_text(f)}" for i, f in enumerate(fields)) + " },")
            lines += ["}", ""]
        return lines

    def enum_pat_value(self, k, scope):
        name, shape, fields = self.rng.choice(self.pat_enums[k])
        if shape == "unit":
            return f"Pm{k}::{name}"
        values = [self.pat_value(f, scope) for f in fields]
        if shape == "tuple":
            return f"Pm{k}::{name}({', '.join(values)})"
        return f"Pm{k}::{name} {{ " + ", ".join(f"f{i}: {v}" for i, v in enumerate(values)) + " }"

    def enum_pattern(self, k, binds, nobind):
        rng = self.rng
        name, shape, fields = rng.choice(self.pat_enums[k])
        if shape == "unit":
            return f"Pm{k}::{name}"
        if shape == "tuple":
            return f"Pm{k}::{name}({', '.join(self.pat_pattern(f, binds, nobind) for f in fields)})"
        order = list(range(len(fields)))
        rng.shuffle(order)
        rest = ", .." if self.chance(0.4) and len(order) > 1 else ""
        if rest:
            order = order[:-1]
        return f"Pm{k}::{name} {{ " + ", ".join(f"f{i}: {self.pat_pattern(fields[i], binds, nobind)}" for i in order) + f"{rest} }}"

    def digest(self, name, t, by_ref):
        """An expression of type u64 from a binding of type t."""
        deref = "*" if by_ref else ""
        if t[0] == "int" or t[0] == "bool":
            return f"(({deref}{name}) as u64)"
        if t[0] == "char":
            return f"(({deref}{name}) as u32 as u64)"
        return f"({name}.len() as u64)"

    def patterns_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        if not self.pat_enums:
            self.reg("patterns", self.pat_items())
        tag = self.name("")
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        k = rng.randrange(len(self.pat_enums))
        mode = rng.choice(["value", "value", "ref", "pair", "tuple"])
        values = [self.pat_value(("enum", k), scope) for _ in range(rng.randint(3, 7))]
        arms = []
        for arm in range(rng.randint(2, 6)):
            binds = []
            if mode == "pair":
                pattern = f"({self.pat_pattern(('enum', k), binds)}, {self.pat_pattern(('enum', k), binds)})"
            elif mode == "tuple":
                tt = ("tup", [("enum", k), ("opt", ("int", "u8"))])
                pattern = self.pat_pattern(tt, binds)
            else:
                pattern = self.pat_pattern(("enum", k), binds)
            by_ref = mode == "ref"
            digests = [self.digest(n, t, by_ref) for n, t in binds]
            body = f"h = h.wrapping_mul(31).wrapping_add({arm + 1}u64);"
            for d in digests:
                body += f" h = h.wrapping_mul(7) ^ {d};"
            guard = f" if ({digests[0]} ^ {digests[-1]}) % 3 != 1" if digests and self.chance(0.35) else ""
            arms.append(f"        {pattern}{guard} => {{ {body} }}")
        arms.append("        _ => { h = h.wrapping_add(1000); }")
        if mode == "ref":
            scrutinee = "&v"
        elif mode == "pair":
            scrutinee = "(v, w)"
        elif mode == "tuple":
            scrutinee = "(v, Some((i % 3) as u8))"
        else:
            scrutinee = "v"
        pairs = "for (i, (v, w)) in [" + ", ".join(f"({a}, {b})" for a, b in zip(values, values[1:] + values[:1])) + "].into_iter().enumerate() {"
        lines = ["{", "    let mut h: u64 = 17;", f"    {pairs}", f"        match {scrutinee} {{"] + ["    " + a for a in arms] + \
                ["        }", "    }", f'    println!("pm{tag} {{}}", h);']
        if mutable:
            text, t = rng.choice(mutable)
            lines.insert(-1, f"    {text} = h as {t};")
        return lines + ["}"]

    def pat_items(self):
        return self.enum_items()
