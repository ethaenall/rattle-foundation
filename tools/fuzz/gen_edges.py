# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `shifts`, `casts`, `tryops`, `flow` and `exits` of generate.py: shifts at the edge of the width, `as` between every
pair of widths and with floats, `char` and `bool`, the `?` operator, `let ... else` with `while let` and labeled blocks, and
the ways a program ends (`process::exit`, and panics with their messages and places).

These groups draw from a random generator of their own (`edge_rng` in generate.py), so that a seed which takes none of them
makes the same program as before they were added."""

INTS = {"i8": 8, "i16": 16, "i32": 32, "i64": 64, "u8": 8, "u16": 16, "u32": 32, "u64": 64,
        "i128": 128, "u128": 128, "isize": 64, "usize": 64}
NARROW = ["i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64"]
# Values that sit on an edge of a conversion from a float. Every one is a valid literal of f64 and of f32.
FLOAT_EDGES = ["0.0", "-0.0", "0.5", "-0.5", "1.5", "-1.5", "127.5", "128.0", "255.0", "255.5", "256.0", "-128.5", "-129.0",
               "32767.5", "65535.9", "65536.0", "2147483647.5", "2147483648.0", "4294967295.5", "4294967296.0", "-2147483649.0",
               "16777217.0", "9007199254740993.0", "1e19", "1.8446744073709552e19", "9.3e18", "-9.3e18", "1e30", "-1e30",
               "3.4e38", "1e-45", "123456789.123456789"]
# Parameters of the `?` examples: what they are given is in TRY_TEXTS and the numbers made from the state.
TRY_TEXTS = ["12", " 7 ", "-3", "x1", "", "99999999999999999999", "1001", "+5", "0x1", "1_0", "٣"]


class Edges:
    def int_types(self):
        return list(INTS) if "ints" in self.features else NARROW

    def edge_amount(self, bits):
        """A shift amount near the width: below it, on it, above it, and the largest u32."""
        return self.edge_rng.choice([0, 1, bits - 1, bits, bits + 1, 2 * bits - 1, 2 * bits, 3 * bits + 1, 255, "u32::MAX"])

    # shifts

    def shifts_statement(self, kind, scope, depth, loops, ret):
        rng = self.edge_rng
        t = rng.choice(self.int_types())
        bits, signed = INTS[t], t[0] == "i"
        v = self.expr(scope, t, 2)
        w = self.expr(scope, t, 1)
        e = self.expr(scope, rng.choice(NARROW), 1)
        tag = self.name("")
        r = rng.choice(self.int_types())
        a = [self.edge_amount(bits) for _ in range(3)]
        mutable = [(text, u) for text, u, may in scope.scalars if may and not text.startswith("(")]
        # An amount that is always below the width, of a type chosen by chance for the right operand.
        k = f"((({e}) as u8) % {bits})"
        options = [
            f"let v: {t} = {v}; println!(\"h{tag} {{}} {{}} {{}} {{}}\", v << 0, v << {bits - 1}, v >> {bits - 1}, (v >> {bits - 1}) << 1);",
            f"let v: {t} = {v}; println!(\"h{tag} {{}} {{}} {{}} {{}}\", v.wrapping_shl({a[0]}), v.wrapping_shr({a[1]}), v.wrapping_shl({a[2]}), v.wrapping_shr({a[0]}));",
            f"let v: {t} = {v}; println!(\"h{tag} {{:?}} {{:?}} {{:?}} {{:?}}\", v.checked_shl({a[0]}), v.checked_shr({a[1]}), v.checked_shl({a[2]}), v.checked_shr({a[0]}));",
            f"let v: {t} = {v}; println!(\"h{tag} {{:?}} {{:?}} {{:?}} {{:?}}\", v.overflowing_shl({a[0]}), v.overflowing_shr({a[1]}), v.overflowing_shl({a[2]}), v.overflowing_shr({a[0]}));",
            f"let v: {t} = {v}; let s = {k} as {r}; println!(\"h{tag} {{}} {{}} {{}}\", v << s, v >> s, (v << s) >> s);",
            f"let v: {t} = {v}; let s = {k} as u32; println!(\"h{tag} {{}} {{}} {{}} {{}}\", v.rotate_left(s), v.rotate_right(s + {bits}), v.rotate_left(({e}) as u32), v.rotate_right({a[0]}));",
            f"let v: {t} = {v}; let w: {t} = {w}; let s = {k} as u32; println!(\"h{tag} {{}} {{}}\", (v << s) ^ (w >> s), (v >> s).wrapping_add(w << ({bits - 1} - s)));",
            f"println!(\"h{tag} {{}} {{}} {{}} {{}}\", {t}::MAX >> {bits - 1}, {t}::MIN >> {bits - 1}, ({t}::MAX >> 1) << 1, (1 as {t}) << {bits - 1});",
            f"let one: {t} = {rng.choice(['1', '3', '5'])}; let s = {k}; println!(\"h{tag} {{}} {{}} {{:#x}}\", one << s, ({t}::MAX >> s) as u8, (one << s) as u128);"]
        if signed:
            options += [
                f"let v: {t} = {v}; let s = {k}; println!(\"h{tag} {{}} {{}} {{}}\", {t}::MIN >> s, (-1 as {t}) >> s, (v | {t}::MIN) >> s);",
                f"let v: {t} = {v}; let s = {k} as u32; println!(\"h{tag} {{}} {{}}\", (v as u{t[1:]}) >> s, ((v as u{t[1:]}) >> s) as {t});"]
        else:
            options += [f"let v: {t} = {v}; let s = {k}; println!(\"h{tag} {{}} {{}}\", (v as i{t[1:]}) >> s, (v as i{t[1:]}) << s);"]
        if mutable:
            text, u = rng.choice(mutable)
            ub = INTS[u]
            options += [
                f"{{ let s = (({e}) as u8) % {ub}; {text} <<= s; {text} >>= (s / 2) as u16; }}",
                f"{{ let s = (({e}) as u32) % {ub}; {text} = ({text} << s) ^ ({text} >> ({ub} - 1 - s)); }}",
                f"{{ let s = (({e}) as usize) % {ub}; {text} = {text}.wrapping_shl(s as u32 + {ub}) ^ ({text} >> s as i8); }}"]
        if self.risky:
            # A shift by the width or more panics: "attempt to shift left with overflow".
            op = rng.choice(["<<", ">>"])
            options += [f"if {self.cond(scope, 1)} {{ let v: {t} = {v}; let s = (({e}) as u32 % 3) + {bits}; println!(\"h{tag} {{}}\", v {op} s); }}",
                        f"if {self.cond(scope, 1)} {{ let mut v: {t} = {v}; let s = (({e}) as u32 % 3) + {bits - 1}; v {op}= s; println!(\"h{tag} {{}}\", v); }}"]
        return [rng.choice(options)]

    # casts

    def casts_statement(self, kind, scope, depth, loops, ret):
        rng = self.edge_rng
        ints = self.int_types()
        t = rng.choice(ints)
        v = self.expr(scope, t, 2)
        tag = self.name("")
        mutable = [(text, u) for text, u, may in scope.scalars if may and not text.startswith("(")]
        targets = rng.sample(ints, min(len(ints), 12))
        lit = rng.choice(FLOAT_EDGES)
        lit2 = rng.choice(FLOAT_EDGES)
        edge = rng.choice([f"{t}::MAX", f"{t}::MIN", f"({t}::MAX / 2 + 1)", f"({t}::MIN / 2)" if t[0] == "i" else f"({t}::MAX >> 3)"])
        a, b, c = rng.sample(ints, 3)
        options = [
            f"let v: {t} = {v}; println!(\"k{tag} {{:?}}\", ({', '.join(f'v as {u}' for u in targets)}));",
            f"let v: {t} = {edge}; println!(\"k{tag} {{:?}}\", ({', '.join(f'v as {u}' for u in targets)}));",
            f"let v: {t} = {v}; println!(\"k{tag} {{}} {{}} {{}}\", ((v as {a}) as {b}) as {c}, (v as {a}) as {c}, ((v as {c}) as {a}) as {b});",
            f"let v: {t} = {v}; println!(\"k{tag} {{}} {{}} {{:e}} {{:e}}\", (v as f32).to_bits(), (v as f64).to_bits(), v as f32, v as f64);",
            f"let v: {t} = {edge}; println!(\"k{tag} {{}} {{}} {{}} {{}}\", (v as f32) as {a}, (v as f64) as {b}, ((v as f32) as f64) as {c}, (v as f32) as f32 == (v as f64) as f32);",
            f"println!(\"k{tag} {{:?}}\", ({', '.join(f'({lit}f64) as {u}' for u in targets[:8])}));",
            f"println!(\"k{tag} {{:?}}\", ({', '.join(f'({lit2}f32) as {u}' for u in targets[:8])}));",
            f"let x = ({lit}f64) * (({v}) as f64 % 3.0 - 1.0); println!(\"k{tag} {{}} {{}} {{}} {{}}\", x as {a}, x as {b}, x as u8, x as i8);",
            f"let x = ({lit2}f32) + ((({v}) as u8) as f32); println!(\"k{tag} {{}} {{}} {{}} {{}}\", x as {a}, x as {b}, x as u16, x as i64);",
            f"println!(\"k{tag} {{}} {{}} {{}} {{}}\", (f64::NAN) as {a}, (f64::INFINITY) as {b}, (f64::NEG_INFINITY) as {c}, (f32::NAN) as {a});",
            f"let x = ({lit}f64) as f32; let y = ({lit2}f32) as f64; println!(\"k{tag} {{}} {{}} {{}} {{}}\", x.to_bits(), y.to_bits(), (x as f64) as f32 == x, (y as f32) as f64 == y);",
            f"let v: {t} = {v}; println!(\"k{tag} {{}} {{}} {{}}\", (v as u8) as char, ((v as u8) as char) as u32, (v == 0) as {a});",
            f"let c = char::from_u32((({v}) as u32) % 0x110000); println!(\"k{tag} {{:?}} {{}} {{}} {{}}\", c, c.map_or(0, |ch| ch as {a}), c.map_or(0, |ch| ch as u8), c.map_or(0, |ch| ch as i8));",
            f"let v: {t} = {v}; let b = v > {rng.choice(['0', '1', '100'])}; println!(\"k{tag} {{}} {{}} {{}} {{}}\", b as u8, b as {a}, (b as i64) - (!b as i64), (!b) as {a});",
        ]
        if mutable:
            text, u = rng.choice(mutable)
            options += [f"{text} = (({v}) as {a}) as {u};",
                        f"{text} = ((({v}) as {a}) as {b}) as {u};",
                        f"{{ let x = ({lit}f64) as {u}; {text} = {text}.wrapping_add(x); }}"]
        return [rng.choice(options)]

    # the ? operator

    def tryops_items(self):
        return [
            "#[derive(Debug)]",
            "enum Te { Parse(std::num::ParseIntError), Range(i64), Empty }",
            "impl From<std::num::ParseIntError> for Te { fn from(e: std::num::ParseIntError) -> Te { Te::Parse(e) } }",
            "fn te_parse(s: &str) -> Result<i64, Te> { let n: i64 = s.trim().parse()?; if n > 1000 { return Err(Te::Range(n)); } Ok(n) }",
            "fn te_sum(items: &[&str]) -> Result<i64, Te> { let mut t = 0i64; for s in items { t += te_parse(s)?; } if items.is_empty() { Err(Te::Empty) } else { Ok(t) } }",
            "fn te_first(v: &[i64]) -> Option<i64> { let a = v.first()?; let b = v.get(1)?; a.checked_add(*b) }",
            "fn te_chain(a: u32, b: u32) -> Option<u32> { let x = a.checked_mul(b)?; let y = x.checked_sub(7)?; Some(y.checked_div(b)? + 1) }",
            "fn te_conv(x: i64) -> Result<u8, std::num::TryFromIntError> { let a = u32::try_from(x)?; let b = u8::try_from(a >> 3)?; Ok(b) }",
            "fn te_box(s: &str) -> Result<i32, Box<dyn std::error::Error>> { let n: i32 = s.parse()?; if n < 0 { return Err(\"negative\".into()); } Ok(n * 2) }",
            "fn te_loop(limit: u32, bad: u32) -> Result<u32, String> { let mut acc = 0u32; for i in 0..limit { for j in 0..3u32 { if i * 3 + j == bad { return Err(format!(\"stop at {} {} after {}\", i, j, acc)); } acc += i ^ j; } } Ok(acc) }",
            ""]

    def tryops_statement(self, kind, scope, depth, loops, ret):
        rng = self.edge_rng
        self.reg("tryops", self.tryops_items())
        tag = self.name("")
        text = lambda: '"' + rng.choice(TRY_TEXTS) + '"'
        i = lambda: self.expr(scope, "i64", 1)
        u = lambda: self.expr(scope, "u32", 1)
        mutable = [(name, ty) for name, ty, may in scope.scalars if may and not name.startswith("(")]
        options = [
            f"println!(\"q{tag} {{:?}} {{:?}}\", te_parse({text()}), te_sum(&[{text()}, {text()}, {text()}]));",
            f"println!(\"q{tag} {{:?}} {{:?}}\", te_sum(&[]), te_parse(&format!(\"{{}}\", {i()})));",
            f"println!(\"q{tag} {{:?}} {{:?}}\", te_first(&[{i()}, {i()}]), te_first(&[{i()}]));",
            f"println!(\"q{tag} {{:?}} {{:?}}\", te_chain({u()}, {u()}), te_chain({u()} & 255, ({u()} & 15) + 1));",
            f"println!(\"q{tag} {{:?}} {{:?}}\", te_conv({i()}), te_conv(({i()}) & 0x7ff));",
            f"println!(\"q{tag} {{:?}} {{:?}} {{:?}}\", te_box({text()}).map_err(|e| e.to_string()), te_box(&format!(\"{{}}\", {u()})).map_err(|e| e.to_string()), te_box({text()}).map_err(|e| format!(\"{{:?}}\", e)));",
            f"println!(\"q{tag} {{:?}} {{:?}}\", te_loop(({u()}) % 5, ({u()}) % 17), te_loop({rng.randint(0, 4)}, {rng.randint(0, 14)}));",
            f"println!(\"q{tag} {{:?}} {{:?}}\", [{text()}, {text()}, \"4\"].iter().map(|s| s.parse::<i32>()).collect::<Result<Vec<_>, _>>(), [\"1\", \"2\"].iter().map(|s| s.parse::<u8>()).collect::<Result<Vec<_>, _>>());",
            f"let xs = [{u()} & 0xff, {u()} & 0xff, {u()}]; println!(\"q{tag} {{:?}} {{:?}} {{:?}}\", xs.iter().map(|&x| x.checked_add(1)).sum::<Option<u32>>(), xs.iter().try_fold(0u8, |a, &x| a.checked_add(x as u8)), xs.iter().map(|&x| u8::try_from(x).ok()).collect::<Option<Vec<u8>>>());",
            f"let f = |x: u32| -> Option<u32> {{ let y = x.checked_mul(3)?; y.checked_add(1) }}; println!(\"q{tag} {{:?}} {{:?}}\", f({u()}), f({u()} >> 20));",
            f"let r: Result<u8, String> = (|| {{ let a: u8 = u8::try_from({u()} & 0x1ff).map_err(|e| e.to_string())?; let b = a.checked_mul(2).ok_or(\"mul\".to_string())?; Ok(b) }})(); println!(\"q{tag} {{:?}}\", r);",
            f"let o: Option<i64> = Some({i()}); let r = o.filter(|x| x % 2 == 0).ok_or(\"odd\").and_then(|x| u8::try_from(x).map_err(|_| \"wide\")); println!(\"q{tag} {{:?}}\", r);"]
        if mutable:
            name, ty = rng.choice(mutable)
            options += [f"{name} = te_chain({u()}, {u()}).unwrap_or({self.literal(ty)} as u32) as {ty};",
                        f"{name} = te_parse({text()}).map(|n| n as {ty}).unwrap_or_else(|e| match e {{ Te::Range(n) => n as {ty}, Te::Parse(_) => 1, Te::Empty => 2 }});"]
        return [rng.choice(options)]

    # let-else, while let, labeled blocks, ranges that end at the type's last value

    def flow_statement(self, kind, scope, depth, loops, ret):
        rng = self.edge_rng
        t = rng.choice(self.int_types())
        a, b = self.expr(scope, t, 1), self.expr(scope, t, 1)
        tag = self.name("")
        n = rng.randint(2, 6)
        mutable = [(name, ty) for name, ty, may in scope.scalars if may and not name.startswith("(")]
        c1, c2 = self.cond(scope, 1), self.cond(scope, 1)
        last = rng.choice(["u8", "i8", "u16", "i16"])
        top = f"{last}::MAX"
        options = [
            f"'b{tag}: {{ let Some(q) = ({a}).checked_sub({b}) else {{ println!(\"f{tag} none\"); break 'b{tag}; }}; let Ok(r) = u8::try_from(q) else {{ println!(\"f{tag} wide {{}}\", q); break 'b{tag}; }}; println!(\"f{tag} {{}} {{}}\", q, r); }}",
            f"{{ let mut stack: Vec<{t}> = vec![{a}, {b}]; let mut steps = 0u32; while let Some(top) = stack.pop() {{ steps += 1; if steps > {n * 4} {{ break; }} if top != 0 && steps < {n} {{ stack.push(top / 2); stack.push(top.wrapping_sub(1)); }} println!(\"f{tag} {{}} {{}}\", steps, top); }} }}",
            f"{{ let x: Option<{t}> = ({a}).checked_add({b}); let y = ({a}).checked_sub({b}); if let Some(s) = x {{ println!(\"f{tag} add {{}}\", s); }} else if let Some(d) = y {{ println!(\"f{tag} sub {{}}\", d); }} else {{ println!(\"f{tag} neither\"); }} }}",
            f"{{ let v: {t} = {a}; println!(\"f{tag} {{}} {{}} {{}}\", matches!(v, 0 | 5..=9), matches!(v.checked_add(1), Some(x) if x > {rng.randint(0, 5)}), matches!(v, {t}::MIN..=3)); }}",
            f"{{ let r = 'a{tag}: {{ if {c1} {{ break 'a{tag} 1u8; }} if {c2} {{ break 'a{tag} 2; }} 3 }}; println!(\"f{tag} {{}}\", r); }}",
            f"{{ let mut i = 0u32; let r = loop {{ i += 1; match i % {n} {{ 0 if {c1} => break i * 10, 1 => continue, _ => {{}} }} if i > {n * 3} {{ break i; }} }}; println!(\"f{tag} {{}}\", r); }}",
            f"{{ let mut acc = 0u32; 'o{tag}: for i in 0..{n}u32 {{ 'i{tag}: for j in 0..{n}u32 {{ if (i * 3 + j) % 7 == {rng.randint(0, 6)} {{ continue 'o{tag}; }} if i + j > {n + 1} {{ break 'o{tag}; }} if j == 1 {{ continue 'i{tag}; }} acc = acc * 5 + i + j; }} }} println!(\"f{tag} {{}}\", acc); }}",
            f"{{ let mut cnt = 0u32; let mut sum = 0u64; for i in ({last}::MAX - {rng.randint(0, 5)}..={top}).rev() {{ cnt += 1; sum += i as u64; }} for i in ({last}::MIN..={last}::MIN + {rng.randint(0, 3)}) {{ cnt += 1; sum = sum.wrapping_add(i as u64); }} println!(\"f{tag} {{}} {{}}\", cnt, sum); }}",
            f"{{ let step = {rng.randint(1, 60)}; let ys: Vec<{last}> = ({last}::MAX / 2..={top}).step_by(step).collect(); let zs: Vec<{last}> = (0..={top}).rev().step_by(step * 3).take(4).collect(); println!(\"f{tag} {{:?}} {{:?}}\", ys.len(), zs); }}",
            f"{{ let lo: {t} = {a}; let hi: {t} = {b}; let (mut up, mut down) = (0u32, 0u32); for _ in lo..hi {{ up += 1; if up > 40 {{ break; }} }} for _ in (lo..=hi).rev() {{ down += 1; if down > 40 {{ break; }} }} println!(\"f{tag} {{}} {{}} {{}}\", up, down, (lo..hi).is_empty()); }}"]
        if mutable:
            name, ty = rng.choice(mutable)
            options += [f"'b{tag}: {{ let Some(q) = ({self.expr(scope, ty, 1)}).checked_mul({self.expr(scope, ty, 1)}) else {{ {name} = {self.literal(ty)}; break 'b{tag}; }}; {name} = q; }}"]
        return [rng.choice(options)]

    # the end of a program: exit codes, assertions, panics with messages

    def exits_statement(self, kind, scope, depth, loops, ret):
        rng = self.edge_rng
        tag = self.name("")
        t = rng.choice(self.int_types())
        a, b = self.expr(scope, t, 1), self.expr(scope, t, 1)
        cond = self.cond(scope, 2)
        quiet = [
            f"{{ let v: {t} = {a}; assert!(v == v, \"never {{}} {tag}\", v); assert_eq!(v, v.wrapping_add(0)); assert_ne!(v, v.wrapping_add(1), \"m{tag}\"); debug_assert!(v <= {t}::MAX); println!(\"x{tag} {{}}\", v); }}",
            f"{{ let v: Vec<{t}> = vec![{a}, {b}]; assert!(v.len() == 2); assert_eq!(&v[..1], &[v[0]]); println!(\"x{tag} {{:?}}\", v.iter().max()); }}"]
        loud = [
            f"if {cond} {{ let v: {t} = {a}; assert!(v != v.wrapping_add(0), \"state {{}} {{:?}}\", v, ({b}) > v); }}",
            f"if {cond} {{ let (l, r): ({t}, {t}) = ({a}, {b}); assert_eq!(l, r, \"the pair {tag}\"); }}",
            f"if {cond} {{ let (l, r): ({t}, {t}) = ({a}, {b}); assert_eq!(l, r); }}",
            f"if {cond} {{ let (l, r): ({t}, {t}) = ({a}, {b}); assert_ne!(l, l, \"left {{}} right {{}}\", l, r); }}",
            f"if {cond} {{ let v: {t} = {a}; unreachable!(\"v is {{}} in {tag}\", v); }}",
            f"if {cond} {{ let v: {t} = {a}; panic!(\"custom {{:?}} {{:#x}}\", v, v); }}",
            f"if {cond} {{ let n: Option<{t}> = None; println!(\"x{tag} {{}}\", n.unwrap()); }}",
            f"if {cond} {{ let n: Option<{t}> = ({a}).checked_add({b}).filter(|_| false); println!(\"x{tag} {{}}\", n.expect(\"no sum\")); }}",
            f"if {cond} {{ let r: Result<{t}, String> = Err(format!(\"bad {{}}\", {a} as i64)); println!(\"x{tag} {{}}\", r.unwrap()); }}",
            f"if {cond} {{ let r: Result<u8, _> = u8::try_from({a} as i128 + 300); println!(\"x{tag} {{}}\", r.expect(\"narrow\")); }}",
            f"if {cond} {{ let r = \"{rng.choice(['', 'q', '-', '99999999999999999999'])}\".parse::<i32>(); println!(\"x{tag} {{}}\", r.unwrap()); }}",
            f"if {cond} {{ let v = vec![{a}; {rng.randint(1, 4)}]; let at = (({b}) as usize % 3) + v.len(); println!(\"x{tag} {{}}\", v[at]); }}",
            f"if {cond} {{ let v = vec![{a}; {rng.randint(1, 4)}]; let lo = (({b}) as usize % 3) + v.len(); println!(\"x{tag} {{:?}}\", &v[lo..]); }}",
            f"if {cond} {{ let v = vec![{a}; {rng.randint(1, 4)}]; let hi = v.len() - 1; let lo = hi + 1; println!(\"x{tag} {{:?}}\", &v[lo..hi]); }}",
            f"if {cond} {{ let mut v = vec![{a}; {rng.randint(1, 4)}]; let at = v.len() + (({b}) as usize % 2); v.remove(at); }}",
            f"if {cond} {{ let a = [{a}; 3]; let at = a.len() + (({b}) as usize % 2); println!(\"x{tag} {{}}\", a[at]); }}",
            f"if {cond} {{ let c = std::cell::RefCell::new({a}); let _g = c.borrow_mut(); let h = c.borrow(); println!(\"x{tag} {{}}\", *h); }}",
            f"if {cond} {{ let s = \"héllo wörld\"; let at = (({a}) as usize % 3) * 2 + 2; println!(\"x{tag} {{}}\", &s[..at]); }}",
            f"if {cond} {{ let d = (({a}) as u8) & 0; println!(\"x{tag} {{}}\", 100u8 / d); }}",
            f"if {cond} {{ todo!(\"later {tag}\"); }}",
            f"if {cond} {{ unimplemented!(\"{tag} {{}}\", {a} as u8); }}"]
        options = quiet + (loud * 2 if self.risky else [])
        if not self.exit_made and not self.risky:
            # Once in a program: it ends here with a status of its own, and what was printed up to now is the output.
            self.exit_made = True
            code = rng.randint(3, 99)
            options = [f"if {cond} && {self.cond(scope, 1)} {{ println!(\"x{tag} out\"); std::process::exit({code}); }}",
                       f"if {cond} {{ println!(\"x{tag} out {{}}\", {a}); std::process::exit(({b}) as u8 as i32 % 90 + 3); }}"]
        return [rng.choice(options)]
