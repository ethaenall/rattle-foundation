# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `traits` and `dyn` of generate.py: generics, associated types and consts, default methods, operators, derives,
trait objects, `Box`, `Rc` and `RefCell`. Each statement uses a template whose types are drawn from the seed; the template's
items are declared once."""


class Traits:
    def trait_items(self, k, t, u):
        """Items of one `Acc` family: a trait with an associated type and const and default methods, three impls."""
        return [
            f"trait Acc{k} {{", f"    type Item: Copy + std::fmt::Debug;", f"    const BASE: u32;", f"    fn get(&self) -> Self::Item;",
            f"    fn put(&mut self, x: Self::Item);",
            f"    fn bump(&mut self, n: u32) -> u32 {{ let mut i = 0; while i < n {{ i += 1; }} Self::BASE + n }}",
            f"    fn show(&self) -> String {{ format!(\"{{:?}}\", self.get()) }}", "}",
            f"#[derive(Clone, Copy, Debug, PartialEq, PartialOrd, Default)]", f"struct P{k} {{ v: {t} }}",
            f"#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Default)]", f"struct Q{k}({u}, {t});",
            f"impl Acc{k} for P{k} {{ type Item = {t}; const BASE: u32 = 10; fn get(&self) -> {t} {{ self.v }}",
            f"    fn put(&mut self, x: {t}) {{ self.v = x.wrapping_add(self.v); }} }}",
            f"impl Acc{k} for Q{k} {{ type Item = {u}; const BASE: u32 = 200; fn get(&self) -> {u} {{ self.0 }}",
            f"    fn put(&mut self, x: {u}) {{ self.0 = x; self.1 = self.1.wrapping_add(1); }}",
            f"    fn bump(&mut self, n: u32) -> u32 {{ self.1 = self.1.wrapping_add(n as {t}); Self::BASE * 2 + n }} }}",
            f"impl Acc{k} for {t} {{ type Item = {t}; const BASE: u32 = 7; fn get(&self) -> {t} {{ *self }}",
            f"    fn put(&mut self, x: {t}) {{ *self = x ^ *self; }} }}",
            f"fn run{k}<A: Acc{k}>(a: &mut A, x: A::Item, n: u32) -> (u32, String) {{ a.put(x); let b = a.bump(n); (b, a.show()) }}",
            f"fn twice{k}<A: Acc{k} + Clone>(a: &A, x: A::Item) -> String {{ let mut c = a.clone(); c.put(x); c.put(x); format!(\"{{}}/{{}}\", a.show(), c.show()) }}",
            f"fn big{k}<T: PartialOrd + Copy>(xs: &[T]) -> Option<T> {{ let mut it = xs.iter(); let mut m = *it.next()?; for &x in it {{ if x > m {{ m = x; }} }} Some(m) }}",
            f"fn total{k}<T: Copy + Into<i128>>(xs: &[T]) -> i128 {{ xs.iter().map(|&x| x.into()).sum() }}",
            f"struct Pair{k}<T> {{ a: T, b: T }}",
            f"impl<T: Copy + PartialOrd + std::fmt::Debug> Pair{k}<T> {{ fn larger(&self) -> T {{ if self.a > self.b {{ self.a }} else {{ self.b }} }} "
            f"fn swap(self) -> Pair{k}<T> {{ Pair{k} {{ a: self.b, b: self.a }} }} fn show(&self) -> String {{ format!(\"{{:?}}<>{{:?}}\", self.a, self.b) }} }}",
            f"impl std::ops::Add for P{k} {{ type Output = P{k}; fn add(self, o: P{k}) -> P{k} {{ P{k} {{ v: self.v.wrapping_add(o.v) }} }} }}",
            f"impl std::ops::Neg for P{k} {{ type Output = P{k}; fn neg(self) -> P{k} {{ P{k} {{ v: self.v.wrapping_neg() }} }} }}",
            f"impl std::ops::AddAssign<{t}> for P{k} {{ fn add_assign(&mut self, o: {t}) {{ self.v = self.v.wrapping_mul(3).wrapping_add(o); }} }}",
            f"impl std::ops::Index<usize> for Q{k} {{ type Output = {u}; fn index(&self, i: usize) -> &{u} {{ &self.0 }} }}",
            f"impl From<{t}> for P{k} {{ fn from(v: {t}) -> P{k} {{ P{k} {{ v }} }} }}",
            f"struct Count{k} {{ n: {t}, step: {t} }}",
            f"impl Iterator for Count{k} {{ type Item = {t}; fn next(&mut self) -> Option<{t}> {{ if self.n == {t}::MAX {{ None }} else {{ let r = self.n; self.n = self.n.saturating_add(self.step); Some(r) }} }} }}",
            ""]

    def traits_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        t, u = self.ty(), self.ty()
        k = self.trait_family(t, u)
        t, u = self.families[k]
        a, b, n = self.expr(scope, t, 2), self.expr(scope, u, 2), rng.randint(0, 5)
        tag = self.name("")
        target = rng.choice(mutable) if mutable else None
        found = [c for c in self.collections(scope) if c[1] == t]
        if kind == "gtrait":
            options = [f"let mut p = P{k} {{ v: {a} }}; let (x, s) = run{k}(&mut p, {self.expr(scope, t, 1)}, {n}); println!(\"g{tag} {{}} {{}} {{:?}}\", x, s, p);",
                       f"let mut q = Q{k}({b}, {a}); let (x, s) = run{k}(&mut q, {b}, {n}); println!(\"g{tag} {{}} {{}} {{:?}} {{}}\", x, s, q, q[0]);",
                       f"let mut w: {t} = {a}; let (x, s) = run{k}(&mut w, {a}, {n}); println!(\"g{tag} {{}} {{}} {{}}\", x, s, w);",
                       f"println!(\"g{tag} {{}}\", twice{k}(&P{k} {{ v: {a} }}, {self.expr(scope, t, 1)}));",
                       f"println!(\"g{tag} {{}}\", twice{k}(&Q{k}({b}, {a}), {b}));",
                       f"println!(\"g{tag} {{}} {{}}\", <P{k} as Acc{k}>::BASE, <{t} as Acc{k}>::BASE + Q{k}::BASE);"]
            if found:
                name = rng.choice(found)[0]
                options += [f"println!(\"g{tag} {{:?}}\", big{k}(&{name}[..]));"]
                if t not in ("u128", "usize", "isize"):
                    options += [f"println!(\"g{tag} {{}}\", total{k}(&{name}[..]));"]
            options += [f"let p = Pair{k} {{ a: {a}, b: {self.expr(scope, t, 1)} }}; println!(\"g{tag} {{}} {{}}\", p.larger(), p.swap().show());",
                        f"let p = Pair{k} {{ a: {b}, b: {b} }}; println!(\"g{tag} {{}}\", p.larger());",
                        f"let p = Pair{k} {{ a: {self.string_literal()}, b: {self.string_literal()} }}; println!(\"g{tag} {{}} {{}}\", p.larger(), p.show());"]
            return [rng.choice(options)]
        if kind == "gops":
            options = [f"let mut p = P{k}::from({a}) + P{k} {{ v: {self.expr(scope, t, 1)} }}; p += {a}; let m = -p; println!(\"o{tag} {{:?}} {{:?}} {{}}\", p, m, p == m);",
                       f"let x = P{k}::from({a}); let y = P{k}::from({self.expr(scope, t, 1)}); println!(\"o{tag} {{:?}} {{:?}} {{}}\", x.partial_cmp(&y), y.partial_cmp(&x), x < y);",
                       f"let x = Q{k}({b}, {a}); let y = Q{k}({self.expr(scope, u, 1)}, {self.expr(scope, t, 1)}); println!(\"o{tag} {{:?}} {{:?}} {{:?}}\", x.cmp(&y), std::cmp::max(&x, &y), x == y);",
                       f"let mut v = vec![Q{k}({b}, {a}), Q{k}({self.expr(scope, u, 1)}, {a}), Q{k}::default(), Q{k}({b}, {self.expr(scope, t, 1)})]; v.sort(); println!(\"o{tag} {{:?}}\", v);",
                       f"let mut v = vec![Q{k}({b}, {a}), Q{k}({b}, {self.expr(scope, t, 1)}), Q{k}::default()]; v.sort_by(|x, y| y.cmp(x)); v.dedup(); println!(\"o{tag} {{:?}} {{:?}}\", v, v.iter().max());",
                       f"let c = Count{k} {{ n: {a}, step: {self.literal(t)} }}; println!(\"o{tag} {{:?}}\", c.take({n}).map(|x| x.wrapping_add(1)).collect::<Vec<_>>());",
                       f"let c = Count{k} {{ n: {a}, step: 1 }}; println!(\"o{tag} {{}}\", c.take({n}).count());",
                       f"let mut hs = std::collections::HashSet::new(); hs.insert(Q{k}({b}, {a})); hs.insert(Q{k}({b}, {a})); println!(\"o{tag} {{}}\", hs.len());"]
            if target:
                text, w = target
                options += [f"{text} = (P{k}::from({a}) + P{k}::from({a})).v as {w};"]
            return [rng.choice(options)]
        return []

    def trait_family(self, t, u):
        """The number of a family of traits and types for a statement: one that is declared already, or a new one."""
        if self.families and (len(self.families) >= 3 or self.chance(0.5)):
            return self.rng.choice(list(self.families))
        key = len(self.families)
        self.families[key] = (t, u)
        self.reg(f"traits{key}", self.trait_items(key, t, u))
        return key

    # dyn, Box, Rc, RefCell

    def dyn_items(self):
        return [
            "trait Animal { fn name(&self) -> String; fn weight(&self) -> u32; fn speak(&self, n: u32) -> u32 { self.weight() + n } }",
            "trait Pet: Animal { fn tag(&self) -> u8; fn both(&self) -> u32 { self.speak(self.tag() as u32) * 2 } }",
            "struct Dog(u8);", "struct Cat { w: u16, lives: u8 }", "struct Fish;",
            "impl Animal for Dog { fn name(&self) -> String { format!(\"dog{}\", self.0) } fn weight(&self) -> u32 { self.0 as u32 * 3 } }",
            "impl Animal for Cat { fn name(&self) -> String { String::from(\"cat\") } fn weight(&self) -> u32 { self.w as u32 }"
            " fn speak(&self, n: u32) -> u32 { self.lives as u32 * n } }",
            "impl Animal for Fish { fn name(&self) -> String { \"fish\".to_string() } fn weight(&self) -> u32 { 1 } }",
            "impl Pet for Dog { fn tag(&self) -> u8 { self.0 } }", "impl Pet for Cat { fn tag(&self) -> u8 { self.lives } fn both(&self) -> u32 { 77 } }",
            "fn total(zoo: &[Box<dyn Animal>], n: u32) -> u32 { zoo.iter().map(|a| a.speak(n)).fold(0u32, |a, b| a.wrapping_add(b)) }",
            "fn heaviest<'a>(zoo: &'a [Box<dyn Animal>]) -> &'a dyn Animal { zoo.iter().max_by_key(|a| a.weight()).unwrap().as_ref() }",
            "fn describe(p: &dyn Pet) -> String { format!(\"{}:{}:{}\", p.name(), p.tag(), p.both()) }",
            "fn make(k: u8) -> Box<dyn Animal> { match k % 3 { 0 => Box::new(Dog(k)), 1 => Box::new(Cat { w: k as u16 * 11, lives: 9 }), _ => Box::new(Fish) } }",
            "use std::cell::RefCell; use std::rc::{Rc, Weak};",
            "struct Node { val: u32, kids: Vec<Rc<RefCell<Node>>>, parent: Option<Weak<RefCell<Node>>> }",
            "fn tree_sum(n: &Rc<RefCell<Node>>) -> u32 { let b = n.borrow(); b.val.wrapping_add(b.kids.iter().map(|k| tree_sum(k)).fold(0u32, |a, x| a.wrapping_add(x))) }",
            "fn depth(n: &Rc<RefCell<Node>>) -> u32 { let p = n.borrow().parent.as_ref().and_then(|w| w.upgrade()); match p { Some(p) => 1 + depth(&p), None => 0 } }",
            ""]

    def dyn_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        self.reg("dyn", self.dyn_items())
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        tag = self.name("")
        n = self.expr(scope, "u32", 1)
        small = lambda: f"(({self.expr(scope, 'u8', 1)}) % 40)"
        if kind == "dbox":
            options = [f"let zoo: Vec<Box<dyn Animal>> = vec![make({small()}), make({small()}), Box::new(Dog({small()})), make({small()})]; "
                       f"println!(\"d{tag} {{}} {{}} {{}}\", total(&zoo, {n} % 100), heaviest(&zoo).name(), zoo.iter().map(|a| a.name()).collect::<Vec<_>>().join(\",\"));",
                       f"let d = Dog({small()}); let c = Cat {{ w: ({self.expr(scope, 'u16', 1)}) % 500, lives: {small()} }}; println!(\"d{tag} {{}} {{}} {{}}\", describe(&d), describe(&c), d.speak({n} % 50));",
                       f"let mut zoo: Vec<Box<dyn Animal>> = Vec::new(); for i in 0..{rng.randint(1, 6)}u8 {{ zoo.push(make(i.wrapping_mul({small()}))); }} "
                       f"zoo.sort_by_key(|a| a.weight()); println!(\"d{tag} {{:?}}\", zoo.iter().map(|a| (a.name(), a.weight())).collect::<Vec<_>>());",
                       f"let a: Box<dyn Animal> = make({small()}); let r: &dyn Animal = &*a; let b: Box<dyn Animal> = Box::new(Cat {{ w: 3, lives: 2 }}); "
                       f"println!(\"d{tag} {{}} {{}} {{}}\", r.speak(2), b.speak(5), std::mem::size_of::<Box<dyn Animal>>());"]
            if mutable:
                text, t = rng.choice(mutable)
                options.append(f"{text} = (make({small()}).speak({n} % 100)) as {t};")
            return [rng.choice(options)]
        if kind == "drc":
            a, b = f"{self.expr(scope, 'u32', 1)}", f"{self.expr(scope, 'u32', 1)}"
            options = [
                f"let root = Rc::new(RefCell::new(Node {{ val: {a}, kids: vec![], parent: None }})); for i in 0..{rng.randint(1, 4)}u32 {{ "
                f"let kid = Rc::new(RefCell::new(Node {{ val: i.wrapping_mul({b}), kids: vec![], parent: Some(Rc::downgrade(&root)) }})); "
                f"if i % 2 == 0 {{ let g = Rc::new(RefCell::new(Node {{ val: i + 100, kids: vec![], parent: Some(Rc::downgrade(&kid)) }})); kid.borrow_mut().kids.push(g); }} "
                f"root.borrow_mut().kids.push(kid); }} println!(\"r{tag} {{}} {{}} {{}} {{}}\", tree_sum(&root), Rc::strong_count(&root), Rc::weak_count(&root), "
                f"depth(&root.borrow().kids[0].borrow().kids.get(0).cloned().unwrap_or_else(|| root.borrow().kids[0].clone())));",
                f"let shared = Rc::new(RefCell::new(vec![{a}, {b}])); let s2 = Rc::clone(&shared); {{ let s3 = shared.clone(); s3.borrow_mut().push(7); "
                f"println!(\"r{tag} {{}}\", Rc::strong_count(&shared)); }} s2.borrow_mut()[0] = {b}; println!(\"r{tag} {{:?}} {{}}\", shared.borrow(), Rc::strong_count(&s2));",
                f"let w: Weak<RefCell<u32>>; {{ let strong = Rc::new(RefCell::new({a})); w = Rc::downgrade(&strong); println!(\"r{tag} {{:?}}\", w.upgrade().map(|r| *r.borrow())); }} "
                f"println!(\"r{tag} {{:?}} {{}}\", w.upgrade().map(|r| *r.borrow()), w.strong_count());",
                f"let c = std::cell::Cell::new({a}); let d = &c; d.set(d.get().wrapping_add({b})); let old = c.replace(5); println!(\"r{tag} {{}} {{}} {{}}\", old, c.get(), c.take());",
                f"let r = RefCell::new(String::from(\"x\")); {{ let mut m = r.borrow_mut(); m.push_str(\"yz\"); }} let n = r.borrow().len(); println!(\"r{tag} {{}} {{:?}} {{}}\", n, r.try_borrow_mut().is_ok(), r.take());",
                f"let rc = Rc::new({a}); let rc2 = rc.clone(); println!(\"r{tag} {{}} {{}} {{}}\", Rc::ptr_eq(&rc, &rc2), Rc::strong_count(&rc), Rc::try_unwrap(rc).is_err());",
                f"let mut rc = Rc::new({a}); {{ let m = Rc::make_mut(&mut rc); *m = m.wrapping_add(1); }} let rc2 = rc.clone(); {{ let m = Rc::make_mut(&mut rc); *m = m.wrapping_add(10); }} println!(\"r{tag} {{}} {{}}\", rc, rc2);"]
            return [f"{{ {rng.choice(options)} }}"]
        return []
