# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `unsafe` and `layout` of generate.py: raw pointers, `ptr::copy`, unaligned access, `Vec::set_len`, the allocator,
`transmute`, and the size, alignment and field offsets of `repr(C)` types."""

PRIMS = ["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "u128", "i128", "usize", "isize", "f32", "f64", "bool", "char"]


class Unsafe:
    def unsafe_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        tag = self.name("")
        mutable = [(text, t) for text, t, may in scope.scalars if may and not text.startswith("(")]
        found = self.collections(scope)
        arrays = [(n, t, length) for n, t, length in scope.arrays]
        options = []
        if mutable:
            text, t = rng.choice(mutable)
            v = self.expr(scope, t, 2)
            options += [
                f"let value = {v}; let p = &mut {text} as *mut {t}; unsafe {{ let old = p.read(); p.write(old.wrapping_add(value)); *p ^= value; println!(\"u{tag} {{}}\", *p); }}",
                f"let value = {v}; let p = std::ptr::addr_of_mut!({text}); unsafe {{ std::ptr::write(p, value); let q = p as *const {t}; println!(\"u{tag} {{}} {{}}\", *q, (p as usize) % std::mem::align_of::<{t}>()); }}",
                f"let value = {v}; let b = &value as *const {t} as *const u8; let mut sum = 0u32; for i in 0..std::mem::size_of::<{t}>() {{ sum = sum.wrapping_mul(31).wrapping_add(unsafe {{ *b.add(i) }} as u32); }} println!(\"u{tag} {{}}\", sum);",
                f"let value = {v}; let mut buf = [0u8; 24]; let at = {self.index(scope, 8, 1)} + 1; unsafe {{ (buf.as_mut_ptr().add(at) as *mut {t}).write_unaligned(value); let back = (buf.as_ptr().add(at) as *const {t}).read_unaligned(); {text} = back; }} println!(\"u{tag} {{:?}}\", &buf[..16]);",
                f"let value = {v}; let bx = Box::new(value); let raw = Box::into_raw(bx); unsafe {{ *raw = (*raw).wrapping_add(value); let bx = Box::from_raw(raw); {text} = *bx; }}",
                f"let value = {v}; unsafe {{ let layout = std::alloc::Layout::array::<{t}>(5).unwrap(); let p = std::alloc::alloc(layout) as *mut {t}; for i in 0..5 {{ p.add(i).write(value.wrapping_add(i as {t})); }} "
                f"{text} = (0..5).fold(value, |a, i| a.wrapping_mul(3).wrapping_add(*p.add(i))); println!(\"u{tag} {{}} {{}}\", layout.size(), layout.align()); std::alloc::dealloc(p as *mut u8, layout); }}",
                f"let value = {v}; let mut m = std::mem::MaybeUninit::<[{t}; 3]>::uninit(); unsafe {{ let p = m.as_mut_ptr() as *mut {t}; p.write(value); p.add(1).write(value.wrapping_add(1)); p.add(2).write(value.wrapping_sub(1)); let a = m.assume_init(); {text} = a[0] ^ a[1] ^ a[2]; println!(\"u{tag} {{:?}}\", a); }}",
                f"let value = {v}; let z: {t} = unsafe {{ std::mem::zeroed() }}; let nn = std::ptr::NonNull::from(&mut {text}); unsafe {{ *nn.as_ptr() = value.wrapping_add(z); }}",
                f"let value = {v}; let md = std::mem::ManuallyDrop::new(value); println!(\"u{tag} {{}}\", *md);"]
        for name, t, is_array in [rng.choice(found)] if found else []:
            n = f"{name}.len()"
            a, b, c = (self.index(scope, 12, 1) for _ in range(3))
            v = self.expr(scope, t, 2)
            guard = f"if {n} > 0"
            options += [
                f"{guard} {{ let value = {v}; let n = {n}; let p = {name}.as_mut_ptr(); unsafe {{ *p.add({a} % n) = value; p.add({b} % n).swap(p.add({c} % n)); }} }}",
                f"{guard} {{ let n = {n}; let s = {a} % n; let d = {b} % n; let k = ({c} % n).min(n - s.max(d)); let p = {name}.as_mut_ptr(); unsafe {{ std::ptr::copy(p.add(s), p.add(d), k); }} }}",
                f"{guard} {{ let n = {n}; let k = {a} % (n + 1); let p = {name}.as_mut_ptr(); let byte = ({b}) as u8; unsafe {{ std::ptr::write_bytes(p, byte, k); }} }}",
                f"{guard} {{ let n = {n}; let lo = {a} % n; let k = {b} % (n - lo + 1); let s = unsafe {{ std::slice::from_raw_parts_mut({name}.as_mut_ptr().add(lo), k) }}; s.reverse(); println!(\"u{tag} {{:?}}\", s); }}",
                f"{guard} {{ let n = {n}; let p = {name}.as_ptr(); let at = {a} % n; let q = unsafe {{ p.add(at) }}; println!(\"u{tag} {{}} {{}} {{}}\", unsafe {{ q.offset_from(p) }}, std::ptr::eq(p, q), unsafe {{ *q.sub(at % 2) == *p.add(at - at % 2) }}); }}",
                f"{guard} {{ let n = {n}; let s: &[{t}] = &{name}[..]; let p = s.as_ptr(); let mut acc = {self.literal(t)}; for i in 0..n {{ acc = acc.wrapping_add(unsafe {{ p.add(i).read() }}); }} println!(\"u{tag} {{}}\", acc); }}"]
            if not is_array:
                options += [f"{{ let mut v: Vec<{t}> = Vec::with_capacity({rng.randint(1, 6)}); let k = ({a} % 6 + 1).min(v.capacity()); unsafe {{ for i in 0..k {{ v.as_mut_ptr().add(i).write({v}.wrapping_add(i as {t})); }} v.set_len(k); }} println!(\"u{tag} {{:?}}\", v); }}"]
            break
        if not options:
            return []
        return [rng.choice(options)]

    # layout

    def layout_items(self):
        rng = self.rng
        lines = []
        for k in range(rng.randint(1, 2)):
            fields = [(f"f{i}", rng.choice(PRIMS[:14] + ["bool", "char"] + [f"[u8; {rng.randint(1, 5)}]", f"[u16; {rng.randint(1, 3)}]"])) for i in range(rng.randint(2, 6))]
            self.layouts.append((f"C{k}", fields))
            lines += ["#[repr(C)]", "#[derive(Clone, Copy, Debug, PartialEq)]", f"struct C{k} {{ " + ", ".join(f"{n}: {t}" for n, t in fields) + " }"]
        for k in range(rng.randint(1, 2)):
            rep = rng.choice(["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "usize", "isize"])
            low = -100 if rep[0] == "i" else 0
            ds = sorted(rng.sample(range(low, 120), 4))
            variants = [f"V{i} = {d}" if i < 3 or self.chance(0.5) else f"V{i}" for i, d in enumerate(ds)]
            self.reprs.append((f"R{k}", rep, [f"V{i}" for i in range(4)]))
            lines += [f"#[repr({rep})]", "#[derive(Clone, Copy, Debug, PartialEq)]", f"enum R{k} {{ " + ", ".join(variants) + " }"]
        lines += ["#[repr(transparent)]", "#[derive(Clone, Copy, Debug)]", "struct Tr(u32);", ""]
        return lines

    def layout_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        self.reg("layout", self.layout_items_once())
        tag = self.name("")
        mutable = [(text, t) for text, t, may in scope.scalars if may and not text.startswith("(")]
        options = [f"println!(\"y{tag} {{}} {{}} {{}} {{}} {{}} {{}} {{}} {{}}\", std::mem::size_of::<usize>(), std::mem::size_of::<char>(), std::mem::size_of::<bool>(), std::mem::size_of::<()>(), "
                   f"std::mem::size_of::<&[u8]>(), std::mem::size_of::<&str>(), std::mem::size_of::<u128>(), std::mem::align_of::<u128>());",
                   f"println!(\"y{tag} {{}} {{}} {{}} {{}} {{}}\", std::mem::size_of::<Option<Box<u8>>>(), std::mem::size_of::<Option<&u8>>(), std::mem::size_of::<Option<std::num::NonZeroU32>>(), "
                   f"std::mem::size_of::<Option<fn()>>(), std::mem::size_of::<[u16; {rng.randint(0, 9)}]>());",
                   f"println!(\"y{tag} {{}} {{}} {{}}\", std::mem::size_of::<Tr>(), std::mem::align_of::<Tr>(), std::mem::size_of::<Vec<u8>>() == std::mem::size_of::<String>());"]
        for name, fields in self.layouts:
            offs = ", ".join(f"std::mem::offset_of!({name}, {n})" for n, _ in fields)
            options.append(f"println!(\"y{tag} {{}} {{}} {{:?}}\", std::mem::size_of::<{name}>(), std::mem::align_of::<{name}>(), [{offs}]);")
        for name, rep, variants in self.reprs:
            v = rng.choice(variants)
            options.append(f"println!(\"y{tag} {{}} {{}} {{:?}} {{}}\", std::mem::size_of::<{name}>(), {name}::{v} as {rep}, {name}::{v}, {name}::{rng.choice(variants)} as i64);")
            if mutable:
                text, t = rng.choice(mutable)
                options.append(f"{text} = ({name}::{v} as {rep}) as {t};")
        if mutable:
            text, t = rng.choice(mutable)
            options += [f"{text} = f64::from_bits(unsafe {{ std::mem::transmute::<f64, u64>({self.fexpr_or_literal(scope)}) }}.wrapping_add(1)) as {t};",
                        f"{text} = unsafe {{ std::mem::transmute::<[u8; 4], u32>(({self.expr(scope, 'u32', 1)}).to_le_bytes()) }} as {t};",
                        f"{text} = unsafe {{ std::mem::transmute::<u16, i16>(({self.expr(scope, 'u16', 1)})) }} as {t};",
                        f"{text} = unsafe {{ std::mem::transmute::<[u16; 2], u32>([({self.expr(scope, 'u16', 1)}), ({self.expr(scope, 'u16', 1)})]) }} as {t};"]
        return [rng.choice(options)]

    def layout_items_once(self):
        if not self.layout_made:
            self.layout_made = self.layout_items()
        return self.layout_made

    def fexpr_or_literal(self, scope):
        return self.float_literal("f64")
