# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `counted` and `captures` of generate.py.

`counted`: iterator chains whose closures with an effect count when they run, and the program prints the counts, so that the
order and the number of calls show. `captures`: closures that capture a variable or one field of a struct, by value or by
reference. Both come from PrivacyOnion's pull request 379, written there for the generator before it had groups.
"""


class Counted:
    def counted_statement(self, kind, scope, depth, loops, ret):
        """An iterator chain over an array or a `Vec`. Each closure with an effect has a counter in `seen`, which shows when it ran."""
        rng = self.rng
        sources = [(n, t) for n, t, _ in scope.arrays] + scope.vecs
        if not sources:
            return []
        name, t = rng.choice(sources)
        same = [n for n, other in sources if other == t]
        x, seen, result = self.name("x"), [], self.name("v")
        inner = scope.copy()
        inner.scalars.append((x, t, False))
        text = f"{name}.iter().copied()"
        if self.chance(0.2):
            text += ".rev()"
        # `zip` comes before any closure that has an effect: it may take one item more than Rust's (a known difference).
        if self.chance(0.15):
            y = self.name("y")
            text += f".zip({rng.choice(same)}.iter().copied()).map(|({x}, {y}): ({t}, {t})| {x}.wrapping_sub({y}))"
        for _ in range(rng.randint(1, 4)):
            pick = rng.randrange(13)
            if pick == 0:
                text += f".map(|{x}: {t}| {self.expr(inner, t, 2)})"
            elif pick == 1:
                text += f".filter(|&{x}: &{t}| {self.cond(inner, 1)})"
            elif pick == 2:
                n = self.name("n")
                seen.append(n)
                text += f".inspect(|&{x}: &{t}| {n} = {n}.wrapping_mul(31).wrapping_add({x} as u64))"
            elif pick == 3:
                n = self.name("n")
                seen.append(n)
                text += f".map(|{x}: {t}| {{ {n} = {n}.wrapping_add(1); {x}.wrapping_add({n} as {t}) }})"
            elif pick == 4:
                text += f".{rng.choice(['take', 'skip'])}({rng.randint(0, 5)})"
            elif pick == 5:
                text += f".{rng.choice(['take_while', 'skip_while'])}(|&{x}: &{t}| {self.cond(inner, 1)})"
            elif pick == 6:
                text += f".step_by({rng.randint(1, 3)})"
            elif pick == 7:
                text += f".chain({rng.choice(same)}.iter().copied())"
            elif pick == 8:
                i = self.name("i")
                text += f".enumerate().map(|({i}, {x}): (usize, {t})| {x}.wrapping_mul({i} as {t}))"
            elif pick == 9:
                text += f".flat_map(|{x}: {t}| [{x}, {self.expr(inner, t, 1)}])"
            elif pick == 10:
                text += f".filter_map(|{x}: {t}| {x}.checked_{rng.choice(['add', 'sub', 'mul'])}({self.expr(inner, t, 1)}))"
            elif pick == 11:
                text += f".map_while(|{x}: {t}| {x}.checked_{rng.choice(['add', 'sub', 'mul'])}({self.expr(inner, t, 1)}))"
            else:
                text += (f".scan({self.literal(t)}, |acc: &mut {t}, {x}: {t}| "
                         f"{{ *acc = acc.wrapping_add({x}); Some(*acc) }})")
        other = self.literal(t)
        key = f"|&{x}: &{t}| {x} & 3{t}"
        test = f"|{x}: {t}| {self.cond(inner, 1)}"
        end = rng.choice([
            f".fold({other}, |acc: {t}, {x}: {t}| acc.wrapping_mul(3{t}).wrapping_add({x}))",
            f".count() as {t}",
            f".last().unwrap_or({other})",
            f".max().unwrap_or({other})",
            f".min().unwrap_or({other})",
            f".max_by_key({key}).unwrap_or({other})",
            f".min_by_key({key}).unwrap_or({other})",
            f".nth({rng.randint(0, 4)}).unwrap_or({other})",
            f".find(|&{x}: &{t}| {self.cond(inner, 1)}).unwrap_or({other})",
            f".position({test}).map(|p| p as {t}).unwrap_or({other})",
            f".any({test}) as {t}",
            f".all({test}) as {t}",
            f".reduce(|acc: {t}, {x}: {t}| acc ^ {x}).unwrap_or({other})",
            f".map(|{x}: {t}| ({x} & 1{t}) as u64).sum::<u64>() as {t}",
        ])
        scope.scalars.append((result, t, True))
        lines = [f"let mut {n}: u64 = 0;" for n in seen] + [f"let mut {result}: {t} = {text}{end};"]
        holes = " {}" * (1 + len(seen))
        return lines + [f'println!("{result}{holes}", {", ".join([result] + seen)});']

    def capture_statement(self, kind, scope, depth, loops, ret):
        """A closure that captures a variable or one field of a struct, by value or by reference."""
        rng = self.rng
        # (place, type, another field of the same struct). `(*x)` and fields behind `&mut` can't move in and be used after.
        places = [(text, t, None) for text, t, may in scope.scalars if may and not text.startswith("(*")]
        for name, k, is_ref in scope.structs:
            if not is_ref:
                fields = [(f, t) for f, t in self.structs[k] if f != "arr"]
                for field, t in fields:
                    others = [f"{name}.{f}" for f, _ in fields if f != field] + [f"{name}.arr[0]"]
                    places.append((f"{name}.{field}", t, rng.choice(others)))
        if not places:
            return []
        place, t, beside = rng.choice(places)
        g, x = self.name("g"), self.name("x")
        step = self.literal(t)
        tag = f'println!("{g} {{}} {{}}",'
        pick = rng.randrange(3)
        if pick == 0:
            lines = [f"let {g} = move |{x}: {t}| {x}.wrapping_add({place});", f"{place} = {self.expr(scope, t, 2)};"]
            return lines + [f"{tag} {g}({step}), {place});"]
        if pick == 1:
            lines = [f"let mut {g} = |{x}: {t}| {place} = {place}.wrapping_mul(3{t}).wrapping_add({x});", f"{g}({step});"]
            if beside:
                lines.append(f'println!("{g} {{}}", {beside});')
            return lines + [f"{g}({self.literal(t)});", f'println!("{g} {{}}", {place});']
        lines = [f"let mut {g} = move || {{ {place} = {place}.wrapping_add({step}); {place} }};"]
        return lines + [f"{tag} {g}(), {place});", f"{tag} {g}(), {place});"]
