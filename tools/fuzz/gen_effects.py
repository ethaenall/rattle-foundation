# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `drop`, `order`, `consts` and `collections` of generate.py: what a program prints while values are dropped,
in which order operands are evaluated, what constants and statics hold, and what the standard collections do."""


class Effects:
    # drop

    def drop_items(self):
        return ["struct D(u32);", "impl Drop for D { fn drop(&mut self) { println!(\"drop {}\", self.0); } }",
                "struct W { a: D, b: D, n: u32 }", "trait Id { fn id(&self) -> u32; }", "impl Id for D { fn id(&self) -> u32 { self.0 } }",
                "fn eat(d: D) -> u32 { println!(\"eat {}\", d.0); d.0 }", "fn pass(d: D) -> D { println!(\"pass {}\", d.0); d }",
                "fn early(n: u32, d: D) -> u32 { let _local = D(n + 100); if n % 2 == 0 { return n; } let _more = D(n + 200); drop(d); n + 1 }",
                "fn mk(n: u32) -> W { W { a: D(n), b: D(n + 1), n } }", ""]

    def drop_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        self.reg("drop", self.drop_items())
        n = lambda: f"(({self.expr(scope, 'u32', 1)}) & 15)"
        tag = self.name("")
        options = [
            f"let _a = D({n()}); let _b = D({n()}); println!(\"m{tag}\"); drop(_a); println!(\"m{tag}b\");",
            f"let _ = D({n()}); println!(\"m{tag}\"); let _keep = D({n()}); println!(\"m{tag}b\");",
            f"let x = D(1); let x = D({n()}); println!(\"m{tag} {{}}\", x.0);",
            f"D({n()}).0; println!(\"m{tag}\"); let l = D({n()}).0 + D({n()}).0; println!(\"m{tag} {{}}\", l);",
            f"match D({n()}).0 {{ v if v > 7 => println!(\"m{tag} big {{}}\", v), v => println!(\"m{tag} small {{}}\", v) }} println!(\"m{tag}e\");",
            f"let w = mk({n()}); let W {{ a, .. }} = w; println!(\"m{tag} {{}}\", a.0);",
            f"let w = mk({n()}); println!(\"m{tag} {{}}\", w.n); drop(w);",
            f"let v = vec![D({n()}), D({n()}), D({n()})]; println!(\"m{tag} {{}}\", v.len()); drop(v);",
            f"let (a, _) = (D({n()}), D({n()})); println!(\"m{tag} {{}}\", a.0);",
            f"let mut s = D({n()}); s = D({n()}); println!(\"m{tag} {{}}\", s.0);",
            f"let mut o = Some(D({n()})); let t = o.take(); println!(\"m{tag} {{}}\", o.is_none()); drop(t);",
            f"let mut d = D({n()}); let old = std::mem::replace(&mut d, D({n()})); println!(\"m{tag} {{}}\", old.0); std::mem::forget(old);",
            f"for i in 0..{rng.randint(1, 3)}u32 {{ let _d = D(i + 50); if i == {rng.randint(0, 2)} {{ break; }} println!(\"m{tag} {{}}\", i); }}",
            f"let r = early({n()}, D({n()})); println!(\"m{tag} {{}}\", r);",
            f"let b: Box<D> = Box::new(D({n()})); let c = move || b.0; println!(\"m{tag} {{}}\", c()); println!(\"m{tag}e\");",
            f"let rc = std::rc::Rc::new(D({n()})); let rc2 = rc.clone(); drop(rc); println!(\"m{tag}\"); drop(rc2); println!(\"m{tag}e\");",
            f"let arr = [D({n()}), D({n()})]; let [x, _y] = arr; println!(\"m{tag} {{}}\", x.0);",
            f"let t = (D({n()}), D({n()})); let (p, q) = t; drop(q); println!(\"m{tag} {{}}\", p.0);",
            f"let id: Box<dyn Id> = Box::new(D({n()})); println!(\"m{tag} {{}}\", id.id());",
            f"let x = eat(pass(D({n()}))); println!(\"m{tag} {{}}\", x);",
            f"let v: Vec<D> = (0..{rng.randint(1, 4)}).map(|i| D(i + 30)).collect(); let kept: Vec<D> = v.into_iter().filter(|d| d.0 % 2 == 0).collect(); println!(\"m{tag} {{}}\", kept.len());",
            f"let mut v = vec![D(1), D(2), D(3)]; v.remove(1); v.truncate(1); v.push(D({n()})); println!(\"m{tag} {{}}\", v.len());",
            f"let x = if {self.cond(scope, 1)} {{ D({n()}) }} else {{ D({n()}) }}; println!(\"m{tag} {{}}\", x.0);",
            f"{{ let _g = D({n()}); }} println!(\"m{tag}\");",
            f"let o = Some(D({n()})); if let Some(ref d) = o {{ println!(\"m{tag} {{}}\", d.0); }} match o {{ Some(d) => println!(\"m{tag} took {{}}\", d.0), None => {{}} }}",
            f"let r: Result<D, D> = if {self.cond(scope, 1)} {{ Ok(D({n()})) }} else {{ Err(D({n()})) }}; let _ = r.map(|d| d.0 + 1).unwrap_or(0);",
            f"let mut it = vec![D(40), D(41), D(42)].into_iter(); let first = it.next(); println!(\"m{tag} {{}}\", first.map_or(0, |d| d.0)); drop(it);"]
        return ["{"] + self.nested([rng.choice(options)]) + ["}"]

    # order

    def order_items(self):
        return ["fn tv<X>(tag: u32, v: X) -> X { println!(\"ev {}\", tag); v }",
                "struct Rec { a: u32, b: u32, c: u32 }",
                "fn three(a: u32, b: u32, c: u32) -> u32 { a.wrapping_mul(100).wrapping_add(b.wrapping_mul(10)).wrapping_add(c) }",
                "impl Rec { fn sum(&self, x: u32) -> u32 { self.a.wrapping_add(self.b).wrapping_add(self.c).wrapping_add(x) } }", ""]

    def order_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        self.reg("order", self.order_items())
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        tag = self.name("")
        base = int(tag) * 10
        def tv(i, t):
            return f"tv({base + i}, {self.cond(scope, 1) if t == 'bool' else self.expr(scope, t, 1)})"
        t = self.ty()
        small = lambda i: f"(tv({base + i}, {self.expr(scope, t, 1)}) & 7{t})"
        options = [
            f"let r = {small(1)} + {small(2)} * {small(3)}; println!(\"o{tag} {{}}\", r);",
            f"let r = {tv(1, t)}.wrapping_add({tv(2, t)}).wrapping_mul({tv(3, t)}); println!(\"o{tag} {{}}\", r);",
            f"let r = three({tv(1, 'u32')}, {tv(2, 'u32')}, {tv(3, 'u32')}); println!(\"o{tag} {{}}\", r);",
            f"let r = Rec {{ c: {tv(1, 'u32')}, a: {tv(2, 'u32')}, b: {tv(3, 'u32')} }}.sum({tv(4, 'u32')}); println!(\"o{tag} {{}}\", r);",
            f"let r = [{tv(1, t)}, {tv(2, t)}, {tv(3, t)}]; println!(\"o{tag} {{:?}}\", r);",
            f"let r = ({tv(1, t)}, {tv(2, 'u8')}, {tv(3, t)}); println!(\"o{tag} {{:?}}\", r);",
            f"let r = {tv(1, 'bool')} && {tv(2, 'bool')} || {tv(3, 'bool')} && {tv(4, 'bool')}; println!(\"o{tag} {{}}\", r);",
            f"let r = format!(\"{{}}{{}}{{}}\", {tv(1, t)}, {tv(2, t)}, {tv(3, t)}); println!(\"o{tag} {{}}\", r);",
            f"let r = vec![{tv(1, t)}, {tv(2, t)}]; println!(\"o{tag} {{:?}}\", r);",
            f"let mut a = [0{t}; 4]; a[(({tv(1, 'usize')}) & 3) as usize] = {tv(2, t)}; println!(\"o{tag} {{:?}}\", a);",
            f"let mut a = [1{t}; 4]; a[(({tv(1, 'usize')}) & 3) as usize] += {tv(2, t)} & 3; println!(\"o{tag} {{:?}}\", a);",
            f"let mut a = [1{t}; 4]; a[(({tv(1, 'usize')}) & 3) as usize] ^= {tv(2, t)}; println!(\"o{tag} {{:?}}\", a);",
            f"let mut v = vec![1{t}, 2, 3]; v.push({tv(1, t)}); let n = v.len(); v[({tv(2, 'usize')}) % n] = {tv(3, t)}; println!(\"o{tag} {{:?}}\", v);",
            f"let r = if {tv(1, 'bool')} {{ {tv(2, t)} }} else {{ {tv(3, t)} }}; println!(\"o{tag} {{}}\", r);",
            f"let r = match {tv(1, 'u8')} % 3 {{ 0 => {tv(2, t)}, 1 => {tv(3, t)}, _ => {tv(4, t)} }}; println!(\"o{tag} {{}}\", r);",
            f"let c = std::cell::Cell::new(1u32); let f = |k: u32| {{ c.set(c.get() * 3 + k); c.get() }}; let r = f(1) + f(2) * f(3); println!(\"o{tag} {{}} {{}}\", r, c.get());",
            f"let mut i = 0u32; let mut next = || {{ i += 1; i }}; let r = (next(), next(), next()); println!(\"o{tag} {{:?}}\", r);",
            f"let mut x = {self.expr(scope, 'u8', 1)} & 31; let y = {{ x += 1; x }} + {{ x *= 2; x }}; println!(\"o{tag} {{}} {{}}\", y, x);",
            f"let mut i = 0u32; while {{ i += 1; println!(\"cond{tag} {{}}\", i); i < 3 }} {{ println!(\"body{tag} {{}}\", i); }}",
            f"let s = {tv(1, 'u32')} as u64 + ({tv(2, 'u8')} as u64) * ({tv(3, 'u16')} as u64); println!(\"o{tag} {{}}\", s);",
            f"let r = {tv(1, t)} < {tv(2, t)} && {tv(3, t)} == {tv(4, t)}; println!(\"o{tag} {{}}\", r);",
            f"let r = Some({tv(1, t)}).map(|x| x.wrapping_add({tv(2, t)})).unwrap_or({tv(3, t)}); println!(\"o{tag} {{}}\", r);",
            f"let r = Some({tv(1, t)}).or(Some({tv(2, t)})); println!(\"o{tag} {{:?}}\", r);",
            ]
        if mutable and self.chance(0.4):
            text, w = rng.choice(mutable)
            options = [f"{text} = (({tv(1, w)}).wrapping_add({tv(2, w)})) as {w};", f"{text} = {tv(1, w)}; {text} = {text}.wrapping_add({tv(2, w)});"]
        return ["{"] + self.nested([rng.choice(options)]) + ["}"]

    def shadow_statement(self, kind, scope, depth, loops, ret):
        """`let mut x: u = (x) as u;`: every later statement of the block sees the new x, of the new type."""
        names = [(text, t) for text, t, may in scope.scalars if may and text.isidentifier()]
        if not names:
            return []
        text, t = self.rng.choice(names)
        u = self.ty()
        scope.scalars[:] = [(n, v, may) for n, v, may in scope.scalars if n != text] + [(text, u, True)]
        return [f"let mut {text}: {u} = ({text}) as {u};"] + ([f"{text} = {text}.wrapping_add(1);"] if self.chance(0.5) else [])

    # consts and statics

    def const_items(self):
        rng = self.rng
        lines = []
        for i in range(rng.randint(2, 4)):
            t = self.ty()
            a, b = self.const_value(t), self.const_value(t)
            forms = [f"{a}.wrapping_add({b})", f"{a}.wrapping_mul({b})", f"{a} ^ {b}", f"{a}.rotate_left({rng.randint(0, 70)})",
                     f"if {a} > {b} {{ {a} }} else {{ {b}.wrapping_neg() }}", f"({a} as u8) as {t}", f"!{a}", f"{a}.saturating_sub({b})",
                     f"match {a}.checked_add({b}) {{ Some(x) => x, None => {t}::MAX }}", f"{a}.overflowing_mul({b}).0", f"{a}.wrapping_shl({rng.randint(0, 130)})",
                     f"{a}.count_ones() as {t}", f"{a}.leading_zeros() as {t}", f"{a}.swap_bytes()", f"{a} / ({b} | 1)" if t[0] == "u" else f"{a}.wrapping_div({b} | 1)",
                     f"{a}.rem_euclid(7)", f"{a}.pow({rng.randint(0, 3)}) & {t}::MAX".replace(f"{a}.pow", f"({a} & 3).pow"),
                     f"cf{i}({a}, {rng.randint(0, 6)})"]
            lines += [f"const fn cf{i}(x: {t}, n: u32) -> {t} {{ let mut r = x; let mut i = 0; while i < n {{ r = r.wrapping_mul(3).wrapping_add(i as {t}); i += 1; }} r }}",
                      f"const K{i}: {t} = {rng.choice(forms)};"]
            self.const_names.append((f"K{i}", t))
            if self.chance(0.4):
                lines += [f"static S{i}: [{t}; 3] = [{a}, {b}, K{i}];"]
                self.static_names.append((f"S{i}", t))
        lines += ["const N0: usize = 3 + 4 * 2;", "const GREETING: &str = \"static str \\u{e9}\";", "static TABLE: [u8; 8] = [1, 2, 3, 5, 8, 13, 21, 34];",
                  "fn sumn<const N: usize>(a: [u8; N]) -> u32 { let mut s = 0u32; for x in a { s = s * 3 + x as u32; } s + N as u32 }",
                  "struct Pt { x: i32, y: i32 }", "const ORIGIN: Pt = Pt { x: -1, y: 2 };", "impl Pt { const UNIT: Pt = Pt { x: 1, y: 1 }; const fn sum(&self) -> i32 { self.x + self.y } }",
                  "const PSUM: i32 = ORIGIN.sum() + Pt::UNIT.sum();", ""]
        return lines

    def const_value(self, t):
        return self.literal(t)

    def consts_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        self.reg("consts", self.const_items_once())
        tag = self.name("")
        mutable = [(text, tt) for text, tt, may in scope.scalars if may]
        options = [f"println!(\"c{tag} {{}} {{}} {{:?}} {{}}\", GREETING, PSUM, TABLE, sumn([1u8, 2, 3, {self.expr(scope, 'u8', 1)}]));",
                   f"println!(\"c{tag} {{}} {{}}\", TABLE.iter().map(|&x| x as u32).sum::<u32>(), sumn(TABLE) + sumn([7; 2]));",
                   f"let a = [{self.expr(scope, 'u8', 1)}; N0]; println!(\"c{tag} {{}} {{}}\", a.len(), GREETING.len());"]
        for name, t in self.const_names:
            options.append(f"println!(\"c{tag} {{}} {{:?}}\", {name}, {name}.checked_add(1));")
            if mutable:
                text, w = rng.choice(mutable)
                options.append(f"{text} = ({name}.wrapping_add(({self.expr(scope, t, 1)}))) as {w};")
        for name, t in self.static_names:
            options.append(f"println!(\"c{tag} {{:?}} {{}}\", {name}, {name}.iter().fold(0{t}, |a, &b| a.wrapping_add(b)));")
        return [rng.choice(options)]

    def const_items_once(self):
        if not self.const_made:
            self.const_made = self.const_items()
        return self.const_made

    # atomics

    def atomic_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        tag = self.name("")
        t = rng.choice(["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "usize", "isize"])
        name = f"Atomic{t[0].upper()}{t[1:]}"
        a, b = self.expr(scope, t, 1), self.expr(scope, t, 1)
        op = rng.choice(["fetch_add", "fetch_sub", "fetch_and", "fetch_or", "fetch_xor", "fetch_nand", "fetch_max", "fetch_min", "swap"])
        lines = ["{", f"    use std::sync::atomic::{{{name}, Ordering}};", f"    let a = {name}::new({a});", f"    let old = a.{op}({b}, Ordering::SeqCst);",
                 f"    let r = a.compare_exchange({self.expr(scope, t, 1)}, {b}, Ordering::SeqCst, Ordering::SeqCst);",
                 f"    let u = a.fetch_update(Ordering::SeqCst, Ordering::SeqCst, |x| if x % 2 == 0 {{ Some(x.wrapping_add(1)) }} else {{ None }});",
                 f"    println!(\"a{tag} {{}} {{:?}} {{:?}} {{}}\", old, r, u, a.load(Ordering::SeqCst));", "}"]
        return lines

    # collections

    def collection_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        tag = self.name("")
        n, m = rng.randint(5, 120), rng.randint(3, 50)
        seed = self.expr(scope, "u32", 1)
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        lcg = f"let mut x: u32 = {seed}; let mut next = || {{ x = x.wrapping_mul(1103515245).wrapping_add(12345); x >> 8 }};"
        options = [
            f"{lcg} let mut mp = std::collections::HashMap::new(); for i in 0..{n}u32 {{ let k = next() % {m}; *mp.entry(k).or_insert(0u32) += i % 7; if i % 3 == 0 {{ mp.remove(&(next() % {m})); }} }} "
            f"let mut tot = 0u64; for (k, v) in &mp {{ tot = tot.wrapping_add((*k as u64 + 1) * (*v as u64 + 1)); }} let mut ks: Vec<_> = mp.iter().map(|(k, v)| (*k, *v)).collect(); ks.sort(); "
            f"println!(\"h{tag} {{}} {{}} {{:?}} {{:?}}\", mp.len(), tot, ks.first(), mp.get(&{rng.randint(0, m)}));",
            f"{lcg} let mut bt = std::collections::BTreeMap::new(); for i in 0..{n}u32 {{ bt.insert(next() % {m}, i); if i % 4 == 0 {{ bt.pop_first(); }} }} "
            f"println!(\"b{tag} {{:?}} {{:?}} {{:?}} {{:?}}\", bt.iter().take(4).collect::<Vec<_>>(), bt.range({m // 3}..{m // 2}).count(), bt.first_key_value(), bt.last_key_value());",
            f"{lcg} let mut dq = std::collections::VecDeque::new(); for i in 0..{n}u32 {{ match next() % 4 {{ 0 => dq.push_front(i), 1 => dq.push_back(i), 2 => {{ dq.pop_front(); }} _ => {{ dq.pop_back(); }} }} }} "
            f"dq.rotate_left(dq.len() / 2); println!(\"q{tag} {{:?}} {{:?}} {{}}\", dq, dq.iter().rev().take(3).collect::<Vec<_>>(), dq.len());",
            f"{lcg} let mut hp = std::collections::BinaryHeap::new(); for i in 0..{n}u32 {{ hp.push((next() % {m}, i)); if i % 5 == 4 {{ hp.pop(); }} }} "
            f"let top = hp.peek().copied(); let sorted = hp.into_sorted_vec(); println!(\"p{tag} {{:?}} {{:?}} {{}}\", top, &sorted[..sorted.len().min(3)], sorted.len());",
            f"{lcg} let mut hp = std::collections::BinaryHeap::new(); for i in 0..{n}u32 {{ hp.push(std::cmp::Reverse((next() % {m}, i))); }} let mut out = vec![]; while let Some(std::cmp::Reverse(p)) = hp.pop() {{ out.push(p.0); if out.len() > 6 {{ break; }} }} println!(\"p{tag} {{:?}}\", out);",
            f"{lcg} let mut hs = std::collections::HashSet::new(); let mut bs = std::collections::BTreeSet::new(); for _ in 0..{n} {{ let k = next() % {m}; hs.insert(k); bs.insert(k % 7); }} "
            f"let mut v: Vec<_> = hs.iter().copied().collect(); v.sort_unstable(); println!(\"s{tag} {{:?}} {{:?}} {{}}\", &v[..v.len().min(5)], bs, hs.contains(&{rng.randint(0, m)}));",
            f"{lcg} let mut v: Vec<(u32, u32)> = (0..{n}u32).map(|i| (next() % {max(2, m // 4)}, i)).collect(); v.sort_by_key(|p| p.0); let ok = v.windows(2).all(|w| w[0].0 < w[1].0 || (w[0].0 == w[1].0 && w[0].1 < w[1].1)); "
            f"v.sort_by(|a, b| b.1.cmp(&a.1)); let mut w: Vec<u32> = v.iter().map(|p| p.1).collect(); w.sort_unstable(); w.dedup(); println!(\"v{tag} {{}} {{:?}} {{}}\", ok, &v[..v.len().min(3)], w.len());",
            f"{lcg} let mut v: Vec<u32> = (0..{n}).map(|_| next() % {m}).collect(); v.sort(); let a = v.binary_search(&{rng.randint(0, m)}).is_ok(); let p = v.partition_point(|&x| x < {rng.randint(0, m)}); v.dedup(); v.reverse(); println!(\"v{tag} {{}} {{}} {{:?}}\", a, p, &v[..v.len().min(4)]);",
            f"let o: Option<u32> = Some({seed}); let r: Result<u32, String> = o.filter(|x| x % 2 == 0).ok_or_else(|| format!(\"odd {{}}\", {seed})); println!(\"o{tag} {{:?}} {{:?}} {{:?}} {{:?}}\", r, o.zip(Some('c')), o.and_then(|x| x.checked_mul(3)), o.xor(None));",
            f"let words = [\"b\", \"a\", \"c\", \"a\", \"b\", \"a\"]; let mut cnt: std::collections::BTreeMap<&str, usize> = std::collections::BTreeMap::new(); for w in words.iter().take({rng.randint(0, 6)}) {{ *cnt.entry(*w).or_default() += 1; }} println!(\"w{tag} {{:?}}\", cnt);",
            f"let v = std::iter::from_fn({{ let mut c = {rng.randint(0, 3)}u32; move || {{ c += 1; if c < 7 {{ Some(c * c) }} else {{ None }} }} }}).collect::<Vec<_>>(); println!(\"f{tag} {{:?}}\", v);"]
        if mutable:
            text, w = rng.choice(mutable)
            options.append(f"{lcg} let mut hp = std::collections::BinaryHeap::new(); for _ in 0..{n} {{ hp.push(next() % {m}); }} {text} = (hp.pop().unwrap_or(0)) as {w};")
        return ["{"] + self.nested([rng.choice(options)]) + ["}"]
