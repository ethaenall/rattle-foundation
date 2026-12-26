-- SPDX-License-Identifier: Apache-2.0
import A64

/-! Run a batch of linked instruction images through A64.step. The driver
compares the outputs with its reference calculations and observations from
a processor. This file only runs the model, never the input as native code.

The first line in each direction is A64CHECK 1. Each P count pc word ...
has count rows of I x0 x1 nzcv sp fp lr. Each answer is O program case x0 x1
nzcv sp fp lr pc steps. The two indices start at one. END programs
cases steps completes a successful run.
End each line with LF or CRLF. Numbers are unsigned decimal. NZCV occupies the low four bits.
Limit a batch to 512 programs, 4096 cases per program and 131072 total. -/

set_option autoImplicit false
open A64

private def fields (line : String) : List String :=
  if line.utf8ByteSize > 8192 || !line.endsWith "\n" then [] else
    ((line.dropSuffix "\n").dropSuffix "\r").toString.splitOn " "

private def number (s : String) : IO Nat := do
  unless s.utf8ByteSize ≤ 20 && s.toList.all Char.isDigit do
    throw (IO.userError "expected an unsigned decimal integer")
  let some n := s.toNat? | throw (IO.userError "missing number")
  unless n < 2^64 do throw (IO.userError "number exceeds 64 bits")
  return n

private structure Image where
  pc : Nat
  words : Array (BitVec 32)

private def Image.fetch (image : Image) (addr : Nat) : Option (BitVec 32) := do
  guard (addr ≥ image.pc && addr % 4 == 0)
  image.words[(addr - image.pc) / 4]?

private def program (line : String) : IO (Nat × Image) := do
  let "P" :: size :: start :: code := fields line | throw (IO.userError "expected program")
  let count ← number size
  let pc ← number start
  unless count > 0 && count ≤ 4096 do throw (IO.userError "invalid case count")
  -- At most 32 six-word frames, 16 conditional pairs and one final RET.
  unless 0 < code.length && code.length ≤ 225 &&
      pc % 4 == 0 && pc + 4 * code.length ≤ 2^64 do
    throw (IO.userError "invalid instruction image")
  let mut words := #[]
  for token in code do
    let n ← number token
    let w := BitVec.ofNat 32 n
    unless n < 2^32 && (decode w).isSome do throw (IO.userError "invalid instruction")
    words := words.push w
  return (count, ⟨pc, words⟩)

private def inputState (image : Image) (line : String) : IO State := do
  let ["I", a, b, f, sp, fp, lr] := fields line | throw (IO.userError "expected input")
  let x ← number a
  let y ← number b
  let flags ← number f
  let stack ← number sp
  let frame ← number fp
  let link ← number lr
  unless flags < 16 && stack % 16 == 0 && link % 4 == 0 && (image.fetch link).isNone do
    throw (IO.userError "invalid flags, stack alignment or return address")
  return {
    regs := fun i => BitVec.ofNat 64 (match i.val with
      | 0 => x | 1 => y | 29 => frame | 30 => link | _ => 0)
    pc := BitVec.ofNat 64 image.pc
    sp := BitVec.ofNat 64 stack
    flags := { n := flags.testBit 3, z := flags.testBit 2,
               c := flags.testBit 1, v := flags.testBit 0 }
    code := image.fetch
    mem := fun _ => none }

-- Each image is acyclic. A nested RET goes back into the same image.
-- Only RET X30 to the original link can finish the top-level call.
private def run (image : Image) (initial : State) : IO (State × Nat) := do
  let mut s := initial
  for i in [:image.words.size] do
    let some t := step s | throw (IO.userError "model step failed")
    if t.pc == initial.regs 30 then
      unless s.code s.pc.toNat == some 0xd65f03c0 do
        throw (IO.userError "reached the return address without RET X30")
      return (t, i + 1)
    s := t
  throw (IO.userError "no return within the instruction bound")

private def output (programIndex caseIndex : Nat) (s : State) (steps : Nat) : String :=
  let flags := (if s.flags.n then 8 else 0) + (if s.flags.z then 4 else 0) +
               (if s.flags.c then 2 else 0) + (if s.flags.v then 1 else 0)
  s!"O {programIndex} {caseIndex} {(s.regs 0).toNat} {(s.regs 1).toNat} {flags} {s.sp.toNat} " ++
    s!"{(s.regs 29).toNat} {(s.regs 30).toNat} {s.pc.toNat} {steps}"

def main : IO Unit := do
  let input ← IO.getStdin
  unless fields (← input.getLine) == ["A64CHECK", "1"] do
    throw (IO.userError "expected A64CHECK 1")
  IO.println "A64CHECK 1"
  let mut programs := 0
  let mut cases := 0
  let mut steps := 0
  repeat
    let header ← input.getLine
    if header.isEmpty then break
    let (count, image) ← program header
    unless programs < 512 && cases + count ≤ 131072 do
      throw (IO.userError "batch limit exceeded")
    programs := programs + 1
    for i in [:count] do
      try
        let (result, n) ← run image (← inputState image (← input.getLine))
        IO.println (output programs (i + 1) result n)
        steps := steps + n
        cases := cases + 1
      catch e =>
        throw (IO.userError s!"program {programs}, case {i + 1}: {e}")
  if cases == 0 then throw (IO.userError "no inputs")
  IO.println s!"END {programs} {cases} {steps}"
