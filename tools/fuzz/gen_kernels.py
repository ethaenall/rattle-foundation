# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The group `kernels` of generate.py: loops that run hundreds of rounds, as the optimizer wants them: division and remainder by
constants for every integer type, strength reduction, induction variables that wrap, bit tricks, wide multiplication, sieves,
sorts, matrices, modular arithmetic and float iterations. Each starts from values of the program, so nothing folds away."""


class Kernels:
    def kernel_const(self, t):
        """A constant divisor or multiplier for type t that a compiler may treat in a special way."""
        rng = self.rng
        bits = {"u8": 8, "i8": 8, "u16": 16, "i16": 16, "u32": 32, "i32": 32, "u64": 64, "i64": 64, "u128": 128, "i128": 128,
                "usize": 64, "isize": 64}[t]
        signed = t[0] == "i"
        top = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
        pick = rng.randrange(8)
        if pick == 0:
            value = 1 << rng.randrange(bits - 1)
        elif pick == 1:
            value = (1 << rng.randrange(1, bits - 1)) + rng.choice([-1, 1])
        elif pick == 2:
            value = rng.choice([3, 5, 6, 7, 9, 10, 11, 12, 13, 25, 100, 641, 1000, 65537, 10007])
        elif pick == 3:
            value = top - rng.randrange(3)
        elif pick == 4:
            value = rng.randint(2, top)
        else:
            value = rng.randint(2, min(top, 255))
        value = max(2, min(value, top))
        if signed and self.chance(0.4):
            value = -value
        return f"({value}{t})" if value < 0 else f"{value}{t}"

    def kernel_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        tag = self.name("")
        t = self.ty()
        signed = t[0] == "i"
        mutable = [(text, u) for text, u, may in scope.scalars if may]
        n = rng.choice([20, 100, 257, 300, 700])
        start, step = self.expr(scope, t, 2), self.kernel_const(t)
        c1, c2 = self.kernel_const(t), self.kernel_const(t)
        ops = [f"x / {c1}", f"x % {c1}", f"x.div_euclid({c1})", f"x.rem_euclid({c1})", f"x.wrapping_div({c1})", f"x.wrapping_rem({c1})",
               f"x.wrapping_mul({c1})", f"x >> ((i % {2 * 8}) as u32 % {'8' if t in ('u8', 'i8') else '16'})", f"x.wrapping_add({c1}) / {c2}",
               f"(x ^ {c1}).count_ones() as {t}", f"x.rotate_left((i as u32) % 11)", f"x.wrapping_neg() % {c2}", f"x.abs_diff({c1}) as {t}",
               f"(x / {c1}).wrapping_mul({c1}).wrapping_add(x % {c1})"]
        bits = {"u8": 8, "i8": 8, "u16": 16, "i16": 16, "u32": 32, "i32": 32, "u64": 64, "i64": 64, "u128": 128, "i128": 128, "usize": 64, "isize": 64}[t]
        kernels = [
            # division, remainder and friends by constants over a run of values
            f"let mut acc: {t} = 0; let mut x: {t} = {start}; for i in 0..{n}u32 {{ x = x.wrapping_add({step}); acc = acc.wrapping_mul(31).wrapping_add({rng.choice(ops)}); }} println!(\"k{tag} {{}} {{}}\", acc, x);",
            # the same by divisors that are not constants
            f"let mut acc: {t} = 0; let mut x: {t} = {start}; let d: {t} = {c1}; for i in 0..{n}u32 {{ x = x.wrapping_add({step}); let e = if d == 0 {{ 1 }} else {{ d }}; acc = acc.wrapping_add(x.wrapping_div(e)).wrapping_add(x.wrapping_rem(e)); }} println!(\"k{tag} {{}}\", acc);",
            # an induction variable that wraps around
            f"let mut i: {t} = {start}; let mut count = 0u32; let mut acc = 0u64; loop {{ i = i.wrapping_add({step}); count += 1; acc = acc.wrapping_mul(33).wrapping_add(i as u64); if count >= {n} || i == {self.literal(t)} {{ break; }} }} println!(\"k{tag} {{}} {{}}\", count, acc);",
            # a counting loop of the type itself
            f"let lo: {t} = {self.literal(t)}; let mut acc = 0u64; let mut c = 0u32; for i in lo..lo.saturating_add({rng.randint(1, 40)}) {{ acc = acc.wrapping_mul(7).wrapping_add(i as u64); c += 1; }} for i in (lo..=lo.saturating_add(3)).rev() {{ acc ^= i as u64; }} println!(\"k{tag} {{}} {{}}\", acc, c);",
            # a random stream and its high bits
            f"let mut s: u64 = ({start}) as u64 | 1; let mut acc = 0u64; for _ in 0..{n} {{ s ^= s << 13; s ^= s >> 7; s ^= s << 17; acc = acc.wrapping_add(((s as u128 * 0x9e3779b97f4a7c15u128) >> 64) as u64); }} println!(\"k{tag} {{}} {{}}\", s, acc);",
            f"let mut a: u128 = ({start}) as u128 | 3; let b: u128 = 0x{rng.getrandbits(100):x}u128 | 1; let mut acc = 0u128; for i in 0..{min(n, 200)}u32 {{ a = a.wrapping_mul(b).wrapping_add(i as u128); acc ^= a / (b >> 3 | 1) ^ (a % 1000003) ^ (a >> (i % 128)); }} println!(\"k{tag} {{}} {{}}\", acc, a.leading_zeros());",
            f"let mut a: i128 = ({start}) as i128; let b: i128 = {rng.randint(-(1 << 70), 1 << 70)}i128; let mut acc = 0i128; for i in 0..{min(n, 200)}i32 {{ a = a.wrapping_mul(b | 1).wrapping_sub(i as i128); acc = acc.wrapping_add(a / (b | 3)).wrapping_add(a % 97).wrapping_add(a >> (i % 127)).wrapping_add(a.rem_euclid(65537)); }} println!(\"k{tag} {{}}\", acc);",
            # modular exponentiation and gcd
            f"let m: u64 = {rng.choice([1000000007, 998244353, 65537, 4294967291, 18446744073709551557])}; let mut base: u64 = ({start}) as u64 % m; let mut e: u64 = {rng.randint(1, 1 << 30)}; let mut r: u64 = 1; while e > 0 {{ if e & 1 == 1 {{ r = (r as u128 * base as u128 % m as u128) as u64; }} base = (base as u128 * base as u128 % m as u128) as u64; e >>= 1; }} let mut a = r.max(1); let mut b = m; while b != 0 {{ let t = a % b; a = b; b = t; }} println!(\"k{tag} {{}} {{}}\", r, a);",
            # a sieve
            f"let n = {rng.randint(30, 600)}usize; let mut sieve = vec![true; n + 1]; sieve[0] = false; if n >= 1 {{ sieve[1] = false; }} let mut i = 2; while i * i <= n {{ if sieve[i] {{ let mut j = i * i; while j <= n {{ sieve[j] = false; j += i; }} }} i += 1; }} println!(\"k{tag} {{}} {{:?}}\", sieve.iter().filter(|&&b| b).count(), sieve.iter().rposition(|&b| b));",
            # sorting by hand and by the library
            f"let mut v: Vec<{t}> = Vec::new(); let mut x: {t} = {start}; for _ in 0..{rng.randint(5, 60)} {{ x = x.wrapping_mul({c1}).wrapping_add({c2}); v.push(x); }} let mut w = v.clone(); for i in 1..w.len() {{ let key = w[i]; let mut j = i; while j > 0 && w[j - 1] > key {{ w[j] = w[j - 1]; j -= 1; }} w[j] = key; }} v.sort(); println!(\"k{tag} {{}} {{:?}}\", v == w, &w[..w.len().min(3)]);",
            f"let mut v: Vec<{t}> = (0..{rng.randint(5, 80)}u32).map(|i| ({start}).wrapping_add({step}.wrapping_mul(i as {t}))).collect(); let n = v.len(); for i in 0..n {{ for j in 0..n - 1 - i {{ if v[j] > v[j + 1] {{ v.swap(j, j + 1); }} }} }} println!(\"k{tag} {{}} {{:?}}\", v.windows(2).all(|w| w[0] <= w[1]), v.first());",
            f"fn qs{tag}(v: &mut [{t}]) {{ if v.len() <= 1 {{ return; }} let p = v[v.len() / 2]; let (mut i, mut j) = (0usize, v.len() - 1); loop {{ while v[i] < p {{ i += 1; }} while v[j] > p {{ j -= 1; }} if i >= j {{ break; }} v.swap(i, j); i += 1; j -= 1; }} let (l, r) = v.split_at_mut(i); qs{tag}(l); qs{tag}(r); }} "
            f"let mut v: Vec<{t}> = (0..{rng.randint(2, 100)}u32).map(|i| ({start}).wrapping_mul({c1}).wrapping_add(i as {t}).rotate_left(i)).collect(); let mut w = v.clone(); w.sort(); qs{tag}(&mut v); println!(\"k{tag} {{}}\", v == w);",
            # matrices
            f"let mut m = [[0{t}; 4]; 4]; let mut x: {t} = {start}; for r in 0..4 {{ for c in 0..4 {{ x = x.wrapping_mul({c1}).wrapping_add(1); m[r][c] = x; }} }} let mut p = [[0{t}; 4]; 4]; for r in 0..4 {{ for c in 0..4 {{ for k in 0..4 {{ p[r][c] = p[r][c].wrapping_add(m[r][k].wrapping_mul(m[k][c])); }} }} }} let mut tr = p; for r in 0..4 {{ for c in 0..r {{ let t = tr[r][c]; tr[r][c] = tr[c][r]; tr[c][r] = t; }} }} println!(\"k{tag} {{:?}} {{:?}}\", p[1], tr[3]);",
            # prefix sums, two pointers, running extremes
            f"let mut v: Vec<{t}> = (0..{rng.randint(1, 64)}u32).map(|i| ({start}).wrapping_add(i as {t}).wrapping_mul({c1})).collect(); let mut s: {t} = 0; for x in v.iter_mut() {{ s = s.wrapping_add(*x); *x = s; }} let (mut lo, mut hi) = (0usize, v.len() - 1); while lo < hi {{ v.swap(lo, hi); lo += 1; hi -= 1; }} println!(\"k{tag} {{:?}} {{:?}} {{:?}}\", v.iter().max(), v.iter().min(), v.iter().rev().take(2).collect::<Vec<_>>());",
            # bit tricks
            f"let mut x: {t} = {start}; let mut acc = 0u64; for i in 0..{n}u32 {{ x = x.wrapping_mul({c1}).wrapping_add({c2}); acc = acc.wrapping_add((x.count_ones() + x.leading_zeros() + x.trailing_zeros()) as u64).wrapping_add(x.reverse_bits() as u64 ^ x.swap_bytes() as u64); x = x.rotate_right(i % 13); }} println!(\"k{tag} {{}} {{}}\", acc, x);",
            # floats
            f"let mut x: f64 = (({start}) as f64).abs() % 1000.0 + 1.0; let mut s32: f32 = 1.5; for i in 0..{min(n, 300)}u32 {{ x = 0.5 * (x + ((i + 2) as f64) / x); s32 += (x as f32) / (i as f32 + 1.0); }} println!(\"k{tag} {{}} {{}} {{}} {{}}\", fb64(x), fb32(s32), (x * 1e6) as i64, (s32 as f64 * 1e3) as u16);",
            f"let mut acc = 0f64; let mut cnt = [0u32; 5]; for i in 0..{min(n, 400)}u32 {{ let f = (i as f64 - 77.7) * 1.3e{rng.randint(-3, 5)}; acc += f; cnt[((f as i64).unsigned_abs() % 5) as usize] += 1; let c = (f as u8 as u32).wrapping_add(f as i8 as u32).wrapping_add(f as u16 as u32).wrapping_add((f as f32) as u32); acc += c as f64; }} println!(\"k{tag} {{}} {{:?}}\", fb64(acc), cnt);",
            # a collatz-like loop with checked arithmetic
            f"let mut x: u64 = ({start}) as u64 % 100000 + 1; let mut steps = 0u32; while x != 1 && steps < {n} {{ x = if x % 2 == 0 {{ x / 2 }} else {{ match x.checked_mul(3).and_then(|y| y.checked_add(1)) {{ Some(y) => y, None => break }} }}; steps += 1; }} println!(\"k{tag} {{}} {{}}\", x, steps);",
            # string building in a loop
            f"let mut s = String::new(); let mut x: {t} = {start}; for i in 0..{min(n, 120)}u32 {{ x = x.wrapping_mul({c1}).wrapping_add(i as {t}); if x % 3 == 0 {{ s.push_str(&x.to_string()); }} else if x % 3 == 1 {{ s.push(char::from(b'a' + (i % 26) as u8)); }} else {{ s += &format!(\"{{:x}}\", x); }} if s.len() > 200 {{ s.truncate(100); }} }} println!(\"k{tag} {{}} {{}}\", s.len(), s.bytes().fold(0u32, |a, b| a.wrapping_mul(31).wrapping_add(b as u32)));",
        ]
        text = rng.choice(kernels)
        return ["{", f"    {text}", "}"]
