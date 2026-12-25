# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The group `abi` of generate.py: functions with many parameters of many shapes (integers up to 128 bits, floats, arrays, tuples,
structs, `Option`, `Result`, `&mut`) that return values of those shapes, called directly, through a function pointer, and by
recursion with big values. Each function mixes all of its parameters into one number and builds its result from it.

A type is ("int", name), ("flt", name), ("bool",), ("char",), ("arr", T, n), ("tup", [T, ...]), ("st", k), ("opt", T) or
("res", T, U); a parameter may also be ("mref", T), a `&mut T`."""

ABI_INTS = ["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "u128", "i128", "usize", "isize"]


class Abi:
    def abi_type(self, depth, scalar_only=False):
        rng = self.rng
        pick = rng.randrange(14 if depth > 0 and not scalar_only else 6)
        if pick <= 2:
            return ("int", rng.choice(ABI_INTS))
        if pick == 3:
            return ("flt", rng.choice(["f32", "f64"]))
        if pick == 4:
            return rng.choice([("bool",), ("char",), ("int", "u8")])
        if pick == 5:
            return ("int", rng.choice(["u128", "i128", "u64"]))
        if pick <= 7:
            return ("arr", self.abi_type(depth - 1, True), rng.randint(1, 5))
        if pick == 8:
            return ("tup", [self.abi_type(depth - 1, True) for _ in range(rng.randint(2, 4))])
        if pick <= 10:
            return ("st", self.abi_struct())
        if pick == 11:
            return ("opt", self.abi_type(depth - 1, True))
        if pick == 12:
            return ("res", self.abi_type(depth - 1, True), self.abi_type(depth - 1, True))
        return ("int", rng.choice(ABI_INTS))

    def abi_struct(self):
        if self.abi_structs and self.chance(0.6):
            return self.rng.randrange(len(self.abi_structs))
        k = len(self.abi_structs)
        fields = [self.abi_type(1, True) for _ in range(self.rng.randint(1, 5))]
        self.abi_structs.append(fields)
        self.reg(f"abi_struct{k}", ["#[derive(Clone, Copy, Debug, PartialEq)]",
                                    f"struct A{k} {{ " + ", ".join(f"f{i}: {self.abi_text(f)}" for i, f in enumerate(fields)) + " }"])
        return k

    def abi_text(self, t):
        kind = t[0]
        if kind in ("int", "flt"):
            return t[1]
        if kind == "bool":
            return "bool"
        if kind == "char":
            return "char"
        if kind == "arr":
            return f"[{self.abi_text(t[1])}; {t[2]}]"
        if kind == "tup":
            return "(" + ", ".join(self.abi_text(x) for x in t[1]) + ",)"
        if kind == "st":
            return f"A{t[1]}"
        if kind == "opt":
            return f"Option<{self.abi_text(t[1])}>"
        if kind == "res":
            return f"Result<{self.abi_text(t[1])}, {self.abi_text(t[2])}>"
        return f"&mut {self.abi_text(t[1])}"

    def abi_value(self, t, scope):
        rng = self.rng
        kind = t[0]
        if kind == "int":
            if scope is not None and self.chance(0.6):
                return f"(({self.expr(scope, rng.choice(ABI_INTS), 1)}) as {t[1]})"
            return self.literal(t[1])
        if kind == "flt":
            if scope is not None and scope.floats and self.chance(0.3):
                return f"(({rng.choice(scope.floats)[0]}) as {t[1]})"
            return self.float_literal(t[1])
        if kind == "bool":
            return self.cond(scope, 1) if scope is not None and self.chance(0.5) else rng.choice(["true", "false"])
        if kind == "char":
            return rng.choice(["'a'", "'\\u{e9}'", "'\\u{10ffff}'", "'\\0'", "'Z'", "'\\u{1f600}'"])
        if kind == "arr":
            return "[" + ", ".join(self.abi_value(t[1], scope) for _ in range(t[2])) + "]"
        if kind == "tup":
            return "(" + ", ".join(self.abi_value(x, scope) for x in t[1]) + ",)"
        if kind == "st":
            return f"A{t[1]} {{ " + ", ".join(f"f{i}: {self.abi_value(f, scope)}" for i, f in enumerate(self.abi_structs[t[1]])) + " }"
        if kind == "opt":
            return "None" if self.chance(0.3) else f"Some({self.abi_value(t[1], scope)})"
        if kind == "res":
            return f"Ok({self.abi_value(t[1], scope)})" if self.chance(0.5) else f"Err({self.abi_value(t[2], scope)})"
        return self.abi_value(t[1], scope)

    def abi_digest(self, x, t):
        """An expression of type u64 from the value x (an expression that may be evaluated twice) of type t."""
        kind = t[0]
        if kind == "int":
            if t[1] in ("u128", "i128"):
                return f"((({x}) as u64) ^ ((({x}) >> 64) as u64))"
            return f"(({x}) as u64)"
        if kind == "flt":
            return f"fb64({x})" if t[1] == "f64" else f"(fb32({x}) as u64)"
        if kind == "bool":
            return f"(({x}) as u64)"
        if kind == "char":
            return f"(({x}) as u32 as u64)"
        if kind == "arr":
            e = self.name("z")
            return f"({x}).iter().fold(7u64, |a, {e}| a.wrapping_mul(31).wrapping_add({self.abi_digest(f'(*{e})', t[1])}))"
        if kind == "tup":
            parts = [self.abi_digest(f"({x}).{i}", u) for i, u in enumerate(t[1])]
            return "(" + "".join(f"{'' if i == 0 else '.wrapping_mul(131).wrapping_add'}" + (p if i == 0 else f"({p})") for i, p in enumerate(parts)) + ")"
        if kind == "st":
            parts = [self.abi_digest(f"({x}).f{i}", u) for i, u in enumerate(self.abi_structs[t[1]])]
            return "(" + "".join(("" if i == 0 else ".wrapping_mul(131).wrapping_add") + (p if i == 0 else f"({p})") for i, p in enumerate(parts)) + ")"
        if kind == "opt":
            v = self.name("z")
            return f"(match {x} {{ Some({v}) => 1u64.wrapping_add({self.abi_digest(v, t[1])}), None => 0u64 }})"
        if kind == "res":
            v, w = self.name("z"), self.name("z")
            return (f"(match {x} {{ Ok({v}) => 3u64.wrapping_add({self.abi_digest(v, t[1])}), "
                    f"Err({w}) => 5u64.wrapping_mul({self.abi_digest(w, t[2])}) }})")
        return self.abi_digest(f"(*{x})", t[1])

    def abi_build(self, t, h):
        """An expression of type t made from h, an expression of type u64 without side effects."""
        kind = t[0]
        if kind == "int":
            return f"(({h}) as {t[1]})" if t[1] not in ("u128", "i128") else f"((({h}) as u128).wrapping_mul(0x9e3779b97f4a7c15f39cc0605cedc835) as {t[1]})"
        if kind == "flt":
            return f"((({h}) % 4096) as {t[1]} / 8.0)" if self.chance(0.7) else f"{t[1]}::from_bits((({h}) as {'u64' if t[1] == 'f64' else 'u32'}))"
        if kind == "bool":
            return f"(({h}) % 3 == 1)"
        if kind == "char":
            return f"char::from_u32((({h}) % 0xd000) as u32).unwrap_or('?')"
        if kind == "arr":
            return "[" + ", ".join(self.abi_build(t[1], f"({h}).wrapping_add({i + 1}u64).rotate_left({i + 3})") for i in range(t[2])) + "]"
        if kind == "tup":
            return "(" + ", ".join(self.abi_build(u, f"({h}).wrapping_mul({i + 3}u64)") for i, u in enumerate(t[1])) + ",)"
        if kind == "st":
            return f"A{t[1]} {{ " + ", ".join(f"f{i}: {self.abi_build(f, f'({h}).rotate_right({i + 1})')}" for i, f in enumerate(self.abi_structs[t[1]])) + " }"
        if kind == "opt":
            return f"(if ({h}) % 3 == 0 {{ None }} else {{ Some({self.abi_build(t[1], h)}) }})"
        if kind == "res":
            return f"(if ({h}) % 2 == 0 {{ Ok({self.abi_build(t[1], h)}) }} else {{ Err({self.abi_build(t[2], f'({h}) ^ 255')}) }})"
        return self.abi_build(t[1], h)

    def abi_function(self):
        """Declare a function; returns (name, parameter types, result type)."""
        rng = self.rng
        k = len(self.abi_fns)
        count = rng.choice([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14])
        params = [self.abi_type(2) for _ in range(count)]
        if self.chance(0.3):
            params[rng.randrange(count)] = ("mref", self.abi_type(1, True))
        result = self.abi_type(2) if self.chance(0.9) else ("tup", [self.abi_type(1, True) for _ in range(3)])
        signature = ", ".join(f"mut p{i}: {self.abi_text(t)}" if t[0] != "mref" else f"p{i}: {self.abi_text(t)}" for i, t in enumerate(params))
        body = [f"let mut h: u64 = {rng.randint(1, 1 << 40)};"]
        for i, t in enumerate(params):
            inner = t[1] if t[0] == "mref" else t
            value = f"(*p{i})" if t[0] == "mref" else f"p{i}"
            body.append(f"h = h.rotate_left({rng.randint(1, 63)}).wrapping_mul(0x100000001b3) ^ {self.abi_digest(value, inner)};")
            if self.chance(0.15):
                body.append(f"if h % {rng.randint(2, 5)} == 0 {{ h = h.wrapping_add({self.abi_digest(value, inner)}); }}")
            if t[0] == "mref":
                body.append(f"*p{i} = {self.abi_build(inner, f'h.wrapping_add({i}u64)')};")
        if self.chance(0.3):
            body.append(f"for i in 0..(h % 4) {{ h = h.wrapping_mul(3).wrapping_add(i); }}")
        body.append(self.abi_build(result, "h"))
        self.reg(f"abi_fn{k}", [f"fn af{k}({signature}) -> {self.abi_text(result)} {{"] + ["    " + b for b in body] + ["}", ""])
        self.abi_fns.append((f"af{k}", params, result))
        return self.abi_fns[-1]

    def abi_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        if self.chance(0.2):
            n, k = self.abi_recursion(scope)
            tag = self.name("")
            return [f'println!("ar{tag} {{}}", arec({rng.randint(1, 40)}, [{", ".join(self.abi_value(("int", "u64"), scope) for _ in range(n))}], '
                    f'{self.abi_value(("st", k), scope)}, {self.abi_value(("int", "u128"), scope)}));']
        if not self.abi_fns or (len(self.abi_fns) < 6 and self.chance(0.4)):
            self.abi_function()
        name, params, result = rng.choice(self.abi_fns)
        tag = self.name("")
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        lines = ["{"]
        args = []
        for i, t in enumerate(params):
            if t[0] == "mref":
                lines.append(f"    let mut m{i} = {self.abi_value(t[1], scope)};")
                args.append(f"&mut m{i}")
            else:
                args.append(self.abi_value(t, scope))
        how = rng.randrange(4)
        types = ", ".join(self.abi_text(t) for t in params)
        if how == 1:
            lines.append(f"    let fp: fn({types}) -> {self.abi_text(result)} = {name};")
            call = f"fp({', '.join(args)})"
        elif how == 2:
            lines.append(f"    let cl = |{', '.join(f'a{i}: {self.abi_text(t)}' for i, t in enumerate(params))}| {name}({', '.join(f'a{i}' for i in range(len(params)))});")
            call = f"cl({', '.join(args)})"
        else:
            call = f"{name}({', '.join(args)})"
        lines.append(f"    let r = {call};")
        lines.append(f'    println!("ab{tag} {{:?}} {{}}", r, {self.abi_digest("r", result)});')
        for i, t in enumerate(params):
            if t[0] == "mref":
                lines.append(f'    println!("ab{tag}m {{:?}}", m{i});')
        if mutable and self.chance(0.6):
            text, w = rng.choice(mutable)
            lines.append(f"    {text} = ({self.abi_digest('r', result)}) as {w};")
        return lines + ["}"]

    def abi_recursion(self, scope):
        """Recursion that passes a big array and a struct by value."""
        if self.abi_rec:
            return self.abi_rec
        n = self.rng.randint(2, 6)
        k = self.abi_struct()
        self.abi_rec = (n, k)
        self.reg("abi_rec", [f"fn arec(n: u32, mut big: [u64; {n}], s: A{k}, mut x: u128) -> u64 {{",
                             f"    if n == 0 {{ return big.iter().fold(x as u64, |a, &b| a.wrapping_mul(31).wrapping_add(b)) ^ ((x >> 64) as u64); }}",
                             f"    big.rotate_left(1);", f"    big[0] = big[0].wrapping_add({self.abi_digest('s', ('st', k))});",
                             f"    x = x.wrapping_mul(0x2545f4914f6cdd1d).wrapping_add(n as u128);",
                             f"    arec(n - 1, big, s, x).wrapping_add(big[{n - 1}])", "}", ""])
        return self.abi_rec
