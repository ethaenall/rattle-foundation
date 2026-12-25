# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for the cache that `prove` keeps between its runs (antt's cache folders, sealed).

The first layer uses the stand-in compiler of test_prove.py. Its theorem and verdict steps leave a cache
folder beside their output, as antt does, and read the one that `prove` has put there. So these tests show
what is put back, and when it is not: the seal, the compiler, the kit, the arguments, a damaged or planted
file, `--no-cache`. The second layer runs the real compiler, and only when $RATTLE_COMPILER names a package
that has a `prove/` folder. It shows that a verdict never rests on something stale: each way that an edit
can change what is true is made, and the answer of a run over the kept cache is compared with the answer of a
run from nothing, byte for byte. Each of these tests has a control in `Controls`: the fault planted in the
check itself, and the test that then fails.

Run: python3 -m unittest discover -s tests -v
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_build import write
from test_cargo_rattle import SCRIPT, cargo_rattle
from test_prove import Exec, ProveBase, seal


class CachingExec(Exec):
    """The stand-in compiler, which also behaves as antt does: it reads the folder `OUTPUT.cache` that is
    there before the step, and writes files into it."""

    def __init__(self):
        super().__init__()
        self.seen = []  # for each step with an output: (step, {file: bytes} of its cache folder before it ran)
        self.generation = 0

    def __call__(self, command, cwd, env, what):
        step = command[1]
        folder = None
        if step in ("theorem", "contracts", "typing", "verdict") and "--output" in command:
            folder = Path(command[command.index("--output") + 1] + ".cache")
            before = {}
            if folder.is_dir():
                for p in sorted(folder.rglob("*")):
                    if p.is_file():
                        before[p.relative_to(folder).as_posix()] = p.read_bytes()
            self.seen.append((step, Path(command[command.index("--output") + 1]).name, before))
        result = super().__call__(command, cwd, env, what)
        if folder is not None:
            self.generation += 1
            (folder / "records").mkdir(parents=True, exist_ok=True)
            # antt replaces a file and never writes into one: a new name for a new inode
            (folder / "module.oantt").write_bytes(b"module %d" % self.generation)
            (folder / "records" / "pack.oantt").write_bytes(b"pack %d" % self.generation)
        return result

    def restored(self, step=None):
        return [bool(before) for s, _, before in self.seen if step is None or s == step]


class CacheBase(ProveBase):
    def setUp(self):
        super().setUp()
        self.exec = CachingExec()
        patcher = mock.patch.object(cargo_rattle, "_prove_exec", self.exec)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.home = self.tmp / "home"
        self.store = self.home / ".cache" / "cargo-rattle" / cargo_rattle.PROVE_CACHE_LEAF

    def program(self, name="app"):
        return self.package(self.work / "p", {name: ("bin", ["std"], {})})

    def entries(self):
        found = []
        for project in sorted(self.store.glob("*")):
            found += [e for e in sorted(project.glob("*")) if e.is_dir() and ".new" not in e.name and ".old" not in e.name]
        return found

    def again(self, pkg, *extra):
        self.exec.seen.clear()
        status, out, err = self.prove(pkg, *extra)
        return status, err


class Keeping(CacheBase):
    def test_the_first_run_restores_nothing_and_keeps_a_cache_for_theorem_and_verdict(self):
        pkg = self.program()
        status, err = self.again(pkg)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.exec.restored(), [False, False, False])
        self.assertEqual(len(self.entries()), 3)  # the tests' theorem, the theorem, the verdict
        self.assertNotIn("Reused", err)
        self.assertNotIn("earlier run kept", err)
        self.assertNotIn("reused", json.loads((pkg / "target/prove/record.json").read_text()))

    def test_the_second_run_puts_the_kept_files_back_before_each_step(self):
        pkg = self.program()
        self.again(pkg)
        status, err = self.again(pkg)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.exec.restored(), [True, True, True])
        for _, _, before in self.exec.seen:
            self.assertEqual(sorted(before), ["module.oantt", "records/pack.oantt"])
        self.assertIn("Reused what antt kept of 3 steps", err)
        self.assertEqual(err.count("Reused"), 1)
        self.assertNotIn("took results that an earlier run kept", err)
        self.assertIn("--no-cache", err.split("Reused")[1])
        record = json.loads((pkg / "target/prove/record.json").read_text())
        self.assertEqual(record["reused"], 3)
        status, out, err = self.run_in(pkg, "status", "--compiler", str(self.compiler))
        self.assertIn("took the results of 3 steps from an earlier run", out)
        status, out, err = self.run_in(pkg, "status", "--json", "--compiler", str(self.compiler))
        self.assertEqual(json.loads(out)["reused_steps"], 3)

    def test_a_step_that_fails_still_keeps_what_antt_wrote_for_the_next_run(self):
        pkg = self.program()
        self.exec.fail_on = "theorem"
        status, err = self.again(pkg)
        self.assertNotEqual(status, 0)
        self.exec.fail_on = None
        status, err = self.again(pkg)
        self.assertEqual(status, 0, err)
        self.assertIn(True, self.exec.restored("theorem"))

    def test_a_step_that_crashes_keeps_nothing_and_loses_what_was_kept_for_it(self):
        # -9: killed by a signal, as by the out-of-memory killer. 134: a shell's word for SIGABRT, and 139 for
        # SIGSEGV; every status from 128 up is a crash, and 127 is not (see the next test).
        for crash in (-9, 128, 134, 139):
            with self.subTest(status=crash):
                pkg = self.program()
                self.again(pkg)
                self.exec.fail_on, self.exec.fail_status = "theorem", crash
                status, err = self.again(pkg)
                self.assertNotEqual(status, 0)
                self.assertIn("crashed", err)
                self.exec.fail_on = None
                status, err = self.again(pkg)
                self.assertEqual(status, 0, err)
                # the first theorem step (the tests') is the one that was cut off: nothing of it is put back
                self.assertEqual(self.exec.restored("theorem"), [False, True])

    def test_a_step_that_ends_with_127_is_a_refusal_and_not_a_crash(self):
        pkg = self.program()
        self.again(pkg)
        self.exec.fail_on, self.exec.fail_status = "theorem", 127
        status, err = self.again(pkg)
        self.assertNotEqual(status, 0)
        self.assertNotIn("crashed", err)

    def test_the_cache_is_in_the_users_folder_and_never_in_the_project(self):
        pkg = self.program()
        self.again(pkg)
        self.assertTrue(self.store.is_dir())
        self.assertEqual([p for p in pkg.rglob("*.oantt") if "target/prove/crates" not in p.as_posix()], [])

    def test_a_folder_of_the_user_that_leads_into_the_project_is_not_used(self):
        pkg = self.program()
        os.environ[cargo_rattle.RECORD_HOME_ENV] = str(pkg / "home")
        self.again(pkg)
        self.assertFalse((pkg / "home" / cargo_rattle.PROVE_CACHE_LEAF).exists())
        status, err = self.again(pkg)
        self.assertEqual(self.exec.restored(), [False, False, False])

    def test_clean_removes_it_but_clean_release_does_not(self):
        pkg = self.program()
        self.again(pkg)
        self.assertTrue(self.entries())
        self.run_in(pkg, "clean", "--release")
        self.assertTrue(self.entries())
        self.run_in(pkg, "clean")
        self.assertEqual(self.entries(), [])

    def test_another_project_does_not_see_it(self):
        pkg = self.program()
        self.again(pkg)
        other = self.package(self.work / "q", {"app": ("bin", ["std"], {})})
        self.again(other)
        self.assertEqual(self.exec.restored(), [False, False, False])

    def test_a_different_thread_count_still_finds_it(self):
        pkg = self.program()
        self.again(pkg, "-j", "2")
        self.again(pkg, "-j", "7")
        self.assertEqual(self.exec.restored(), [True, True, True])

    def test_it_works_where_a_file_cannot_be_linked_and_has_to_be_copied(self):
        pkg = self.program()
        with mock.patch.object(os, "link", side_effect=OSError("cross-device")):
            status, err = self.again(pkg)
            self.assertEqual(status, 0, err)
            self.assertNotIn("not kept", err)
            status, err = self.again(pkg)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.exec.restored(), [True, True, True])

    def test_a_copy_that_runs_out_of_room_leaves_no_half_copy_behind(self):
        pkg = self.program()
        copy = shutil.copyfile
        copied = []

        def copyfile(source, target, **how):
            if ".new-" in str(target) and copied:  # the second file of a copy does not fit
                raise OSError(28, "No space left on device")
            copied.append(target) if ".new-" in str(target) else None
            return copy(source, target, **how)
        with mock.patch.object(os, "link", side_effect=OSError("cross-device")), \
                mock.patch.object(shutil, "copyfile", copyfile):
            status, err = self.again(pkg)
        self.assertEqual(status, 0, err)  # a cache that is not kept never fails a proof
        self.assertIn("was not kept: No space left on device", err)
        self.assertEqual([p.name for p in self.store.rglob("*") if ".new-" in p.name or ".old-" in p.name], [])
        self.assertEqual(self.entries(), [])

    def test_what_a_killed_run_left_beside_an_entry_is_removed_a_day_later(self):
        pkg = self.program()
        self.again(pkg)
        entry = self.entries()[0]
        stale, fresh = Path(str(entry) + ".new-4242"), Path(str(entry) + ".old-4243")
        for left in (stale, fresh):
            (left / "files").mkdir(parents=True)
        long_ago = time.time() - 2 * 24 * 3600
        os.utime(stale, (long_ago, long_ago))
        self.again(pkg)
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())  # a run that is keeping at this moment

    def test_a_run_that_ends_in_a_refusal_after_the_verdict_leaves_no_proved_program(self):
        pkg = self.program()
        status, err = self.again(pkg)
        self.assertEqual(status, 0, err)
        self.assertTrue((pkg / "target/prove/bin/app").is_file())
        refusal = cargo_rattle.Refused("a file changed while the proof ran", 4)
        with mock.patch.object(cargo_rattle.Prove, "check_unedited", side_effect=refusal):
            status, err = self.again(pkg)
        self.assertEqual(status, 4, err)
        self.assertIn("changed while the proof ran", err)
        self.assertFalse((pkg / "target/prove/bin").exists())
        self.assertFalse((pkg / "target/prove/record.json").exists())

    def test_another_target_folder_still_finds_it(self):
        pkg = self.program()
        self.again(pkg)
        self.again(pkg, "--target-dir", str(self.tmp / "elsewhere"))
        self.assertEqual(self.exec.restored(), [True, True, True])


class NotUsed(CacheBase):
    def run_twice(self, change, *extra):
        pkg = self.program()
        self.again(pkg)
        change(pkg)
        return self.again(pkg, *extra)

    def test_no_cache_neither_uses_nor_keeps_one(self):
        pkg = self.program()
        self.again(pkg, "--no-cache")
        self.assertEqual(self.entries(), [])
        self.again(pkg)
        self.again(pkg, "--no-cache")
        self.assertEqual(self.exec.restored(), [False, False, False])

    def test_the_environment_can_turn_it_off(self):
        os.environ["CARGO_RATTLE_PROVE_CACHE"] = "0"
        pkg = self.program()
        self.again(pkg)
        self.assertEqual(self.entries(), [])

    def test_recheck_trusts_nothing_that_was_made_before(self):
        pkg = self.program()
        self.again(pkg)
        with mock.patch.object(cargo_rattle.Prove, "recheck_library", lambda job: None):
            self.again(pkg, "--recheck")
        self.assertEqual(self.exec.restored(), [False, False, False])

    def test_another_compiler_does_not_find_the_cache_of_the_first(self):
        def other(pkg):
            (self.compiler / cargo_rattle.compiler_names()[0]).write_bytes(b"another compiler")
            seal(self.compiler)
        self.run_twice(other)
        self.assertEqual(self.exec.restored(), [False, False, False])

    def test_another_proof_kit_does_not_find_it(self):
        def other(pkg):
            write(self.kit / "source/antt/lib/src/Lib.antt", "-- another logic\n")
            seal(self.compiler)
        self.run_twice(other)
        self.assertEqual(self.exec.restored(), [False, False, False])

    def test_a_result_made_under_one_step_limit_is_not_taken_under_another(self):
        # `prove` has no option for the limit yet (#340 adds one to `rattle`): this stands in for a step that
        # is called with `--step-limit N`, and shows that the argument is part of what names a kept result.
        limit = []
        real = cargo_rattle.Prove.common

        def common(job, *args, **kw):
            return real(job, *args, **kw) + (["--step-limit", limit[0]] if limit else [])
        patcher = mock.patch.object(cargo_rattle.Prove, "common", common)
        patcher.start()
        self.addCleanup(patcher.stop)
        pkg = self.program()

        def taken():
            self.again(pkg)
            return [r for s, n, r in self.exec.seen if s in ("theorem", "verdict")]
        taken()                                   # at the default: kept
        self.assertTrue(all(taken()))             # the same again: taken
        limit[:] = ["100000000"]
        self.assertFalse(any(taken()))            # another limit: nothing is taken
        self.assertTrue(all(taken()))             # and now that limit finds its own
        limit[:] = []
        self.assertFalse(any(taken()))            # back at the default: the entry of the raised one is not used

    def test_other_arguments_of_a_step_do_not_find_it(self):
        def other(pkg):  # a crate that the program now needs: its theorem is read with other arguments
            write(pkg / "crates/lib_a/src/lib.rt", "fn f() {}\n")
            data = json.loads((pkg / "Rattle.json").read_text())
            data["crates"]["lib_a"] = {"path": "crates/lib_a", "deps": ["std"]}
            data["crates"]["app"]["deps"] = ["std", "lib_a"]
            (pkg / "Rattle.json").write_text(json.dumps(data))
        status, err = self.run_twice(other)
        self.assertEqual(status, 0, err)
        seen = [(s, n, bool(b)) for s, n, b in self.exec.seen if n.startswith("app.")]
        self.assertTrue(seen)
        self.assertEqual([r for _, _, r in seen], [False] * len(seen))

    def test_a_cache_with_a_fault_of_antt_is_not_kept(self):
        pkg = self.program()
        original = self.exec.__call__.__func__

        def faulting(me, command, cwd, env, what):
            result = original(me, command, cwd, env, what)
            if "--output" in command and command[1] == "theorem":
                (Path(command[command.index("--output") + 1] + ".cache") / "fault").write_bytes(b"")
            return result
        with mock.patch.object(CachingExec, "__call__", faulting):
            self.again(pkg)
        # `keep` kept nothing of the step that antt left a fault in: no entry holds the fault file or its files
        self.assertEqual([p for p in self.store.rglob("fault")], [])
        self.assertEqual(len(self.entries()), 1)  # both theorem steps faulted; the verdict is kept
        self.again(pkg)
        self.assertEqual(self.exec.restored("theorem"), [False, False])


class Seal(CacheBase):
    """A kept cache is used only if it is exactly what was sealed. Each of these is a way to hand `prove`
    a cache that antt would believe, and that `prove` must not give it."""

    def symlink(self, source, link):
        try:
            os.symlink(source, link)
        except OSError:
            self.skipTest("no links here")

    def kept(self):
        pkg = self.program()
        self.again(pkg)
        entry = next(e for e in self.entries() if (e / "files" / "module.oantt").exists())
        return pkg, entry

    def assertNotRestored(self, pkg):
        status, err = self.again(pkg)
        self.assertEqual(status, 0, err)  # a refused cache is no error: the step runs from nothing
        self.assertFalse(all(self.exec.restored()), self.exec.restored())
        return err

    def test_a_flipped_byte_is_not_used_and_the_entry_is_removed(self):
        pkg, entry = self.kept()
        target = entry / "files" / "module.oantt"
        data = bytearray(target.read_bytes())
        data[3] ^= 1
        os.chmod(target, 0o644)
        target.write_bytes(bytes(data))
        self.assertNotRestored(pkg)
        self.assertFalse(any(b.get("module.oantt") == bytes(data) for _, _, b in self.exec.seen))

    def test_a_file_of_the_same_size_and_another_content_is_not_used(self):
        pkg, entry = self.kept()
        target = entry / "files" / "records" / "pack.oantt"
        size = target.stat().st_size
        target.write_bytes(b"x" * size)
        self.assertNotRestored(pkg)

    def test_a_missing_file_is_not_used(self):
        pkg, entry = self.kept()
        (entry / "files" / "records" / "pack.oantt").unlink()
        self.assertNotRestored(pkg)

    def test_an_added_file_is_not_used(self):
        pkg, entry = self.kept()
        write(entry / "files" / "forged.oantt", "a module that antt would believe")
        self.assertNotRestored(pkg)
        self.assertFalse(any("forged.oantt" in b for _, _, b in self.exec.seen))

    def test_a_link_in_place_of_a_file_is_not_used(self):
        pkg, entry = self.kept()
        target = entry / "files" / "module.oantt"
        outside = self.tmp / "outside"
        write(outside, "outside")
        target.unlink()
        self.symlink(outside, target)
        self.assertNotRestored(pkg)

    def test_a_seal_that_is_not_json_is_not_used(self):
        pkg, entry = self.kept()
        (entry / "seal.json").write_text("{not json", encoding="utf-8")
        self.assertNotRestored(pkg)

    def test_a_seal_for_other_files_is_not_used(self):
        pkg, entry = self.kept()
        seal_file = entry / "seal.json"
        data = json.loads(seal_file.read_text())
        data["files"]["module.oantt"][1] = "0" * 64
        seal_file.write_text(json.dumps(data))
        self.assertNotRestored(pkg)

    def test_a_seal_that_names_a_path_outside_is_not_used(self):
        pkg, entry = self.kept()
        seal_file = entry / "seal.json"
        data = json.loads(seal_file.read_text())
        data["files"]["../escape"] = [1, "0" * 64]
        seal_file.write_text(json.dumps(data))
        self.assertNotRestored(pkg)

    def test_a_seal_of_another_format_or_step_is_not_used(self):
        for key, value in (("format", 99), ("step", "verdict"), ("crate", "other"), ("context", "0" * 64)):
            pkg, entry = self.kept()
            seal_file = entry / "seal.json"
            data = json.loads(seal_file.read_text())
            data[key] = value
            seal_file.write_text(json.dumps(data))
            self.assertNotRestored(pkg)
            shutil.rmtree(self.store)
            shutil.rmtree(pkg)

    def test_the_cache_of_one_step_is_not_taken_for_another_steps(self):
        pkg, entry = self.kept()
        other = next(e for e in self.entries() if e != entry)
        shutil.rmtree(other)
        shutil.copytree(entry, other)
        self.assertNotRestored(pkg)

    def test_an_entry_that_is_a_link_is_not_used(self):
        pkg, entry = self.kept()
        moved = self.tmp / "moved"
        shutil.move(str(entry), str(moved))
        self.symlink(moved, entry)
        self.assertNotRestored(pkg)

    @unittest.skipUnless(hasattr(os, "geteuid"), "needs owners of files")
    def test_an_entry_that_others_can_write_is_not_used(self):
        pkg, entry = self.kept()
        os.chmod(entry, 0o777)
        self.assertNotRestored(pkg)


class Controls(CacheBase):
    """The check itself, with one fault planted, and the test of this file that then fails."""

    def planted(self, name, replacement):
        return mock.patch.object(cargo_rattle.ProveCache, name, replacement)

    def test_without_the_hash_check_a_flipped_byte_would_be_used(self):
        def blind(folder, names):  # takes the seal's word for each file
            seal = json.loads((entry / "seal.json").read_text())  # `folder` is the copy that the step gets
            return {n: seal["files"][n][1] for n in names}
        pkg = self.program()
        self.again(pkg)
        entry = next(e for e in self.entries() if (e / "files" / "module.oantt").exists())
        data = bytearray((entry / "files" / "module.oantt").read_bytes())
        data[3] ^= 1
        (entry / "files" / "module.oantt").write_bytes(bytes(data))
        with mock.patch.object(cargo_rattle, "_prove_cache_hashes", blind):
            self.again(pkg)
        self.assertIn(bytes(data), [b.get("module.oantt") for _, _, b in self.exec.seen])

    def test_without_the_context_a_changed_compiler_would_find_the_cache(self):
        pkg = self.program()
        self.again(pkg)
        (self.compiler / cargo_rattle.compiler_names()[0]).write_bytes(b"another compiler")
        seal(self.compiler)
        with self.planted("context", lambda me, argv, cwd: "fixed"), \
                mock.patch.object(cargo_rattle.ProveCache, "entry", lambda me, c, s: me.store / (c + s)):
            self.again(pkg)
            self.again(pkg)
        self.assertEqual(self.exec.restored(), [True, True, True])


# --- the real compiler ---------------------------------------------------------------------------------

REAL = os.environ.get("RATTLE_COMPILER")
HAS_KIT = bool(REAL) and (Path(REAL) / "prove" / "KIT.json").is_file()

HEAD = "// Copyright 2026 Open Rattle contributors\n// SPDX-License-Identifier: Apache-2.0\n"
ANTT = "-- Copyright 2026 Open Rattle contributors\n-- SPDX-License-Identifier: Apache-2.0\n"
AUTO = ANTT + "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"


def manifest(name, crates=None):
    crates = crates or {name: {"path": ".", "deps": ["std"]}}
    return json.dumps({"name": name, "version": "0.1.0", "crates": crates})


def spikes(count="cond (ltb limit x) 1 0", invariant="now.count + above now.limit now.x-iterator ≡ above now.limit now.readings.now",
           bound="now.count + length now.x-iterator ≤ length now.readings.now"):
    """A loop with an invariant and a spec: the proof is by hand, in proofs/Invariants.antt."""
    return {
        "Rattle.json": manifest("spikes"), ".gitignore": "target/\n",
        "src/main.rt": HEAD + """#[total]
pub fn count_above(readings: &[u32], limit: u32) -> usize
    ensures { result ≡ specs.above limit readings.now }
{
    let mut count = 0;
    for &x in readings {
        if x > limit {
            count += 1;
        }
    }
    count
}

#[total]
pub fn midpoint(a: u32, b: u32) -> u32
    requires { a ≤ b }
    ensures low { a ≤ result }
    ensures high { result ≤ b }
{
    a + (b - a) / 2
}

#[unconfined]
fn main() {
    let v = vec![5, 1, 9, 3];
    println!("{} {}", count_above(&v, 2), midpoint(2, 9));
}
""",
        "specs/Lib.antt": ANTT + """from Prim.Native.Nat use ℕ, ◌+◌
from RattleGenerated.Prelude use List, [], ◌∷◌, cond, ltb

abbrev pub above : ℕ → List ℕ → ℕ
above _ [] = 0
above limit (x ∷ rest) = %s + above limit rest
""" % count,
        "proofs/Lib.antt": AUTO,
        "proofs/Invariants.antt": ANTT + """from RattleGenerated.Prelude use ThisTarget
mod invariants ⦃this_target : ThisTarget⦄ where

from Rattle.spikes.crate.given use count_above-given
from Rattle.spikes.specs use above
from Prim.Native.Nat use ℕ, ◌+◌, ◌-◌, ◌≤◌
from native.List use length, take
from std.Path use ◌≡◌

abbrev pub count_above {𝓁} : count_above-given {𝓁, _}
count_above = record {
  loop-x = λ now. (%s) × (%s);
}
""" % (invariant, bound),
    }


def chain(low_ensures="a ≤ result", low_body="b", up_body="low(a, b)"):
    """A function that rests on the contract of the one it calls."""
    return {
        "Rattle.json": manifest("chain"), ".gitignore": "target/\n",
        "src/main.rt": HEAD + """#[total]
pub fn low(a: u32, b: u32) -> u32
    requires { a ≤ b }
    ensures { %s }
{
    %s
}

#[total]
pub fn up(a: u32, b: u32) -> u32
    requires { a ≤ b }
    ensures { a ≤ result }
{
    %s
}

#[unconfined]
fn main() {
    println!("{}", up(1, 2));
}
""" % (low_ensures, low_body, up_body),
        "specs/Lib.antt": ANTT + "from Prim.Native.Nat use ℕ\n\nabbrev pub zero : ℕ\nzero = 0\n",
        "proofs/Lib.antt": AUTO,
    }


def constants(limit="100", field="u8", cap_bound="100"):
    """A constant and a type that two functions rest on."""
    return {
        "Rattle.json": manifest("constants"), ".gitignore": "target/\n",
        "src/main.rt": HEAD + """const LIMIT: u32 = %s;

pub struct Small {
    v: %s,
}

#[total]
pub fn cap(x: u32) -> u32
    ensures { result ≤ %s }
{
    if x < LIMIT { x } else { LIMIT }
}

#[total]
pub fn widen(s: &Small) -> u32
    ensures { result ≤ 255 }
{
    s.v as u32
}

#[unconfined]
fn main() {
    println!("{}", cap(500));
}
""" % (limit, field, cap_bound),
        "specs/Lib.antt": ANTT + "from Prim.Native.Nat use ℕ\n\nabbrev pub zero : ℕ\nzero = 0\n",
        "proofs/Lib.antt": AUTO,
    }


def many(count=60, edit=None, variant=0, per=20):
    """`count` small functions in modules of `per`, as the generator of #16 makes them; function `edit` has a
    line more. Every third of ten calls the one three before it."""
    def caller(i):
        return i % 10 in (3, 6, 9)

    def kind(i):
        while caller(i):
            i -= 3
        return "low" if i % 4 in (0, 1) else "high"

    def fn(i):
        pre = ("let z = %d;\n    " % variant) if edit == i else ""
        head = "#[total]\npub fn f%d(a: u32, b: u32) -> u32\n    requires { a ≤ b }\n" % i
        if caller(i):
            j = i - 3
            path = "f%d" % j if i // per == j // per else "crate::m%d::f%d" % (j // per, j)
            post = "a ≤ result" if kind(j) == "low" else "result ≤ b"
            return head + "    ensures { %s }\n{\n    %s%s(a, b)\n}\n" % (post, pre, path)
        k = i % 4
        if k == 0:
            return head + "    ensures low { a ≤ result }\n    ensures high { result ≤ b }\n{\n    %sa + (b - a) / 2\n}\n" % pre
        if k == 1:
            return head + "    ensures { a ≤ result }\n{\n    %sif a < b { b } else { a }\n}\n" % pre
        if k == 2:
            return head + "    ensures { result ≤ b }\n{\n    %sb - (b - a)\n}\n" % pre
        return head + "    ensures { result ≤ b }\n{\n    %sif a < b { a } else { b }\n}\n" % pre

    modules = (count + per - 1) // per
    files = {"Rattle.json": manifest("many"), ".gitignore": "target/\n",
             "src/main.rt": HEAD + "".join("mod m%d;\n" % m for m in range(modules))
             + "\n#[unconfined]\nfn main() {\n    println!(\"{}\", m0::f0(1, 5));\n}\n",
             "specs/Lib.antt": ANTT + "from Prim.Native.Nat use ℕ\n\nabbrev pub zero : ℕ\nzero = 0\n",
             "proofs/Lib.antt": AUTO}
    for m in range(modules):
        files["src/m%d.rt" % m] = HEAD + "\n".join(fn(i) for i in range(m * per, min(count, (m + 1) * per)))
    return files


def two_crates(low_ensures="a ≤ result"):
    """A library and a program above it: the program rests on the contract of the library."""
    return {
        "Rattle.json": manifest("two", {"util": {"path": "crates/util", "deps": ["std"]},
                                        "app": {"path": "crates/app", "deps": ["std", "util"]}}),
        ".gitignore": "target/\n",
        "crates/util/src/lib.rt": HEAD + """#[total]
pub fn low(a: u32, b: u32) -> u32
    requires { a ≤ b }
    ensures { %s }
{
    b
}
""" % low_ensures,
        "crates/util/specs/Lib.antt": ANTT + "from Prim.Native.Nat use ℕ\n\nabbrev pub zero : ℕ\nzero = 0\n",
        "crates/util/proofs/Lib.antt": AUTO,
        "crates/app/src/main.rt": HEAD + """#[total]
pub fn up(a: u32, b: u32) -> u32
    requires { a ≤ b }
    ensures { a ≤ result }
{
    util::low(a, b)
}

#[unconfined]
fn main() {
    println!("{}", up(1, 2));
}
""",
        "crates/app/specs/Lib.antt": ANTT + "from Prim.Native.Nat use ℕ\n\nabbrev pub zero : ℕ\nzero = 0\n",
        "crates/app/proofs/Lib.antt": AUTO,
    }


def lay(folder, files):
    folder = Path(folder)
    if folder.exists():
        shutil.rmtree(folder)
    for rel, text in files.items():
        write(folder / rel, text)
    return folder


def relay(folder, files):
    """Writes `files` over the project in `folder`, and removes the files that `files` no longer has."""
    folder = Path(folder)
    for base, _, names in os.walk(folder):
        if "target" in Path(base).relative_to(folder).parts[:1]:
            continue
        for n in names:
            rel = (Path(base) / n).relative_to(folder).as_posix()
            if rel not in files and n != ".gitignore":
                (Path(base) / n).unlink()
    for rel, text in files.items():
        write(folder / rel, text)


OUTPUTS = ("bin/%s", "crates/%s/%s.verdict", "crates/%s/%s.theorem")


@unittest.skipUnless(HAS_KIT, "needs $RATTLE_COMPILER, a compiler package with a prove/ folder")
class Real(unittest.TestCase):
    """The real compiler. `warm` is a project that is proved again and again with one cache; `cold` is a copy
    of its files proved from nothing each time. Whatever an edit does, the two have to agree."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="prove-cache-")).resolve()
        cls.home = cls.root / "home"
        cls.home.mkdir(mode=0o700)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        self.n = getattr(Real, "_n", 0) + 1
        Real._n = self.n
        self.warm = self.root / ("warm%d" % self.n)
        self.cold = self.root / ("cold%d" % self.n)
        self.home = self.root / ("home%d" % self.n)
        self.home.mkdir(mode=0o700)

    def prove(self, folder, *extra, cache=True):
        env = dict(os.environ, CARGO_RATTLE_HOME=str(self.home), RATTLE_COMPILER=REAL)
        argv = [sys.executable, str(SCRIPT), "rattle", "prove"] + ([] if cache else ["--no-cache"]) + list(extra)
        done = subprocess.run(argv, cwd=str(folder), env=env, capture_output=True, text=True, timeout=3000)
        return done.returncode, done.stderr

    def hashes(self, folder, name):
        found = {}
        for pattern in OUTPUTS:
            path = Path(folder) / "target" / "prove" / (pattern % ((name,) * pattern.count("%s")))
            found[pattern] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        return found

    @staticmethod
    def named(folder):
        record = json.loads((Path(folder) / "target" / "prove" / "record.json").read_text(encoding="utf-8"))
        return {p: e["named"] for p, e in record["programs"].items()}

    @staticmethod
    def errors(text):
        """What the compiler said was wrong, without the paths of a run, its times and its notes."""
        lines = []
        for line in text.splitlines():
            if line.startswith(("error", "found ")) or line.lstrip().startswith(("-->", "goal ")):
                lines.append(line.replace("\\", "/"))
        return lines

    def both(self, files, name, *extra):
        """Prove `files` in `warm` (over what the earlier steps of this test left in the cache) and from
        nothing in `cold`, and say that the two agree: the same status, the same refusals, and, if it is
        proved, the same bytes of the program, the verdict and the theorem."""
        relay(self.warm, files)
        lay(self.cold, files)
        w_status, w_err = self.prove(self.warm, *extra)
        c_status, c_err = self.prove(self.cold, *extra, cache=False)
        self.assertEqual(w_status, c_status, "warm:\n%s\ncold:\n%s" % (w_err[-2000:], c_err[-2000:]))
        self.assertEqual(self.errors(w_err), self.errors(c_err))
        if w_status == 0:
            self.assertEqual(self.hashes(self.warm, name), self.hashes(self.cold, name))
            self.assertEqual(self.named(self.warm), self.named(self.cold))  # what `status` will believe
            self.assertIsNotNone(self.hashes(self.warm, name)[OUTPUTS[0]])
        return w_status, w_err

    def lay_warm(self, files):
        lay(self.warm, files)

    # -- the same answer as from nothing, on five crates
    def test_five_crates_give_the_bytes_of_a_run_from_nothing_after_an_edit(self):
        cases = [
            ("spikes", spikes(), [("a body", lambda f: f.update(
                {"src/main.rt": f["src/main.rt"].replace("a + (b - a) / 2", "let z = 3;\n    a + (b - a) / 2")}))]),
            ("chain", chain(), [("a body", lambda f: f.update(chain(up_body="let z = 3;\n    low(a, b)")))]),
            ("constants", constants(), [("a body", lambda f: f.update(
                {"src/main.rt": f["src/main.rt"].replace("if x < LIMIT", "let z = 1;\n    if x < LIMIT")}))]),
            ("many", many(), [("a body", lambda f: f.update(many(edit=33, variant=4)))]),
            ("two", two_crates(), [("a body", lambda f: f.update(
                {"crates/app/src/main.rt": f["crates/app/src/main.rt"].replace("util::low(a, b)", "let z = 2;\n    util::low(a, b)")}))]),
        ]
        for name, files, edits in cases:
            with self.subTest(crate=name):
                self.setUp()
                program = "app" if name == "two" else name
                self.lay_warm(files)
                self.assertEqual(self.both(files, program)[0], 0, name)
                for what, edit in edits:
                    files = dict(files)
                    edit(files)
                    status, err = self.both(files, program)
                    self.assertEqual(status, 0, "%s after %s: %s" % (name, what, err[-1500:]))
                    self.assertIn("Reused", err, name)

    # -- a verdict never rests on something stale: each way an edit changes what is true
    def refused_after(self, before, after, name, expect):
        """`before` proves; with the cache of that run in place, `after` has to be refused (as from nothing)."""
        self.lay_warm(before)
        self.assertEqual(self.both(before, name)[0], 0)
        status, err = self.both(after, name)
        self.assertNotEqual(status, 0, "a stale cache proved what is false:\n" + err[-2000:])
        self.assertTrue(any(expect in line for line in self.errors(err)) or expect in err, err[-1500:])

    def test_a_weaker_contract_of_a_callee_makes_the_caller_refused(self):
        self.refused_after(chain(), chain(low_ensures="result ≤ b"), "chain", "up")

    def test_a_weaker_contract_in_another_crate_makes_its_caller_refused(self):
        self.refused_after(two_crates(), two_crates(low_ensures="result ≤ b"), "app", "up")

    def test_a_changed_spec_makes_the_function_that_rests_on_it_refused(self):
        self.refused_after(spikes(), spikes(count="cond (ltb x limit) 1 0"), "spikes", "count_above")

    def test_a_proof_that_is_broken_in_a_function_whose_source_is_untouched_is_refused(self):
        self.refused_after(spikes(), spikes(invariant="now.count + above now.limit now.x-iterator ≡ above now.limit now.readings.now + 1"),
                           "spikes", "count_above")

    def test_a_changed_type_makes_the_function_that_rests_on_it_refused(self):
        self.refused_after(constants(), constants(field="u32"), "constants", "widen")

    def test_a_changed_constant_makes_the_function_that_rests_on_it_refused(self):
        self.refused_after(constants(), constants(limit="1000"), "constants", "cap")

    def test_a_broken_body_among_many_proved_ones_is_refused(self):
        before = many()
        after = dict(before)
        after["src/m1.rt"] = before["src/m1.rt"].replace("a + (b - a) / 2", "b + 1", 1)
        self.refused_after(before, after, "many", "m1-")

    def test_a_contract_that_is_made_false_in_one_function_is_refused_in_a_run_after_a_proved_one(self):
        before = many()
        self.lay_warm(before)
        self.assertEqual(self.both(before, "many")[0], 0)
        self.assertEqual(self.both(many(edit=5, variant=1), "many")[0], 0)
        after = many(edit=5, variant=2)
        after["src/m0.rt"] = after["src/m0.rt"].replace("ensures { a ≤ result }", "ensures { result ≤ a }", 1)
        status, err = self.both(after, "many")
        self.assertNotEqual(status, 0)

    # -- a damaged or forged entry gives no verdict of its own
    def kept_entries(self):
        return [p for p in (self.home / cargo_rattle.PROVE_CACHE_LEAF).rglob("seal.json")]

    def test_a_damaged_cache_gives_the_verdict_of_a_run_from_nothing(self):
        files = chain()
        self.lay_warm(files)
        self.assertEqual(self.both(files, "chain")[0], 0)
        seals = self.kept_entries()
        self.assertTrue(seals)
        for seal_file in seals:
            data = json.loads(seal_file.read_text())
            victim = sorted(data["files"], key=lambda r: -data["files"][r][0])[0]
            path = seal_file.parent / "files" / victim
            raw = bytearray(path.read_bytes())
            raw[len(raw) // 2] ^= 0x55
            path.write_bytes(bytes(raw))
        status, err = self.both(files, "chain")
        self.assertEqual(status, 0, err[-1500:])
        self.assertNotIn("Reused", err)

    def test_an_entry_of_a_true_program_with_a_seal_that_matches_does_not_make_a_false_one_proved(self):
        """What this holds: somebody who can write to the cache folder puts the files of a true program into the
        place of a false program's entry and writes a seal for them that is right (sizes and sha256 of exactly
        those files, the context of the false program's own entry). `prove` then believes the seal and gives the
        files to antt, so the seal protects nothing here. The test holds that antt keys its modules by content
        and checks the false program again, so that it is refused. If antt ever believes such files, this test
        fails, and the README's sentence, that whoever can write to the folder can change what it says, is the
        only protection left."""
        true_files, false_files = chain(), chain(low_ensures="result ≤ b")
        self.lay_warm(true_files)
        self.assertEqual(self.both(true_files, "chain")[0], 0)
        stolen = {p.parent.name: p for p in self.kept_entries()}
        # a second project (another path) that a clone has brought: its entry is overwritten from the first
        other = self.root / ("clone%d" % self.n)
        lay(other, false_files)
        self.assertNotEqual(self.prove(other)[0], 0)
        forged = 0
        for seal_file in self.kept_entries():
            theirs = stolen.get(seal_file.parent.name)
            if theirs is None or theirs == seal_file:
                continue
            own = json.loads(seal_file.read_text())
            taken = json.loads(theirs.read_text())
            shutil.rmtree(seal_file.parent / "files")
            shutil.copytree(theirs.parent / "files", seal_file.parent / "files")
            own["files"] = taken["files"]  # the seal that matches the files that were put there
            seal_file.write_text(json.dumps(own, sort_keys=True), encoding="utf-8")
            forged += 1
        self.assertTrue(forged, "nothing was forged")
        status, err = self.prove(other)
        self.assertNotEqual(status, 0, "a forged cache with a matching seal made a false program proved:\n" + err[-1500:])


if __name__ == "__main__":
    unittest.main()
