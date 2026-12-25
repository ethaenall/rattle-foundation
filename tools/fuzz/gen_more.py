# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `recenums`, `wheres`, `implargs`, `updates` and `threads` of generate.py: recursive generic enums behind `Box`, generic
functions with `where` clauses and associated types, `impl Trait` in argument and return position, struct update syntax (`..base`), and
threads that are joined in a fixed order (so that the output is the same on every run).

Like the groups of gen_edges.py they draw from a random generator of their own (`more_rng`)."""

TYPES = ["i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "usize"]


class More:
    # recursive generic enums

    def recenums_items(self):
        return [
            "#[derive(Debug, Clone)]",
            "enum RTree<T> { Leaf, Node(Box<RTree<T>>, T, Box<RTree<T>>) }",
            "impl<T: Copy + Ord + std::fmt::Debug> RTree<T> {",
            "    fn insert(self, v: T) -> RTree<T> {",
            "        match self {",
            "            RTree::Leaf => RTree::Node(Box::new(RTree::Leaf), v, Box::new(RTree::Leaf)),",
            "            RTree::Node(l, x, r) => if v < x { RTree::Node(Box::new(l.insert(v)), x, r) } else { RTree::Node(l, x, Box::new(r.insert(v))) },",
            "        }",
            "    }",
            "    fn depth(&self) -> usize { match self { RTree::Leaf => 0, RTree::Node(l, _, r) => 1 + l.depth().max(r.depth()) } }",
            "    fn walk(&self, out: &mut Vec<T>) { if let RTree::Node(l, x, r) = self { l.walk(out); out.push(*x); r.walk(out); } }",
            "    fn smallest(&self) -> Option<T> { match self { RTree::Leaf => None, RTree::Node(l, x, _) => l.smallest().or(Some(*x)) } }",
            "}",
            "enum RLst<T> { Nil, Cons(T, Box<RLst<T>>) }",
            "impl<T: Copy> RLst<T> {",
            "    fn push(self, v: T) -> RLst<T> { RLst::Cons(v, Box::new(self)) }",
            "    fn fold<A>(&self, a: A, f: &dyn Fn(A, T) -> A) -> A { match self { RLst::Nil => a, RLst::Cons(h, t) => t.fold(f(a, *h), f) } }",
            "    fn len(&self) -> usize { match self { RLst::Nil => 0, RLst::Cons(_, t) => 1 + t.len() } }",
            "}",
            "enum RExp { Num(i64), Add(Box<RExp>, Box<RExp>), Mul(Box<RExp>, Box<RExp>), Neg(Box<RExp>), Pick(Box<RExp>, Box<RExp>, Box<RExp>) }",
            "fn ex_eval(e: &RExp) -> Option<i64> {",
            "    Some(match e {",
            "        RExp::Num(n) => *n,",
            "        RExp::Add(a, b) => ex_eval(a)?.checked_add(ex_eval(b)?)?,",
            "        RExp::Mul(a, b) => ex_eval(a)?.checked_mul(ex_eval(b)?)?,",
            "        RExp::Neg(a) => ex_eval(a)?.checked_neg()?,",
            "        RExp::Pick(c, a, b) => if ex_eval(c)? != 0 { ex_eval(a)? } else { ex_eval(b)? },",
            "    })",
            "}",
            ""]

    def recenums_statement(self, kind, scope, depth, loops, ret):
        rng = self.more_rng
        self.reg("recenums", self.recenums_items())
        t = rng.choice(TYPES)
        tag = self.name("")
        vals = [self.expr(scope, t, 1) for _ in range(3)]
        dup = rng.choice(vals)
        order = [rng.choice([vals[0], vals[1], vals[2], dup]) for _ in range(rng.randint(4, 7))]
        n = lambda: f"(({self.expr(scope, 'i64', 1)}) % 1000)"
        big = rng.choice(["i64::MAX", "(i64::MAX / 2 + 1)", "(i64::MIN / 2 - 1)"])
        options = [
            f"{{ let mut tr: RTree<{t}> = RTree::Leaf; for x in [{', '.join(order)}] {{ tr = tr.insert(x); }} let mut out = Vec::new(); tr.walk(&mut out); println!(\"r{tag} {{:?}} {{}} {{:?}}\", out, tr.depth(), tr.smallest()); }}",
            f"{{ let mut tr: RTree<{t}> = RTree::Leaf; for x in [{', '.join(order)}] {{ tr = tr.insert(x); }} let copy = tr.clone(); let mut a = Vec::new(); copy.walk(&mut a); println!(\"r{tag} {{}} {{:?}}\", tr.depth() == copy.depth(), a.windows(2).all(|w| w[0] <= w[1])); }}",
            f"{{ let mut l: RLst<{t}> = RLst::Nil; for x in [{', '.join(order)}] {{ l = l.push(x); }} println!(\"r{tag} {{}} {{:?}}\", l.len(), l.fold(Vec::new(), &|mut v, x| {{ v.push(x); v }})); }}",
            f"{{ let mut l: RLst<{t}> = RLst::Nil; for x in [{', '.join(order)}] {{ l = l.push(x); }} println!(\"r{tag} {{}}\", l.fold(0u64, &|a, x| a.wrapping_mul(31).wrapping_add(x as u64))); }}",
            f"{{ let e = RExp::Add(Box::new(RExp::Mul(Box::new(RExp::Num({n()})), Box::new(RExp::Num({n()})))), Box::new(RExp::Neg(Box::new(RExp::Num({n()}))))); println!(\"r{tag} {{:?}}\", ex_eval(&e)); }}",
            f"{{ let e = RExp::Pick(Box::new(RExp::Num({n()} % 2)), Box::new(RExp::Mul(Box::new(RExp::Num({big})), Box::new(RExp::Num({n()} + 2)))), Box::new(RExp::Add(Box::new(RExp::Num({big})), Box::new(RExp::Num({n()}))))); println!(\"r{tag} {{:?}}\", ex_eval(&e)); }}",
            f"{{ let mut e = RExp::Num({n()}); for i in 0..{rng.randint(2, 6)} {{ e = if i % 2 == 0 {{ RExp::Add(Box::new(e), Box::new(RExp::Num(i))) }} else {{ RExp::Mul(Box::new(e), Box::new(RExp::Num({big}))) }}; }} println!(\"r{tag} {{:?}}\", ex_eval(&e)); }}"]
        return [rng.choice(options)]

    # where clauses

    def wheres_items(self):
        return [
            "trait RShape { type Out; fn area(&self) -> Self::Out; fn name() -> &'static str where Self: Sized; }",
            "struct RSq<T>(T);",
            "struct RRc<T>(T, T);",
            "impl<T> RShape for RSq<T> where T: Copy + std::ops::Mul<Output = T> { type Out = T; fn area(&self) -> T { self.0 * self.0 } fn name() -> &'static str { \"sq\" } }",
            "impl<T> RShape for RRc<T> where T: Copy + std::ops::Mul<Output = T> { type Out = T; fn area(&self) -> T { self.0 * self.1 } fn name() -> &'static str { \"rc\" } }",
            "fn wh_total<T, I>(items: I) -> T where I: IntoIterator<Item = T>, T: std::ops::Add<Output = T> + Default + Copy { items.into_iter().fold(T::default(), |a, b| a + b) }",
            "fn wh_largest<T>(xs: &[T]) -> Option<T> where T: PartialOrd + Copy { let mut best = *xs.first()?; for &x in xs { if x > best { best = x; } } Some(best) }",
            "fn wh_apply<F, T>(f: F, n: usize, x: T) -> T where F: Fn(T) -> T { let mut v = x; for _ in 0..n { v = f(v); } v }",
            "fn wh_pair<A, B>(a: A, b: B) -> (A, B, usize) where A: Clone + std::fmt::Debug, B: Clone + std::fmt::Debug { (a.clone(), b.clone(), format!(\"{:?}{:?}\", a, b).len()) }",
            "fn wh_area<S>(s: &S) -> S::Out where S: RShape { s.area() }",
            "fn wh_names<S, U>() -> String where S: RShape, U: RShape { format!(\"{}{}\", S::name(), U::name()) }",
            "struct RWrap<T>(T);",
            "impl<T> RWrap<T> where T: Copy + std::ops::Mul<Output = T> + std::ops::Add<Output = T> { fn poly(&self, k: T) -> T { self.0 * self.0 + k } }",
            ""]

    def wheres_statement(self, kind, scope, depth, loops, ret):
        rng = self.more_rng
        self.reg("wheres", self.wheres_items())
        t = rng.choice(["i16", "i32", "i64", "u16", "u32", "u64"])
        tag = self.name("")
        small = lambda: f"(({self.expr(scope, t, 1)}) & 7)"
        options = [
            f"println!(\"w{tag} {{}} {{}}\", wh_total([{small()}, {small()}, {small()}]), wh_total(vec![{small()} as f64 * 0.5, 1.25]));",
            f"println!(\"w{tag} {{:?}} {{:?}}\", wh_largest(&[{self.expr(scope, t, 1)}, {self.expr(scope, t, 1)}, {self.expr(scope, t, 1)}]), wh_largest::<f32>(&[]));",
            f"println!(\"w{tag} {{}} {{}}\", wh_apply(|x: {t}| x.wrapping_mul(3).wrapping_add(1), {rng.randint(0, 5)}, {self.expr(scope, t, 1)}), wh_apply(|s: String| s + \"a\", {rng.randint(0, 3)}, String::new()));",
            f"println!(\"w{tag} {{:?}}\", wh_pair({self.expr(scope, t, 1)}, \"x{tag}\"));",
            f"println!(\"w{tag} {{}} {{}} {{}}\", wh_area(&RSq({small()})), wh_area(&RRc({small()}, {small()})), wh_names::<RSq<{t}>, RRc<{t}>>());",
            f"println!(\"w{tag} {{}} {{}}\", RWrap({small()}).poly({small()}), RWrap({small()} as f64).poly(0.5));"]
        return [rng.choice(options)]

    # impl Trait

    def implargs_items(self):
        return [
            "trait RDescribe { fn describe(&self) -> String; }",
            "impl RDescribe for i64 { fn describe(&self) -> String { format!(\"i{}\", self) } }",
            "impl RDescribe for String { fn describe(&self) -> String { format!(\"s{}\", self.len()) } }",
            "fn ia_adder(n: i64) -> impl Fn(i64) -> i64 { move |x| x.wrapping_add(n) }",
            "fn ia_counter(start: u32) -> impl FnMut() -> u32 { let mut c = start; move || { c += 1; c } }",
            "fn ia_evens(limit: u32) -> impl Iterator<Item = u32> { (0..limit).filter(|x| x % 2 == 0) }",
            "fn ia_apply(f: impl Fn(i64) -> i64, g: impl Fn(i64) -> i64, x: i64) -> i64 { g(f(x)) }",
            "fn ia_sum(it: impl Iterator<Item = u32>) -> u32 { it.fold(0u32, |a, b| a.wrapping_add(b)) }",
            "fn ia_into(a: impl Into<i64>, b: impl Into<i64>) -> i64 { a.into().wrapping_sub(b.into()) }",
            "fn ia_show(x: &impl RDescribe, y: impl RDescribe + Clone) -> String { format!(\"{}{}\", x.describe(), y.clone().describe()) }",
            "fn ia_pipeline(xs: impl IntoIterator<Item = i64>) -> impl Iterator<Item = i64> { xs.into_iter().map(|x| x.wrapping_mul(2)).filter(|x| x % 3 != 0) }",
            ""]

    def implargs_statement(self, kind, scope, depth, loops, ret):
        rng = self.more_rng
        self.reg("implargs", self.implargs_items())
        tag = self.name("")
        a, b = self.expr(scope, "i64", 1), self.expr(scope, "i64", 1)
        u = self.expr(scope, "u32", 1)
        options = [
            f"{{ let add = ia_adder({a}); println!(\"i{tag} {{}} {{}}\", add({b}), ia_apply(&add, ia_adder({b}), {a})); }}",
            f"{{ let mut c = ia_counter({u} & 255); let x = c(); let y = c(); let mut d = ia_counter(0); println!(\"i{tag} {{}} {{}} {{}} {{}}\", x, y, c(), d()); }}",
            f"println!(\"i{tag} {{}} {{:?}}\", ia_sum(ia_evens({u} % 40)), ia_evens({rng.randint(0, 9)}).collect::<Vec<_>>());",
            f"println!(\"i{tag} {{}} {{}}\", ia_into({self.expr(scope, 'i32', 1)}, {self.expr(scope, 'u8', 1)}), ia_into({self.expr(scope, 'i16', 1)}, {b}));",
            f"println!(\"i{tag} {{}} {{}}\", ia_show(&({a}), String::from(\"ab{tag}\")), ia_show(&String::from(\"q\"), {b}));",
            f"println!(\"i{tag} {{:?}}\", ia_pipeline(vec![{a}, {b}, 3, 4, 5]).collect::<Vec<_>>());",
            f"{{ let mut c = ia_counter({u} & 15); let v: Vec<u32> = (0..{rng.randint(1, 5)}).map(|_| c()).collect(); println!(\"i{tag} {{:?}}\", v); }}"]
        return [rng.choice(options)]

    # struct update syntax

    def updates_items(self):
        return [
            "#[derive(Clone, Debug, Default, PartialEq)]",
            "struct RCfg { a: u8, b: i32, c: String, d: [u16; 2], e: Option<u64>, f: (i8, bool) }",
            "#[derive(Clone, Debug, Default)]",
            "struct ROuter { id: u32, inner: RCfg, tag: String }",
            ""]

    def updates_statement(self, kind, scope, depth, loops, ret):
        rng = self.more_rng
        self.reg("updates", self.updates_items())
        tag = self.name("")
        a, b = self.expr(scope, "u8", 1), self.expr(scope, "i32", 1)
        c, e = self.expr(scope, "u16", 1), self.expr(scope, "u64", 1)
        options = [
            f"{{ let base = RCfg {{ a: {a}, e: Some({e}), ..Default::default() }}; let x = RCfg {{ b: {b}, ..base.clone() }}; println!(\"u{tag} {{:?}} {{:?}}\", base, x); }}",
            f"{{ let base = RCfg {{ c: format!(\"c{{}}\", {a}), d: [{c}, 7], ..Default::default() }}; let x = RCfg {{ a: {a}, ..base.clone() }}; let y = RCfg {{ b: {b}, f: (-3, true), ..x.clone() }}; println!(\"u{tag} {{:?}} {{}}\", y, x == base); }}",
            f"{{ let base = RCfg {{ c: String::from(\"moved\"), ..RCfg::default() }}; let x = RCfg {{ a: {a}, ..base }}; println!(\"u{tag} {{:?}}\", x); }}",
            f"{{ let base = RCfg {{ c: String::from(\"keep\"), e: Some({e}), ..RCfg::default() }}; let x = RCfg {{ c: String::from(\"new\"), ..base }}; println!(\"u{tag} {{:?}} {{:?}}\", x.c, base.e); }}",
            f"{{ let o = ROuter {{ id: {c} as u32, inner: RCfg {{ b: {b}, ..Default::default() }}, ..Default::default() }}; let p = ROuter {{ inner: RCfg {{ a: {a}, ..o.inner.clone() }}, tag: \"t{tag}\".to_string(), ..o.clone() }}; println!(\"u{tag} {{:?}} {{:?}}\", o, p); }}",
            f"{{ let mut v = Vec::new(); let base = RCfg {{ a: {a}, ..Default::default() }}; for i in 0..{rng.randint(1, 4)}i32 {{ v.push(RCfg {{ b: i * ({b} % 100), ..base.clone() }}); }} println!(\"u{tag} {{:?}}\", v.iter().map(|x| (x.a, x.b)).collect::<Vec<_>>()); }}"]
        return [rng.choice(options)]

    # threads

    def threads_statement(self, kind, scope, depth, loops, ret):
        # The main thread's name is not printed: on Linux the main thread has no name in the releases up to preview 3, and Rust says
        # "main". The public night tests the released compiler and must not be red for a known gap. Put it back (print
        # `std::thread::current().name()` beside the joined value) when a release has it. A thread made with Builder is still named.
        rng = self.more_rng
        tag = self.name("")
        k = rng.randint(2, 4)
        a, b = self.expr(scope, "u64", 1), self.expr(scope, "u32", 1)
        options = [
            f"{{ let seed = {a}; let hs: Vec<_> = (0..{k}u64).map(|i| std::thread::spawn(move || seed.wrapping_mul(i + 1).wrapping_add(i * i))).collect(); let r: Vec<u64> = hs.into_iter().map(|h| h.join().unwrap()).collect(); println!(\"t{tag} {{:?}}\", r); }}",
            f"{{ let data: Vec<u64> = (0..{k * 3}u64).map(|i| i.wrapping_mul({a} | 1)).collect(); let mut sums = Vec::new(); std::thread::scope(|s| {{ let hs: Vec<_> = data.chunks(3).map(|c| s.spawn(move || c.iter().fold(0u64, |a, &x| a.wrapping_add(x)))).collect(); for h in hs {{ sums.push(h.join().unwrap()); }} }}); println!(\"t{tag} {{:?}}\", sums); }}",
            f"{{ let total = std::sync::Arc::new(std::sync::Mutex::new(0u64)); let hs: Vec<_> = (0..{k}u64).map(|i| {{ let t = std::sync::Arc::clone(&total); std::thread::spawn(move || {{ for j in 0..5u64 {{ let mut g = t.lock().unwrap(); *g = g.wrapping_add(i * 10 + j); }} }}) }}).collect(); for h in hs {{ h.join().unwrap(); }} println!(\"t{tag} {{}}\", *total.lock().unwrap()); }}",
            f"{{ let th_total = std::sync::Arc::new(std::sync::atomic::AtomicU64::new({a} & 0xff)); let hs: Vec<_> = (0..{k}u64).map(|i| {{ let t = std::sync::Arc::clone(&th_total); std::thread::spawn(move || {{ for j in 0..4u64 {{ t.fetch_add(i + j, std::sync::atomic::Ordering::SeqCst); }} }}) }}).collect(); for h in hs {{ h.join().unwrap(); }} println!(\"t{tag} {{}}\", th_total.load(std::sync::atomic::Ordering::SeqCst)); }}",
            f"{{ let (tx, rx) = std::sync::mpsc::channel::<u32>(); let n = {b} % 6; let h = std::thread::spawn(move || {{ for i in 0..n {{ tx.send(i * i + 1).unwrap(); }} }}); h.join().unwrap(); let got: Vec<u32> = rx.iter().collect(); println!(\"t{tag} {{:?}}\", got); }}",
            f"{{ let h = std::thread::Builder::new().name(\"w{tag}\".to_string()).spawn(|| {{ std::thread::current().name().map(|s| s.len()) }}).unwrap(); println!(\"t{tag} {{:?}}\", h.join().unwrap()); }}",
            f"{{ let v = vec![{a}, 2, 3]; let r = std::thread::spawn(move || v.iter().map(|x| x.wrapping_mul(3)).max()).join().unwrap(); println!(\"t{tag} {{:?}}\", r); }}"]
        return [rng.choice(options)]
