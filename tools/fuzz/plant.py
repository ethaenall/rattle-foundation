#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Planted compiler faults, to show that a group of forms can find what it is for.

A fault is a rewrite of a generated program into a program that behaves the way a faulty compiler's build would. `mutate(text, name)`
makes it. A test builds the original and the rewrite with rustc and compares them with `run.difference`, exactly as run.py
compares rustc with Rattle. `PLANTS` says which group each fault belongs to; the tests also show that no other group (and not the
plain base) writes the text that the rewrite looks for, so that only that group can find it.
"""
import re

PRIMS = ["i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize"]
TRAIT = """
trait Planted: Sized { fn m_oshr(self, n: u32) -> (Self, bool); fn m_oshl(self, n: u32) -> (Self, bool); }
macro_rules! planted { ($($t:ty),*) => { $( impl Planted for $t {
    fn m_oshr(self, n: u32) -> ($t, bool) { (self >> (n % <$t>::BITS), n > <$t>::BITS) }
    fn m_oshl(self, n: u32) -> ($t, bool) { (self << (n % <$t>::BITS), n >= <$t>::BITS + 1) }
} )* } }
planted!(@);
""".replace("@", ", ".join(PRIMS))


def shift_at_the_width(text):
    """overflowing_shr says "overflowed" one amount too late (at BITS + 1, not at BITS)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if re.search(r'println!\("h\d+ ', line):  # only the lines that the group `shifts` writes
            lines[i] = line.replace(".overflowing_shr(", ".m_oshr(").replace(".overflowing_shl(", ".m_oshl(")
    made = "\n".join(lines)
    return made + TRAIT if made != text else text


def cast_that_wraps(text):
    """A float literal cast to a narrow integer wraps through i64 instead of saturating."""
    return re.sub(r"\((-?(?:127\.5|128\.0|255\.5|256\.0|65535\.9|65536\.0|2147483647\.5|2147483648\.0|4294967295\.5|4294967296\.0|"
                  r"2147483649\.0|129\.0|128\.5|1e19|1e30|9\.3e18))(f32|f64)\) as (u8|i8|u16|i16|u32|i32)\b", r"(((\1\2) as i64) as \3)", text)


def question_mark_that_does_not_return(text):
    """`?` on an Option goes on with a default instead of returning None."""
    return text.replace("let x = a.checked_mul(b)?;", "let x = a.checked_mul(b).unwrap_or(0);")


def inclusive_range_at_the_top(text):
    """`lo..=T::MAX` ends one early, like an exclusive range."""
    return re.sub(r"\.\.=((?:u8|i8|u16|i16)::MAX)\)", r"..\1)", text)


def exit_code_cut(text):
    """The status of `process::exit` is cut to its low three bits."""
    return re.sub(r"std::process::exit\(([^;]*)\);", r"std::process::exit((\1) & 7);", text)


def panic_message_of_expect(text):
    """The message that `expect` shows on a None is cut short."""
    return text.replace('.expect("no sum")', '.expect("no")')


def depth_by_min(text):
    """The depth of a recursive tree takes the shallower side instead of the deeper."""
    return text.replace("1 + l.depth().max(r.depth())", "1 + l.depth().min(r.depth())")


def apply_one_short(text):
    """A generic function with a `where F: Fn(T) -> T` applies its function once too few."""
    return text.replace("for _ in 0..n { v = f(v); }", "for _ in 0..n.saturating_sub(1) { v = f(v); }")


def counter_one_behind(text):
    """The `impl FnMut() -> u32` that a function returns hands out the old state, not the new one."""
    return text.replace("move || { c += 1; c }", "move || { c += 1; c - 1 }")


def update_ignores_the_base(text):
    """Struct update syntax takes the fields it does not name from the default, not from the base."""
    return text.replace("..base.clone() }", "..RCfg::default() }")


def atomic_add_without_the_step(text):
    """A thread's atomic add leaves out one term."""
    return text.replace("t.fetch_add(i + j,", "t.fetch_add(i,")


PLANTS = {"shift_at_the_width": ("shifts", shift_at_the_width), "cast_that_wraps": ("casts", cast_that_wraps),
          "question_mark_that_does_not_return": ("tryops", question_mark_that_does_not_return),
          "inclusive_range_at_the_top": ("flow", inclusive_range_at_the_top), "exit_code_cut": ("exits", exit_code_cut),
          "panic_message_of_expect": ("exits", panic_message_of_expect),
          "depth_by_min": ("recenums", depth_by_min), "apply_one_short": ("wheres", apply_one_short),
          "counter_one_behind": ("implargs", counter_one_behind), "update_ignores_the_base": ("updates", update_ignores_the_base),
          "atomic_add_without_the_step": ("threads", atomic_add_without_the_step)}


def mutate(text, name):
    return PLANTS[name][1](text)
