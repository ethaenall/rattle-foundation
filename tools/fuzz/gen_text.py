# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The groups `strings` and `fmt` of generate.py: String, &str and char, and the formatting of values."""

WORDS = ["hello world", "a,b,,c", "  padded  ", "12345", "-17", "Rattle", "x=1;y=2", "", "AbC dEf", "tab\\there", "line1\\nline2",
         "quote\\\"d", "back\\\\slash", "one two  three", "ab", "zzz", "007", "3.14", "+5", "1e3", "abcabcabc"]
UNICODE = ["h\u00e9llo w\u00f6rld", "\u65e5\u672c\u8a9e", "\u00df stra\u00dfe", "\U0001f600 smile", "\u01c4x", "a\u0301b",
           "\\u{200b}z", "\\0\\x01\\x7f", "\u00a0nb", "\u00ad", "\ufeff", "\\u{10ffff}", "\ue000", "\u0130i", "\u03a3\u03a3",
           "\u1e9e", "\U0001d11e", "\u0663\u0664"]
CHARS = ["'a'", "'Z'", "'5'", "' '", "'\\n'", "'\\''", "'\\\\'", "'x'", "'m'", "','", "'-'", "'\\t'"]
UCHARS = ["'\u00e9'", "'\u00df'", "'\u65e5'", "'\U0001f600'", "'\\u{301}'", "'\\u{200b}'", "'\\0'", "'\\u{7f}'", "'\\u{a0}'",
          "'\u03a3'", "'\u0130'", "'\\u{10ffff}'", "'\\u{e000}'", "'\u0663'"]
INT_SPECS = ["{}", "{:?}", "{:5}", "{:<5}|", "{:^7}|", "{:>9}", "{:+}", "{:05}", "{:x}", "{:X}", "{:#x}", "{:#X}", "{:o}", "{:#o}", "{:b}",
             "{:#b}", "{:#010b}", "{:e}", "{:E}", "{:*^11}", "{:#06x}", "{:<#6x}|", "{:+05}", "{:#?}", "{:x?}", "{:X?}", "{:03}",
             "{:_>6}", "{:-^8}"]


class Text:
    def string_literal(self, unicode=None):
        pool = WORDS + (UNICODE if (self.chance(0.3) if unicode is None else unicode) else [])
        return '"' + self.rng.choice(pool) + '"'

    def char_literal(self):
        return self.rng.choice(CHARS + (UCHARS if self.chance(0.4) else []))

    def boundary(self, scope, s):
        """An expression for a byte position in the String or &str `s` that is on a char boundary."""
        return f"{s}.char_indices().nth({self.index(scope, 8, 1)} % ({s}.chars().count() + 1)).map_or({s}.len(), |(i, _)| i)"

    def sexpr(self, scope, depth):
        """An expression of type String."""
        rng = self.rng
        names = [n for n, _ in scope.strs]
        s = rng.choice(names) if names else None
        if depth <= 0 or s is None or self.chance(0.2):
            return rng.choice([f"String::from({self.string_literal()})", f"{self.string_literal()}.to_string()"] + ([f"{s}.clone()"] if s else []))
        d = depth - 1
        t = self.ty()
        other = self.sexpr(scope, d)
        sep = rng.choice(['","', '" "', '"a"', '"="', '""'])
        needle, filler = rng.choice(['"l"', '"a"', '" "', '"ab"', '""']), rng.choice(['"LL"', '"-"', '""', '"\\u{e9}"'])
        prefix = rng.choice(['"a"', '"he"', '"-"', '" "'])
        pick = rng.randrange(30)
        choices = [f"{s}.to_uppercase()", f"{s}.to_lowercase()", f"{s}.to_ascii_uppercase()", f"{s}.to_ascii_lowercase()",
                   f"{s}.trim().to_string()", f"{s}.trim_start().to_string()", f"{s}.trim_end().to_string()",
                   f"{s}.replace({needle}, {filler})",
                   f"{s}.repeat({self.index(scope, 4, 1)})", f"{s}.chars().rev().collect::<String>()",
                   f"format!(\"{{}}-{{}}\", {s}, {self.expr(scope, t, 1)})", f"format!(\"{{:>8}}|{{:<4}}|\", {s}, {other})",
                   f"({s}.clone() + &{other})", f"{s}.split({sep}).collect::<Vec<_>>().join(\"+\")",
                   f"{s}.chars().filter(|c| c.is_alphabetic()).collect::<String>()",
                   f"{s}.chars().map(|c| c.to_ascii_uppercase()).collect::<String>()",
                   f"{s}.chars().take({self.index(scope, 5, 1)}).collect::<String>()",
                   f"{s}.chars().skip({self.index(scope, 5, 1)}).collect::<String>()",
                   f"{s}[..{self.boundary(scope, s)}].to_string()", f"{s}[{self.boundary(scope, s)}..].to_string()",
                   f"{s}.strip_prefix({prefix}).unwrap_or(&{s}).to_string()",
                   f"{s}.trim_matches({self.char_literal()}).to_string()", f"{s}.trim_start_matches({self.char_literal()}).to_string()",
                   f"{s}.splitn(2, {sep}).last().unwrap_or(\"\").to_string()", f"{s}.rsplit({sep}).next().unwrap_or(\"\").to_string()",
                   f"{s}.chars().flat_map(|c| c.to_uppercase()).collect::<String>()",
                   f"{s}.chars().map(|c| if c.is_ascii_digit() {{ '#' }} else {{ c }}).collect::<String>()",
                   f"{s}.lines().map(|l| l.trim()).collect::<Vec<_>>().join(\"|\")",
                   f"{s}.split_whitespace().rev().collect::<Vec<_>>().join(\" \")",
                   f"{s}.char_indices().map(|(i, c)| format!(\"{{}}{{}}\", i, c)).collect::<String>()"]
        return choices[pick]

    def string_int(self, scope, t, a, b, d):
        """An int of type t that is read from a String, or `a` when there is none."""
        names = [n for n, _ in scope.strs]
        if not names:
            return a
        rng = self.rng
        s = rng.choice(names)
        lit = self.literal(t)
        needle = rng.choice(['"l"', '"a"', '" "', '"ab"', '""'])
        inside = rng.choice(['"o"', '"ab"', '"x"', '" "'])
        head = rng.choice(['"h"', '"-"', '"a"', '""'])
        piece = rng.choice(['"a"', '"ab"', '"l"'])
        choices = [f"({s}.len() as {t})", f"({s}.chars().count() as {t})", f"{s}.bytes().fold({lit}, |a, b| a.wrapping_mul(31).wrapping_add(b as {t}))",
                   f"{s}.chars().fold({lit}, |a, c| a.wrapping_mul(7).wrapping_add(c as u32 as {t}))",
                   f"{s}.find({needle}).map_or({lit}, |p| p as {t})",
                   f"{s}.rfind({self.char_literal()}).map_or({lit}, |p| p as {t})",
                   f"{s}.trim().parse::<{t}>().unwrap_or({lit})", f"({s}.cmp(&{self.sexpr(scope, 1)}) as i8 as {t})",
                   f"({s}.contains({inside}) as u8 as {t})",
                   f"({s}.starts_with({head}) as u8 as {t})",
                   f"({s}.is_empty() as u8 as {t})", f"({s}.split(',').count() as {t})", f"({s}.split_whitespace().count() as {t})",
                   f"({s}.lines().count() as {t})", f"({s}.matches({piece}).count() as {t})",
                   f"{s}.chars().next().map_or({lit}, |c| c as u32 as {t})", f"{s}.chars().last().map_or({lit}, |c| c as u32 as {t})",
                   f"({s}.chars().filter(|c| c.is_alphabetic()).count() as {t})", f"({s}.chars().filter(|c| c.is_uppercase()).count() as {t})",
                   f"({s}.chars().map(|c| c.len_utf8()).sum::<usize>() as {t})", f"({s}.is_char_boundary({self.index(scope, 8, 1)}) as u8 as {t})",
                   f"({s}.eq_ignore_ascii_case({self.sexpr(scope, 1)}.as_str()) as u8 as {t})",
                   f"{s}.chars().filter_map(|c| c.to_digit(10)).fold({lit}, |a, x| a.wrapping_mul(10).wrapping_add(x as {t}))",
                   f"({s}.chars().all(|c| c.is_ascii()) as u8 as {t})"]
        return rng.choice(choices)

    def text_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        mutable = [(n, True) for n, may in scope.strs if may]
        mscalars = [(text, t) for text, t, may in scope.scalars if may]
        if kind == "tlet":
            name = self.name("t")
            line = f"let mut {name}: String = lim({self.sexpr(scope, 2)});"
            scope.strs.append((name, True))
            return [line]
        if not scope.strs:
            return []
        if kind == "tset" and mutable:
            return [f"{rng.choice(mutable)[0]} = lim({self.sexpr(scope, 3)});"]
        if kind == "tmut" and mutable:
            s = rng.choice(mutable)[0]
            lines = ["{", f"    let at = {self.boundary(scope, s)};", f"    let more = lim({self.sexpr(scope, 2)});", f"    let ch = {self.char_literal()};"]
            options = [[f"{s}.push_str(&more);"], [f"{s}.push(ch);"], [f"{s}.insert(at, ch);"], [f"{s}.insert_str(at, &more);"],
                       [f"{s}.truncate(at);"], [f"if at < {s}.len() {{ let gone = {s}.remove(at); println!(\"removed {{:?}}\", gone); }}"],
                       [f"println!(\"popped {{:?}}\", {s}.pop());"], [f"{s}.clear();"], [f"{s}.retain(|c| c != ch);"],
                       [f"{s}.extend(more.chars().rev());"], [f"{s}.make_ascii_uppercase();"], [f"{s}.make_ascii_lowercase();"],
                       [f"let tail = {s}.split_off(at);", "println!(\"tail {:?}\", tail);"],
                       [f"{s}.replace_range(..at, &more);"], [f"let gone: String = {s}.drain(..at).collect();", "println!(\"drained {:?}\", gone);"],
                       [f"{s} += &more;"], [f"{s}.extend([ch, ch]);"]]
            return lines + self.nested(rng.choice(options)) + ["}"]
        if kind == "tint" and mscalars:
            text, t = rng.choice(mscalars)
            return [f"{text} = {self.string_int(scope, t, None, None, 2)};"]
        if kind == "tprint":
            lines = []
            for _ in range(rng.randint(1, 2)):
                s = rng.choice(scope.strs)[0]
                shape = rng.choice(["{}", "{:?}", "{:>12}|", "{:<12}|", "{:^12}|", "{:*^13}", "{:.3}", "{:8.2}|", "{:#?}", "{:?}", "{:10?}|"])
                lines.append(f'println!("pt{self.name("")} {shape}", {s});')
            return lines
        if kind == "tmatch":
            s = rng.choice(scope.strs)[0]
            targets = [(text, t) for text, t in mscalars]
            if not targets:
                return []
            text, t = rng.choice(targets)
            lines = [f"match {s}.as_str() {{", f"    \"hello world\" => {text} = {self.literal(t)},", f"    \"\" => {{}}",
                     f"    x if x.len() > 4 && x.starts_with('a') => {text} = {self.literal(t)},", f"    x if x.contains(',') => {text} = (x.len() as {t}),",
                     f"    _ => {text} = {text}.wrapping_add(1),", "}"]
            return lines
        if kind == "tchar":
            s = rng.choice(scope.strs)[0]
            targets = [(text, t) for text, t in mscalars]
            if not targets:
                return []
            text, t = rng.choice(targets)
            return [f"match {s}.chars().next() {{", f"    Some('a'..='m') => {text} = {self.literal(t)},",
                    f"    Some(c) if c.is_numeric() => {text} = (c.to_digit(10).unwrap_or(99) as {t}),",
                    f"    Some('\\u{{80}}'..) => {text} = ({s}.len() as {t}),", f"    Some(c) => {text} = (c as u32 as {t}),", "    None => {}", "}"]
        if kind == "tparse":
            s = rng.choice(scope.strs)[0]
            ty = rng.choice(["i8", "u8", "i32", "u32", "i64", "u64", "i128", "u128", "usize", "isize", "f64", "f32", "bool", "char"])
            show = "{:?}" if ty not in ("f64", "f32") else "{:?}"
            if ty in ("f64", "f32"):
                return [f"match {s}.trim().parse::<{ty}>() {{", f"    Ok(x) => println!(\"parsed {{}} {{:?}}\", fb{ty[1:]}(x), x),",
                        "    Err(e) => println!(\"parse error {:?} {}\", e, e),", "}"]
            return [f"match {s}.trim().parse::<{ty}>() {{", f"    Ok(x) => println!(\"parsed {{:?}}\", x),",
                    "    Err(e) => println!(\"parse error {:?} {}\", e, e),", "}"]
        return []

    def text_items(self):
        # A string that a loop makes longer in each round (`s + &s`) would double in each round of three nested loops.
        return ["fn lim(s: String) -> String {", "    if s.chars().count() > 48 { s.chars().take(24).collect() } else { s }", "}", ""]

    def text_main(self, scope):
        lines = []
        for _ in range(self.rng.randint(1, 3)):
            name = self.name("t")
            lines.append(f"let mut {name}: String = String::from({self.string_literal()});")
            scope.strs.append((name, True))
        return lines

    def text_final(self, scope):
        return [f'println!("{name} {{:?}}", {name});' for name, _ in scope.strs]

    # fmt

    def fmt_statement(self, kind, scope, depth, loops, ret):
        rng = self.rng
        places = [(text, t) for text, t, _ in scope.scalars]
        lines = []
        if kind == "fmt" and places:
            for _ in range(rng.randint(1, 3)):
                text, t = rng.choice(places)
                spec = rng.choice(INT_SPECS)
                lines.append(f'println!("fm{self.name("")} {spec}", {text});')
            if self.chance(0.3):
                text, t = rng.choice(places)
                lines.append(f'println!("fw{self.name("")} {{:>1$}}|{{0:<2$}}|{{0:^3$}}|", {text}, {rng.randint(0, 12)}, {rng.randint(0, 12)}, {rng.randint(0, 12)});')
            return lines
        if kind == "fmtc":
            items = []
            for name, t, length in scope.arrays:
                items.append(name)
                items.append(f"&{name}[..{rng.randint(0, length)}]")
            for name, t in scope.vecs:
                items += [name, f"{name}.iter().map(|x| Some(*x)).collect::<Vec<_>>()", f"{name}.chunks(2).collect::<Vec<_>>()"]
            if scope.scalars and scope.strs:
                a, b = rng.choice(scope.scalars)[0], rng.choice(scope.strs)[0]
                items += [f"({a}, {b}.len(), {b}.as_str())", f"Some({a})", f"Ok::<_, String>({a})", f"Err::<u8, _>({b}.clone())", f"({a}, ({a}, ()))"]
            elif scope.scalars:
                a = rng.choice(scope.scalars)[0]
                items += [f"({a}, true)", f"Some({a})", f"None::<{rng.choice(scope.scalars)[1]}>", f"({a}, ({a}, ()))", f"Ok::<_, ()>({a})"]
            for name, k, _ in scope.structs:
                items.append(name)
            for name, k, _ in scope.enums:
                items.append(name)
            if scope.scalars:
                a = rng.choice(scope.scalars)[0]
                items += [f"{a}..{a}.wrapping_add(3)", f"..={a}", f"Box::new({a})", f"std::rc::Rc::new({a})", f"std::cell::Cell::new({a})",
                          f"std::cell::RefCell::new({a})", f"vec![vec![{a}], vec![]]", f"std::num::Wrapping({a})"]
            if not items:
                return []
            for _ in range(rng.randint(1, 3)):
                spec = rng.choice(["{:?}", "{:?}", "{:#?}", "{:5?}", "{:<4?}|", "{:03?}", "{:x?}", "{:#x?}", "{:2?}"])
                lines.append(f'println!("fc{self.name("")} {spec}", {rng.choice(items)});')
            return lines
        if kind == "fmtb":
            c = self.char_literal()
            return [f'println!("fb{self.name("")} {{}} {{:?}} {{:>3}}| {{:?}} {{:?}} {{:5}}|", {c}, {c}, {c}, true, (), false);']
        return []
