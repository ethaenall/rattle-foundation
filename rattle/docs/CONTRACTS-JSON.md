# Contracts as data

`cargo rattle contracts --message-format json` prints each function of a package with its signature and its contract, one JSON object on each line, for a tool that reads contracts. Without the option it prints them for a person. `rattle contract-list ROOT --crate-name NAME --output FILE`, with the options of the `interface` step, writes the list of one crate.

The list comes after macros are expanded, names are resolved and headers are checked. It reads no body and no file of `proofs/` or `specs/`, so it needs no proof kit, and it is the same whether the proofs pass, fail or aren't there. It says what a contract is, and never that it is proved: `cargo rattle status` says that.

Every line has `reason` and `version`. `version` is `1`. A reader skips a `reason` and a key that it doesn't know, and refuses a `version` that it doesn't know. The number changes when a key goes away or means something else, and not when one is added.

| `reason` | One line for |
|---|---|
| `crate` | each crate, before its other lines |
| `type` | each struct and enum that a signature names, or that a field of such a type names |
| `function` | each function |
| `error` | what the compiler refuses, as in [`prove`'s lines](../../stack/cargo-rattle/PROVE-JSON.md). Only `cargo rattle` writes it |
| `contracts-finished` | the end, with the number of `types`, `functions` and `clauses`. Without it, the list was cut off. `cargo rattle` adds `crates`, `errors`, `exit_status` and `message` |

A **place** is `{"file", "line", "column", "end_line", "end_column", "byte_start", "byte_end"}`. Lines and columns count from 1, and columns are characters. The bytes count from 0 in the file as it is on disk, so they cut the text out exactly. The end is always the first position after. What a macro wrote has the place of the macro's call.

A **type** is `{"written", "resolved"}`. `written` is the source's text, or `null` where nothing is written, as for `&self` or a missing `->`. `resolved` is what the compiler works with: aliases and imports are followed, a struct, an enum or a trait has its whole path, and lifetimes are left out. So `type u8 = u64;` gives `{"written":"u8","resolved":"u64"}`.

## `crate`

| Key | Holds |
|---|---|
| `crate`, `target`, `tests` | Its name, the target that it was read for, and whether the list has its tests |
| `marks`, `unconfined` | The marks of the whole crate, such as `never_panics` or `total(derives)`, and whether its functions may do any IO unless they say otherwise |
| `files` | Each source file that the compiler read, with its `path` and `module`, those of a `#[path]` too |
| `included_files` | The files that `include_str!` and `include_bytes!` read |
| `built_in_reads` | Each call of `include_str!`, `include_bytes!`, `include!`, `file!`, `line!`, `column!`, `module_path!`, `env!` or `option_env!`, with `macro`, `text` and `at`. Such a call can give something else in a copy of the crate. One in the rules of a `macro_rules!` is there once, and `in_rules_of` names that macro. A call that another crate's macro writes isn't there |
| `package`, `package_version`, `kind`, `settings` | Only from `cargo rattle`: `kind` is `lib` or `bin`, and `settings` are the crate's other keys in `Rattle.json`. There, not in a mark, a crate says that it or a module of it is left unproved: `"proved": false` or `"unproved": ["io-error"]` |

## `function`

| Key | Holds |
|---|---|
| `name`, `path` | `add`, and the compiler's own path, which no other function has. A method's names its `impl` |
| `at`, `body` | The place of the whole function with its attributes, and of its body with the braces. `body` is `null` if there is none or a macro wrote it |
| `header` | The text from its first word to its first clause or its body |
| `from_macro` | Whether a macro wrote it |
| `owner` | `null`, or the `impl` or trait that it is in: `kind`, `type` (the type that the `impl` is for) and `trait` |
| `visibility` | As written: `pub`, `pub(crate)`, `pub(super)`, `pub(in ..)`, or `private` for nothing. It is `null` for a method of a trait or of a trait's `impl`, which has none of its own |
| `exported` | Whether other crates can reach it. A `pub` function in a private module isn't exported |
| `test_only` | Whether only the test build has it |
| `async`, `unsafe`, `const`, `extern` | The first three are `true` or `false`, and `extern` is an ABI or `null` |
| `implementation` | `written`, `required` (by each `impl` of its trait), `foreign` (its contract is an axiom), `linked`, `intrinsic` or `system_call` |
| `marks` | Those written on it: `total`, `partial`, `never_panics`, `unconfined`. The crate's marks hold for it too, but `partial` takes back the crate's `total` |
| `generics` | Each type and const parameter with `name` and `kind`, and a const's `type`. Those of the `impl` or the trait come first |
| `bounds` | What the compiler assumes of them, wherever it is written, resolved: `T: core::clone::Clone` |
| `parameters` | Each with `name` (what a clause calls it, or `null` for a pattern), `pattern` as written, `mode` and `type`. `mode` is `value`, `shared` (a clause says `x.now`), `mutable` (`x.old` and `x.new`), `pinned` or `variadic` |
| `result` | A type. An `async` function's is what `.await` gives |
| `clauses` | Its contract, below |
| `contract_from` | `null`, or for a method of a trait's `impl` the path of the trait's method, whose clauses are its contract |
| `clauses_complete` | `false` if `clauses` lacks those of `contract_from`, since that trait is in a crate whose source wasn't read. `cargo rattle` knows the traits of the package's other crates and of the standard library |
| `antt` | Where its contract is in AnTT: `NAME-requires` and `NAME-ensures` in `module`, where `NAME` is `name` |

A **clause** has `kind` (`requires`, `ensures`, `ghost`, `total_if`, `panics_only_if`, `always`, `canceled`, `spec` or `for`), `name` or `null`, `text`, `values`, `starred`, `inherited` and `at`, from its keyword to its closing brace.

- `name` is `io` for `requires io`, `always io` and `ensures io`, which are about the function's system calls.
- `text` is what is between the braces, without the blanks at both ends. In a clause that a macro wrote, a `$name` stays, and `values` says what it stands for: `{"$most": "10"}`.
- `starred` is `true` for `requires*` and `ensures*`. Those say which raw memory the function takes and gives back. They are no fact about its arguments, so a tool that reads `text` as a plain condition has to leave them out.
- `inherited` is `true` for a clause of `contract_from`. Its `at` is in the trait, or `null` for the standard library's, and its names are the trait's: the `name` of each parameter is the trait's too.

## `type`

`name`, `path`, `kind` (`struct` or `enum`), `crate`, `at` (`null` in another crate), `visibility`, `exported` (`null` in another crate), `generics`, and `fields`, or for an enum `variants`, each with `name` and `fields`. A field has `name`, `visibility` and `type`. `hidden_fields` says that another crate's type has private fields, which aren't listed.

The others say what a clause sees of it. `has_ghost_fields` is `true`, `false`, or `null` for another crate's type with a `Model`, where it isn't known. `ghost_fields` has the `name`, `text` and `values` of each in this crate. `has_model` says whether there is an `impl Model`, and `model` is the text of its `ghost Value`, if that is in this crate. `owns` says that there is an `impl Owns`.

## What isn't in the list

- Closures, methods that an `impl` takes over from its trait unchanged, and functions that a derive makes with no text, such as `clone`. A derive that writes text, as `Debug` does, has `"from_macro": true`.
- What a `cfg` leaves out, since the list is of one build. `--tests` adds what only the test build has, with `"test_only": true`. `rattle contract-list` takes `--target x86_64-windows`.
- The rest of a type whose text has more than 65,536 bytes. It ends in `..`.

## Example

```rattle
type u8 = u64;

/// The number halfway between `a` and `b`, and how far it is from `a`.
#[total]
pub fn midpoint(a: u8, b: u8) -> (u8, u8)
    requires { a ≤ b }
    ensures lower { a ≤ result.0 }
{
    (a + (b - a) / 2, (b - a) / 2)
}
```

Its line, broken here so that it can be read:

```json
{"reason":"function","version":1,"name":"midpoint","path":"mid::midpoint",
 "at":{"file":"src/lib.rt","line":4,"column":1,"end_line":10,"end_column":2,"byte_start":88,"byte_end":239},
 "body":{"file":"src/lib.rt","line":8,"column":1,"end_line":10,"end_column":2,"byte_start":201,"byte_end":239},
 "header":"pub fn midpoint(a: u8, b: u8) -> (u8, u8)","from_macro":false,"owner":null,
 "visibility":"pub","exported":true,"test_only":false,
 "async":false,"unsafe":false,"const":false,"implementation":"written","extern":null,
 "marks":["total"],"generics":[],"bounds":[],
 "parameters":[
  {"name":"a","pattern":"a","mode":"value","type":{"written":"u8","resolved":"u64"}},
  {"name":"b","pattern":"b","mode":"value","type":{"written":"u8","resolved":"u64"}}],
 "result":{"written":"(u8, u8)","resolved":"(u64, u64)"},
 "clauses":[
  {"kind":"requires","name":null,"starred":false,"text":"a ≤ b","values":{},"inherited":false,
   "at":{"file":"src/lib.rt","line":6,"column":5,"end_line":6,"end_column":23,"byte_start":143,"byte_end":163}},
  {"kind":"ensures","name":"lower","starred":false,"text":"a ≤ result.0","values":{},"inherited":false,
   "at":{"file":"src/lib.rt","line":7,"column":5,"end_line":7,"end_column":35,"byte_start":168,"byte_end":200}}],
 "contract_from":null,"clauses_complete":true,"antt":{"module":"Rattle.mid.contracts","name":"midpoint"}}
```

[This list](../tests/unproved/contract_list/expected.jsonl) is the one of [a crate that has a function of every shape](../tests/unproved/contract_list/src/lib.rt). A test compares the two.
