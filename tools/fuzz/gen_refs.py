# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `refs` and `slices` of generate.py: references kept in variables, and slices with their patterns."""

MAX_LEN = 12  # the longest Vec that a statement makes


class Refs:
    def collections(self, scope):
        """(name, element type, is an array) of every array and Vec that a statement may use."""
        return [(n, t, True) for n, t, _ in scope.arrays] + [(n, t, False) for n, t in scope.vecs]

    def refs_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        if kind == "rscalar" and mutable:
            text, t = rng.choice(mutable)
            others = [o for o, u in mutable if u == t and o != text and not o.startswith("(*")]
            lines = ["{", f"    let nv1 = {self.expr(scope, t, 2)};", f"    let nv2 = {self.expr(scope, t, 2)};",
                     f"    let r = &mut {text};"]
            pick = rng.randrange(7 if others else 6)
            body = [["*r = (*r).wrapping_add(nv1);", "*r ^= nv2;"],
                    ["let q = &mut *r;", "*q = (*q).wrapping_mul(nv1);", "*r = (*r).wrapping_sub(nv2);"],
                    ["let q = &*r;", "let c = *q;", "*r = c.wrapping_add(nv1);"],
                    ["let old = std::mem::replace(r, nv1);", 'println!("old {}", old);', "*r = old.wrapping_add(nv2);"],
                    ["let rr = &r;", "let c = **rr;", "*r = c ^ nv1;"],
                    ["let c = *r;", "*r = nv1;", "*r = (*r).wrapping_add(c).wrapping_add(nv2);"]]
            if pick < 6:
                lines += self.nested(body[pick])
            else:
                lines += self.nested([f"let o = &mut {rng.choice(others)};", "std::mem::swap(r, o);", "*r = (*r).wrapping_add(nv2);"])
            return lines + ["}"]
        if kind == "rarray":
            found = self.collections(scope)
            if not found:
                return []
            name, t, is_array = rng.choice(found)
            lines = ["{", f"    let at = {self.index(scope, MAX_LEN, 1)};", f"    let value = {self.expr(scope, t, 2)};",
                     f"    let i = {self.index(scope, MAX_LEN, 1)};", f"    let j = {self.index(scope, MAX_LEN, 1)};", f"    let r = &mut {name};",
                     "    let n = r.len();"]
            n = "n"
            options = [[f"if {n} > 0 {{ r[at % {n}] = value; }}"], [f"if {n} > 0 {{ r.swap(i % {n}, j % {n}); }}"],
                       ["r.reverse();"], ["r.sort();"], ["r.sort_unstable();"], ["r.fill(value);"],
                       [f"if {n} > 0 {{ r.rotate_left(at % {n}); }}"], [f"if {n} > 0 {{ r.rotate_right(at % {n}); }}"],
                       [f"if let Some(x) = r.get_mut(at) {{ *x = value; }}"],
                       ["if let Some(x) = r.first_mut() { *x = value; }"], ["if let Some(x) = r.last_mut() { *x = (*x).wrapping_add(value); }"],
                       [f"if {n} > 1 {{", "    let (l, h) = r.split_at_mut(1 + at % (n - 1));",
                        "    l[0] = h[0];", "    let last = h.len() - 1;", "    h[last] = l[0].wrapping_add(value);", "}"],
                       ["r.sort_by(|a, b| b.cmp(a));"], ["r.sort_by_key(|x| x.wrapping_neg());"],
                       ["for x in r.iter_mut() { *x = x.wrapping_add(value); }"],
                       [f"for c in r.chunks_mut(2 + at % 3) {{", "    c.reverse();", "}"]]
            if not is_array:
                options += [[f"if r.len() < {MAX_LEN} {{ r.push(value); }}"], ["r.dedup();"], [f"r.retain(|&x| x != value);"],
                            [f"if r.len() < {MAX_LEN} {{ r.insert(at % (r.len() + 1), value); }}"],
                            [f"let tail = r.split_off(at % (r.len() + 1));", 'println!("tail {:?}", tail);'],
                            [f"let lo = at % (r.len() + 1);", "let hi = lo + i % (r.len() - lo + 1);",
                             "let gone: Vec<_> = r.drain(lo..hi).collect();", 'println!("gone {:?}", gone);'],
                            [f"if r.len() < {MAX_LEN} {{ r.extend_from_slice(&[value, value]); }}"],
                            [f"r.resize(at % {MAX_LEN}, value);"], ["r.clear();"]]
            return lines + self.nested(rng.choice(options)) + ["}"]
        if kind == "rstruct" and scope.structs:
            name, k, is_ref = rng.choice(scope.structs)
            field, t = rng.choice(self.structs[k])
            target = f"&mut *{name}" if is_ref else f"&mut {name}"
            lines = ["{", f"    let value = {self.expr(scope, t, 2)};", f"    let at = {self.index(scope, 3, 1)};", f"    let r = {target};"]
            if field == "arr":
                lines += [f"    r.arr[at] = value;", "    r.arr.reverse();" if self.chance(0.3) else "    r.arr.swap(0, 2);"]
            else:
                lines += [f"    r.{field} = (r.{field}).wrapping_add(value);" if self.chance(0.5) else f"    r.{field} = value;"]
            return lines + ["}"]
        if kind == "rswap":
            same = [(a, b) for a in scope.structs for b in scope.structs if a[0] != b[0] and a[1] == b[1]]
            if same:
                (a, ka, ra), (b, _, rb) = rng.choice(same)
                ea, eb = (f"&mut *{a}" if ra else f"&mut {a}"), (f"&mut *{b}" if rb else f"&mut {b}")
                return [f"std::mem::swap({ea}, {eb});"]
            enums = [(a, b) for a in scope.enums for b in scope.enums if a[0] != b[0] and a[1] == b[1] and a[2] and b[2]]
            if enums:
                (a, _, _), (b, _, _) = rng.choice(enums)
                return [f"std::mem::swap(&mut {a}, &mut {b});"]
        return []

    # Slices

    def slice_range(self, scope, name):
        """Lines that bind `lo` and `hi`, so that name[lo..hi] is in range."""
        return [f"let lo = {self.index(scope, MAX_LEN + 1, 1)} % ({name}.len() + 1);",
                f"let hi = lo + {self.index(scope, MAX_LEN + 1, 1)} % ({name}.len() - lo + 1);"]

    def slice_value(self, scope, s, t):
        """An expression of type t that reads the slice `s` (a `&[t]`)."""
        rng = self.rng
        lit = self.literal(t)
        choices = [f"{s}.iter().fold({lit}, |a, &b| a.wrapping_add(b))",
                   f"{s}.iter().copied().max().unwrap_or({lit})", f"{s}.iter().copied().min().unwrap_or({lit})",
                   f"({s}.len() as {t})", f"{s}.first().copied().unwrap_or({lit})", f"{s}.last().copied().unwrap_or({lit})",
                   f"{s}.get({self.index(scope, 8, 1)}).copied().unwrap_or({lit})",
                   f"(if {s}.contains(&{self.expr(scope, t, 1)}) {{ {self.expr(scope, t, 1)} }} else {{ {lit} }})",
                   f"{s}.iter().position(|&x| x == {self.expr(scope, t, 1)}).map_or({lit}, |p| p as {t})",
                   f"({s}.windows(2).filter(|w| w[0] < w[1]).count() as {t})",
                   f"({s}.chunks(3).map(|c| c.len()).sum::<usize>() as {t})",
                   f"{s}.iter().rev().skip(1).step_by(2).fold({lit}, |a, &b| a.wrapping_mul(3).wrapping_add(b))",
                   f"({s}.partition_point(|&x| x < {self.expr(scope, t, 1)}) as {t})",
                   f"({s}.iter().filter(|&&x| x > {self.expr(scope, t, 1)}).count() as {t})",
                   f"{s}.split_first().map_or({lit}, |(f, r)| f.wrapping_add(r.len() as {t}))",
                   f"{s}.split_last().map_or({lit}, |(l, r)| l.wrapping_sub(r.len() as {t}))",
                   f"({s}.iter().zip({s}.iter().skip(1)).filter(|(a, b)| a == b).count() as {t})",
                   f"(if {s}.is_empty() {{ {lit} }} else {{ {s}[{self.index(scope, 8, 1)} % {s}.len()] }})",
                   f"({s}.starts_with(&{s}[..{s}.len().min(2)]) as u8 as {t})",
                   f"({s}.ends_with(&{s}[{s}.len().saturating_sub(1)..]) as u8 as {t})"]
        return rng.choice(choices)

    def slices_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        found = self.collections(scope)
        mutable = [(text, t) for text, t, may in scope.scalars if may]
        if not found:
            return []
        name, t, is_array = rng.choice(found)
        if kind == "sread":
            lines = ["{"] + self.nested(self.slice_range(scope, name))
            lines.append(f"    let s = &{name}[lo..hi];")
            if mutable and self.chance(0.7):
                for text, u in rng.sample(mutable, min(2, len(mutable))):
                    inner = scope.copy()
                    lines.append(f"    {text} = (({self.slice_value(inner, 's', t)}) as {u});")
            else:
                lines.append(f'    println!("sl{self.name("")} {{:?}} {{:?}}", s, s.iter().rev().collect::<Vec<_>>());')
            return lines + ["}"]
        if kind == "swrite":
            lines = ["{"] + self.nested(self.slice_range(scope, name))
            lines += [f"    let value = {self.expr(scope, t, 2)};", f"    let k = {self.index(scope, 8, 1)};",
                      f"    let s = &mut {name}[lo..hi];"]
            options = [["s.reverse();"], ["s.sort();"], ["s.sort_unstable();"], ["s.fill(value);"],
                       ["let n = s.len(); if n > 0 { s.rotate_left(k % (n + 1)); }"],
                       ["let n = s.len(); if n > 1 { s.swap(k % n, (k + 1) % n); }"],
                       ["for x in s.iter_mut() { *x = x.wrapping_mul(3).wrapping_add(value); }"],
                       ["s.iter_mut().for_each(|x| *x ^= value);"],
                       ["let n = s.len(); if n > 1 { let h = k % n; let (a, b) = s.split_at_mut(h); let m = a.len().min(b.len()); "
                        "a[..m].swap_with_slice(&mut b[..m]); }"],
                       ["let n = s.len(); if n > 1 { s.copy_within(0..n / 2, n - n / 2); }"],
                       ["s.sort_by(|a, b| b.cmp(a));"], ["for c in s.chunks_mut(2) { c.reverse(); }"],
                       ["let n = s.len(); for i in 1..n { s[i] = s[i - 1].wrapping_add(s[i]); }"],
                       ["let copy = s.to_vec(); for (i, x) in s.iter_mut().enumerate() { *x = copy[copy.len() - 1 - i]; }"]]
            return lines + self.nested(rng.choice(options)) + ["}"]
        if kind == "spattern":
            inner = scope.copy()
            arms = []
            binds = []
            shapes = [("[]", []), ("[a]", ["a"]), ("[a, b]", ["a", "b"]), ("[a, .., b]", ["a", "b"]), ("[a, rest @ ..]", ["a", "rest"]),
                      ("[.., a]", ["a"]), ("[a, b, rest @ ..]", ["a", "b", "rest"]), ("[a, mid @ .., b]", ["a", "mid", "b"]),
                      (f"[{rng.randint(0, 3)}{t}, ..]", []), (f"[{rng.randint(0, 3)}{t}..={rng.randint(4, 9)}{t}, a, ..]", ["a"]),
                      (f"[a, {rng.randint(0, 5)}{t} | {rng.randint(6, 9)}{t}]", ["a"]), ("[a, b, c]", ["a", "b", "c"])]
            picked = rng.sample(shapes, rng.randint(2, 5))
            source = f"&{name}[..]" if self.chance(0.5) else f"{name}.as_slice()" if not is_array else f"&{name}[..]"
            lines = [f"match {source} {{"]
            for pattern, names in picked:
                arm = inner.copy()
                body = []
                for text, u in rng.sample(mutable, min(len(mutable), rng.randint(0, 2))) if mutable else []:
                    reads = [f"(*{n})" for n in names if n not in ("rest", "mid")] + [f"({n}.len() as {t})" for n in names if n in ("rest", "mid")]
                    arm.scalars += [(r, t, False) for r in reads]
                    body.append(f"{text} = ({self.expr(arm, t, 2)}) as {u};")
                if "rest" in names and self.chance(0.5):
                    body.append(f'println!("rest {{:?}}", rest);')
                lines += [f"    {pattern} => {{"] + self.nested(self.nested(body)) + ["    }"]
            lines += ["    _ => {}", "}"]
            return lines
        if kind == "sdestructure":
            if is_array:
                length = next(n for m, u, n in scope.arrays if m == name)
                return self.destructure(scope, name, t, length, mutable)
        return []

    def destructure(self, scope, name, t, length, mutable):
        rng = self.rng
        tag = self.name("d")
        shape = rng.choice(["first_last", "head2", "tail"]) if length >= 2 else "first_last"
        pattern = {"first_last": f"[{tag}a, .., {tag}b]", "head2": f"[{tag}a, {tag}b, ..]", "tail": f"[.., {tag}a, {tag}b]"}[shape]
        if length < 2:
            pattern = f"[{tag}a]"
        names = [f"{tag}a", f"{tag}b"] if length >= 2 else [f"{tag}a"]
        lines = [f"let {pattern} = {name};"]
        for n in names:
            scope.scalars.append((n, t, False))
        if mutable and self.chance(0.7):
            text, u = rng.choice(mutable)
            lines.append(f"{text} = ({self.expr(scope, t, 2)}) as {u};")
        return lines
