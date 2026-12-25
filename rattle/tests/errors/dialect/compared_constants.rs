// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

// These constants hold a part with a written `==`, a function pointer or a NaN, which a pattern can't compare.

#[derive(Clone, Copy)]
struct Written(u8);

impl PartialEq for Written {
    fn eq(&self, _: &Written) -> bool {
        true
    }
}

#[derive(PartialEq, Clone, Copy)]
struct Holds(Written);

const HOLDS: Holds = Holds(Written(1));

#[derive(PartialEq, Clone, Copy)]
struct Calls {
    call: fn(u8) -> Option<u8>,
    size: u8,
}

const CALLS: Calls = Calls { call: Some, size: 1 };
const COPY: (u8, Calls) = (2, CALLS);

fn written(value: Holds) -> bool {
    matches!(value, HOLDS)
}

fn pointer(value: Calls) -> bool {
    matches!(value, CALLS)
}

fn through_another(value: (u8, Calls)) -> bool {
    matches!(value, COPY)
}

#[derive(PartialEq, Clone, Copy)]
enum Mark {
    Written(Written),
    Plain,
}

const MARKS: &[Mark] = &[Mark::Plain, Mark::Written(Written(2))];

fn in_a_slice(value: &[Mark]) -> bool {
    matches!(value, MARKS)
}

const NOTHING: f64 = f64::NAN;

#[derive(PartialEq, Clone, Copy)]
struct Size {
    width: f32,
}

const UNKNOWN: Size = Size { width: f32::NAN };

fn not_a_number(value: f64) -> bool {
    matches!(value, NOTHING)
}

fn above_nothing(value: f64) -> bool {
    matches!(value, NOTHING..)
}

fn in_a_field(value: Size) -> bool {
    matches!(value, UNKNOWN)
}

const BEHIND: Option<&'static f32> = Some(&f32::NAN);

fn behind_a_reference(value: Option<&f32>) -> bool {
    matches!(value, BEHIND)
}
