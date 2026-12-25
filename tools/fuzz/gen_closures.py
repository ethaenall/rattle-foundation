# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The group `closures` of generate.py: closures, iterator chains, and functions that take or return closures."""


class Closures:
    def closure_scope(self, scope, t, name="x"):
        inner = scope.copy()
        inner.scalars.append((name, t, False))
        return inner

    def chain_source(self, scope, name, t, is_array):
        rng = self.rng
        lit = self.literal(t)
        others = [n for n, u, _ in self.collections(scope) if u == t and n != name]
        k = rng.randint(1, 3)
        picks = [(f"{name}.iter().copied()", True), (f"{name}.iter().rev().copied()", True), (f"{name}.iter().cloned().skip({k})", True),
                 (f"{name}.iter().step_by({k}).copied()", False),
                 (f"{name}.windows(2).map(|w| w[0].wrapping_sub(w[1]))", True),
                 (f"{name}.chunks(3).map(|c| c.iter().fold({lit}, |a, &b| a ^ b))", True),
                 (f"(0u32..{rng.randint(0, 8)}).map(|i| i as {t})", True),
                 (f"{name}.iter().zip({name}.iter().rev()).map(|(a, b)| a.wrapping_add(*b))", True),
                 (f"{name}.iter().enumerate().map(|(i, &x)| x.wrapping_add(i as {t}))", True),
                 (f"std::iter::repeat({lit}).take({rng.randint(0, 5)})", False),
                 (f"std::iter::successors(Some({lit}), |&x| x.checked_mul(3).filter(|&y| y > x && y < 100))", False),
                 (f"std::iter::once({lit}).chain({name}.iter().copied())", False),
                 (f"{name}.iter().copied().rev().skip({k}).rev()", False)]
        if others:
            picks.append((f"{name}.iter().chain({rng.choice(others)}.iter()).copied()", False))
        return rng.choice(picks)

    def chain_expr(self, scope, depth):
        """(expression of type t, t): an iterator chain over an array or Vec, ended by a terminal."""
        rng = self.rng
        found = self.collections(scope)
        if not found:
            return None
        name, t, is_array = rng.choice(found)
        source, rev_ok = self.chain_source(scope, name, t, is_array)
        inner = self.closure_scope(scope, t)
        lit, cond = self.literal(t), lambda: self.cond(inner, 1)
        text = source
        for _ in range(rng.randint(0, 3)):
            pick = rng.randrange(13)
            k = rng.randint(1, 4)
            if pick == 0:
                text += f".map(|x| {self.expr(inner, t, 2)})"
            elif pick == 1:
                text += f".filter(|&x| {cond()})"
            elif pick == 2:
                text += f".take({k + 2})"
                rev_ok = False
            elif pick == 3:
                text += f".skip({k})"
                rev_ok = False
            elif pick == 4:
                text += f".take_while(|&x| {cond()})"
                rev_ok = False
            elif pick == 5:
                text += f".skip_while(|&x| {cond()})"
                rev_ok = False
            elif pick == 6:
                text += f".inspect(|x| println!(\"in{self.name('')} {{}}\", x))"
            elif pick == 7:
                text += f".scan({lit}, |s, x| {{ *s = s.wrapping_add(x); Some(*s) }})"
                rev_ok = False
            elif pick == 8:
                text += f".flat_map(|x| [x, x.wrapping_add({k}{t})])"
                rev_ok = False
            elif pick == 9:
                text += f".filter_map(|x| if {cond()} {{ Some({self.expr(inner, t, 1)}) }} else {{ None }})"
                rev_ok = False
            elif pick == 10 and rev_ok:
                text += ".rev()"
            elif pick == 11:
                text += ".fuse()"
            else:
                text += f".step_by({k})"
                rev_ok = False
        tail = rng.randrange(16)
        cap = f".take(8)" if tail == 15 else ""
        terminals = [f".fold({lit}, |a, x| a.wrapping_mul(31).wrapping_add(x))", ".count() as @", f".max().unwrap_or({lit})",
                     f".min().unwrap_or({lit})", f".last().unwrap_or({lit})", f".nth({rng.randint(0, 4)}).unwrap_or({lit})",
                     f".position(|x| {cond()}).map_or({lit}, |p| p as @)", f".any(|x| {cond()}) as u8 as @",
                     f".all(|x| {cond()}) as u8 as @", f".find(|&x| {cond()}).unwrap_or({lit})",
                     f".max_by_key(|&x| x % {rng.randint(2, 7)}{t}).unwrap_or({lit})", f".min_by_key(|&x| x % {rng.randint(2, 7)}{t}).unwrap_or({lit})",
                     f".reduce(|a, b| a.wrapping_sub(b)).unwrap_or({lit})", f".try_fold({lit}, |a, x| a.checked_add(x)).unwrap_or({lit})",
                     f".min_by(|a, b| b.cmp(a)).unwrap_or({lit})", f".take(8).map(|x| x & 3).sum::<@>()"]
        terminal = terminals[tail].replace("@", t)
        return f"({text}{terminal})", t

    def closures_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        if kind == "cchain":
            chain = self.chain_expr(scope, depth)
            if not chain:
                return []
            text, t = chain
            if mutable and self.chance(0.7):
                target, u = rng.choice(mutable)
                return [f"{target} = ({text}) as {u};"]
            return [f'println!("ch{self.name("")} {{}}", {text});']
        found = self.collections(scope)
        if kind == "ccollect" and found:
            name, t, _ = rng.choice(found)
            inner = self.closure_scope(scope, t)
            source = rng.choice([f"{name}.iter().copied()", f"{name}.iter().rev().copied()"])
            ends = [f".map(|x| {self.expr(inner, t, 2)}).collect::<Vec<_>>()", f".filter(|&x| {self.cond(inner, 1)}).collect::<Vec<_>>()",
                    f".partition::<Vec<_>, _>(|&x| {self.cond(inner, 1)})", f".map(|x| (x, x.wrapping_add(1))).unzip::<_, _, Vec<_>, Vec<_>>()",
                    f".collect::<std::collections::BTreeSet<_>>().into_iter().collect::<Vec<_>>()",
                    f".enumerate().map(|(i, x)| (i, x)).max_by_key(|&(_, x)| x % 5).map(|p| p.0)",
                    ".rev().collect::<Vec<_>>()", f".map(|x| format!(\"<{{}}>\", x)).collect::<Vec<_>>().join(\"\")",
                    f".zip({source}.skip(1)).collect::<Vec<_>>()", ".peekable().next()"]
            return [f'println!("cc{self.name("")} {{:?}}", {source}{rng.choice(ends)});']
        if kind == "cmut":
            t, u = self.ty(), self.ty()
            seed_a, seed_b = self.expr(scope, t, 2), self.expr(scope, t, 2)
            tag = self.name("")
            inner = self.closure_scope(scope, t, "z")
            body = self.expr(inner, t, 2)
            lines = ["{", f"    let mut count{tag}: u32 = 0;", f"    let mut acc{tag}: {t} = {self.literal(t)};", f"    let k{tag} = {self.expr(scope, t, 1)};",
                     f"    let mut f = |z: {t}| -> {t} {{ count{tag} += 1; acc{tag} = acc{tag}.wrapping_add(z ^ k{tag}); acc{tag}.wrapping_add({body}) }};",
                     f"    let r1 = f({seed_a});", f"    let r2 = f(r1);", f"    let r3 = f({seed_b});",
                     f'    println!("cm{tag} {{}} {{}} {{}} {{}} {{}}", r1, r2, r3, count{tag}, acc{tag});']
            if mutable:
                text, w = rng.choice(mutable)
                lines.append(f"    {text} = (r3 ^ acc{tag}) as {w};")
            return lines + ["}"]
        if kind == "cmove" and mutable:
            text, t = rng.choice(mutable)
            if text.startswith("("):
                return []
            tag = self.name("")
            inner = self.closure_scope(scope, t, "z")
            return ["{", f"    let mut cap{tag} = {text};", f"    let g = move |z: {t}| z.wrapping_add(cap{tag}).wrapping_mul(3);",
                    f"    cap{tag} = cap{tag}.wrapping_add(1);", f"    let first = g({self.expr(scope, t, 1)});",
                    f'    println!("mv{tag} {{}} {{}}", first, cap{tag});', f"    {text} = first;", "}"]
        if kind == "cfn":
            t = rng.choice(["u8", "i16", "u32", "i64", "u64", "i32"])
            self.reg(f"closure_fns_{t}", self.closure_items(t))
            tag = self.name("")
            a, b = self.expr(scope, t, 2), self.expr(scope, t, 2)
            inner = self.closure_scope(scope, t, "z")
            text, u = rng.choice(mutable) if mutable and self.chance(0.5) else (None, None)
            options = [f"ap_{t}(|z| {self.expr(inner, t, 2)}, {a})", f"rep_{t}(|z| {self.expr(inner, t, 1)}, {rng.randint(0, 4)}, {a})",
                       f"mk_{t}({a})({b})", f"bx_{t}({a})({b})", f"cmp_{t}(neg_{t}, inc_{t}, {a})", f"fs_{t}({a}).iter().fold({b}, |acc, f| f(acc))",
                       f"comp_{t}(inc_{t}, |z| {self.expr(inner, t, 1)})({a})", f"(if {a} > {b} {{ neg_{t} as fn({t}) -> {t} }} else {{ inc_{t} }})({a})"]
            value = rng.choice(options)
            if text:
                # Through a variable: a closure that comp_ returns borrows `text` until the end of the statement.
                return [f"let cv = ({value}) as {u};", f"{text} = cv;"]
            return [f'println!("cf{tag} {{}}", {value});']
        return []

    def closure_items(self, t):
        return [f"fn inc_{t}(x: {t}) -> {t} {{ x.wrapping_add(1) }}", f"fn neg_{t}(x: {t}) -> {t} {{ x.wrapping_neg() }}",
                f"fn ap_{t}<F: Fn({t}) -> {t}>(f: F, x: {t}) -> {t} {{ f(x) }}",
                f"fn rep_{t}<F: FnMut({t}) -> {t}>(mut f: F, n: u32, x: {t}) -> {t} {{ let mut r = x; for _ in 0..n {{ r = f(r); }} r }}",
                f"fn mk_{t}(k: {t}) -> impl Fn({t}) -> {t} {{ move |x| x.wrapping_add(k) }}",
                f"fn bx_{t}(k: {t}) -> Box<dyn Fn({t}) -> {t}> {{ if k % 2 == 0 {{ Box::new(move |x| x ^ k) }} else {{ Box::new(move |x| x.wrapping_mul(k)) }} }}",
                f"fn cmp_{t}(f: fn({t}) -> {t}, g: fn({t}) -> {t}, x: {t}) -> {t} {{ g(f(x)) }}",
                f"fn fs_{t}(k: {t}) -> Vec<Box<dyn Fn({t}) -> {t}>> {{ vec![Box::new(inc_{t}), Box::new(move |x| x.wrapping_sub(k)), Box::new(|x| x ^ 85)] }}",
                f"fn comp_{t}<F: Fn({t}) -> {t}, G: Fn({t}) -> {t}>(f: F, g: G) -> impl Fn({t}) -> {t} {{ move |x| g(f(x)) }}", ""]
