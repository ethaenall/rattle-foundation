# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle status`: each word for a function, and the ways to look proved
without being proved (a verdict that is old, a foreign function behind a dependency, a setting
that `prove` refuses, an attribute that only looks like a claim). No compiler is started.

Run: python3 -m unittest discover -s tests -v
"""

import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from test_cargo_rattle import cargo_rattle, run_cargo_rattle
from test_build import make_compiler
from test_prove import Exec, ProveBase, make_kit, seal
from unittest import mock

# One function of each kind: it states a contract, it states none, it is foreign. A test, a
# comment and a string hold text that looks like functions and must not be listed.
APP = '''\
//! fn from_a_doc() {}
extern "C" {
    fn getpid() -> i32;
}

pub fn double(x: u8) -> u8
    requires { x < 128 }
    ensures { result ≡ x + x }
{
    // fn from_a_comment() {}
    let _text = "fn from_a_string() {}";
    x + x
}

pub fn plain() {}

#[total]
fn marked() {}

#[cfg(test)]
mod tests {
    #[test]
    fn it_runs() {}
}
'''


def write_package(folder, crates, files):
    """A package: CRATES is {name: entry}, FILES {path: text}."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Rattle.json").write_text(json.dumps(
        {"name": "app", "version": "0.1.0", "crates": crates}), encoding="utf-8")
    for path, text in files.items():
        file = folder / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")


def exports_json(names):
    """What the theorem step writes into the module of a crate's source: an `interface` line that
    lists the spelling of each function (and, here as there, of things that are not functions)."""
    items = [{"fixity": None, "global": i, "pub": True, "spelling": n, "unfoldable": True}
             for i, n in enumerate(names)]
    return json.dumps({"derived": [], "exports": items, "globals": [], "modules": [], "takes": 1, "uses": []})


class Writer(Exec):
    """The stand-in for the steps, which also writes what the theorem step writes of a crate's source: the
    list of the functions that the compiler saw. `exports` is {crate: [spelling, ...]}, and a crate that it
    does not name gets what the scan finds (the compiler saw everything), unless it is None."""

    def __init__(self):
        super().__init__()
        self.exports = {}
        self.cache_for = lambda crate: True  # False: no list is written for this crate

    def __call__(self, command, cwd, env, what):
        result = super().__call__(command, cwd, env, what)
        if command[1] == "theorem" and "--tests" not in command and result[0] == 0:
            crate = command[command.index("--crate-name") + 1]
            output = Path(command[command.index("--output") + 1])
            names = self.exports.get(crate, "scan")
            if names == "scan":
                project = cargo_rattle.load_project(type("A", (), {"manifest_path": str(Path(cwd) / "Rattle.json")})())
                c = project.crates[crate]
                scan = cargo_rattle._scan_crate(c, c.folder if cargo_rattle._under(c.root, c.folder) else c.root.parent)
                names = [f.spelling for f in scan.functions if f.kind != "foreign"]
            if names is not None:
                cache = Path(str(output) + ".cache")
                cache.mkdir(exist_ok=True)
                (cache / ("Rattle-%s-crate-src.oantt" % crate)).write_bytes(
                    b"--@ module x\n--@ interface " + exports_json(names).encode() + b"\n--@ digest x\nbody\x00\xff")
        return result


class StatusTests(ProveBase):
    """The package is in self.dir. A verdict is made by `prove` itself (its steps are a stand-in), so
    the record that `status` reads is the one that `prove` writes."""

    def setUp(self):
        super().setUp()
        self.exec = Writer()
        patcher = mock.patch.object(cargo_rattle, "_prove_exec", self.exec)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = self.work / "pkg"
        self.dir.mkdir()

    def stored(self):
        """The record that `status` believes: in the user's folder, sealed with the project's path."""
        folder, _ = cargo_rattle._record_folder(self.project_of(self.dir))
        return folder and folder / cargo_rattle._record_name(cargo_rattle._project_key(self.dir))

    def project_of(self, folder):
        return mock.Mock(folder=Path(folder))

    def stored_record(self):
        return json.loads(self.stored().read_text(encoding="utf-8"))["record"]

    @staticmethod
    def put(file, data):
        """Bytes into a kept record by hand, in the mode that `prove` gives it (a umask must not matter)."""
        Path(file).write_bytes(data)
        if hasattr(os, "chmod"):
            os.chmod(file, 0o600)

    def keep(self, record, folder=None):
        """Writes RECORD as a whole kept record of the project (so only its contents are in question)."""
        folder = folder or self.dir
        self.assertIsNone(cargo_rattle._keep_record(self.project_of(folder), record))

    def status(self, *argv):
        code, out, err = run_cargo_rattle("status", "--manifest-path", str(self.dir / "Rattle.json"),
                                          "--compiler", str(self.compiler), *argv)
        self.assertEqual(code, 0, err)
        return out

    def report(self):
        return json.loads(self.status("--json"))

    def states(self):
        return {f["name"]: f["state"] for c in self.report()["crates"] for f in c["functions"]}

    def verdict(self):
        code, _, err = self.prove(self.dir)
        self.assertEqual(code, 0, err)

    def edit(self, rel, text, keep_time=True):
        """Write text into a file of the package, and give it the time that it had (what `cp -p`,
        `tar x` and `git stash` do), or leave the new one."""
        path = self.dir / rel
        before = path.stat() if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if keep_time and before is not None:
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        return path

    def proved_count(self):
        s = self.report()["summary"]
        return s["proved"] + s["proved-up-to"]

    def program(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {"src/main.rt": APP})

    def test_each_kind_of_function_has_its_word_and_no_verdict_means_unproved(self):
        self.program()
        self.assertEqual(self.states(), {
            "app::getpid": "foreign", "app::double": "unproved", "app::plain": "no-contract",
            "app::marked": "unproved"})
        report = self.report()
        self.assertEqual(report["format"], 1)
        self.assertEqual(report["summary"], {"proved": 0, "proved-up-to": 0, "unproved": 2,
                                             "no-contract": 1, "foreign": 1, "not-compiled": 0,
                                             "tests": 1})
        self.assertEqual([a["name"] for a in report["assumptions"]], ["app::getpid"])
        self.assertEqual(report["assumptions"][0]["abi"], "C")

    def test_text_in_comments_strings_and_tests_is_not_a_function(self):
        self.program()
        text = self.status()
        for name in ("from_a_doc", "from_a_comment", "from_a_string", "it_runs"):
            self.assertNotIn(name, text)
        self.assertIn("1 #[test] functions are not counted", text)

    def test_the_listing_never_says_a_function_was_only_tested(self):
        self.program()
        self.assertNotIn("tested", self.status().lower().replace("#[test]", ""))

    def test_a_fresh_verdict_proves_what_states_a_contract_up_to_the_foreign_contract(self):
        self.program()
        self.verdict()
        self.assertEqual(self.states(), {
            "app::getpid": "foreign", "app::double": "proved-up-to", "app::plain": "no-contract",
            "app::marked": "proved-up-to"})
        text = self.status()
        self.assertIn("up to app::getpid", text)
        self.assertIn("assumed, not proved:", text)
        self.assertIn("THREAT_MODEL.md", text)

    def test_with_nothing_foreign_a_fresh_verdict_gives_proved(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}},
                      {"src/main.rt": "#[total]\nfn main() {}\nfn quiet() {}\n"})
        self.verdict()
        self.assertEqual(self.states(), {"app::main": "proved", "app::quiet": "no-contract"})

    def test_an_axiom_behind_a_dependency_makes_the_program_proved_only_up_to_it(self):
        write_package(self.dir, {
            "app": {"path": ".", "deps": ["std", "sys"]},
            "sys": {"path": "sys", "deps": ["std"]}}, {
            "src/main.rt": "#[total]\nfn main() {}\n",
            "sys/src/lib.rt": 'unsafe extern "C" {\n    pub fn getpid() -> i32;\n}\n'})
        self.verdict()
        report = self.report()
        self.assertEqual(report["crates"][-1]["functions"][0]["state"], "proved-up-to")
        self.assertEqual(report["crates"][-1]["functions"][0]["up_to"], ["sys::getpid"])
        self.assertEqual(report["assumptions"][0]["crate"], "sys")
        # the dependency's own functions are listed on request
        self.assertIn("sys::getpid", [f["name"] for c in json.loads(self.status("--json", "--all"))
                                      ["crates"] for f in c["functions"]])

    def test_a_setting_that_prove_refuses_keeps_a_fresh_verdict_from_counting(self):
        write_package(self.dir, {
            "app": {"path": ".", "deps": ["std", "lib"]},
            "lib": {"path": "lib", "deps": ["std"]}}, {
            "src/main.rt": "#[total]\nfn main() {}\n",
            "lib/src/lib.rt": "#[total]\npub fn f() {}\n"})
        self.verdict()
        self.assertEqual(self.report()["summary"]["proved"], 2)
        manifest = json.loads((self.dir / "Rattle.json").read_text(encoding="utf-8"))
        manifest["crates"]["lib"]["proved"] = False  # `prove` would now refuse: the verdict is of before
        (self.dir / "Rattle.json").write_text(json.dumps(manifest), encoding="utf-8")
        report = self.report()
        self.assertEqual(report["summary"]["proved"], 0)
        self.assertEqual(report["crates"][-1]["state"], "unproved")
        self.assertIn("sets `proved`", report["crates"][-1]["why"])

    def test_a_library_alone_is_not_proved_without_a_program_that_covers_it(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}},
                      {"src/lib.rt": "#[total]\npub fn f() {}\n"})
        self.assertEqual(self.states(), {"app::f": "unproved"})
        self.assertIn("a library alone is not enough", self.status())

    def test_an_attribute_that_looks_like_a_claim_changes_nothing_and_says_so(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {
            "src/main.rt": "#[trusted]\n#[verified]\npub fn sneaky() {}\n"})
        self.verdict()
        report = self.report()
        function = report["crates"][0]["functions"][0]
        self.assertEqual(function["state"], "no-contract")
        self.assertEqual(len(function["notes"]), 2)
        self.assertIn("proves nothing", function["notes"][0])

    def test_functions_of_modules_impls_and_a_second_file_are_found(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {
            "src/main.rt": "mod inner {\n    pub fn one() {}\n}\nmod other;\n"
                           "impl<T> Thing<T> {\n    fn method(&self) {}\n    fn bare(&self);\n}\n"
                           "fn generic<F: Fn(u8) -> u8>(f: F) where F: Copy {}\n",
            "src/other.rt": "pub fn two() {}\n"})
        self.assertEqual(sorted(self.states()), [
            "app::Thing::method", "app::generic", "app::inner::one", "app::other::two"])

    def test_a_crate_default_mark_is_a_contract_and_partial_cancels_total(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {
            "src/main.rt": "#![total]\nfn a() {}\n#[partial]\nfn b() {}\n"})
        self.assertEqual(self.states(), {"app::a": "unproved", "app::b": "no-contract"})

    def test_macros_are_counted_and_said_not_listed(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {
            "src/main.rt": "macro_rules! m { () => { fn made() {} } }\nm!();\nfn f() {}\n"})
        self.assertEqual(self.report()["crates"][0]["macros"], 2)
        self.assertIn("may write functions that are not listed", self.status())

    def test_a_file_that_a_mod_names_and_is_missing_is_said(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}},
                      {"src/main.rt": "mod gone;\nfn f() {}\n"})
        self.assertIn("no file for `mod gone;`", self.status())

    def test_the_end_of_a_build_says_three_lines_and_no_function_is_called_proved(self):
        self.program()
        args = type("Args", (), {"manifest_path": str(self.dir / "Rattle.json"),
                                 "target_dir": None})()
        project = cargo_rattle.load_project(args)
        lines = cargo_rattle.status_lines(cargo_rattle.status_report(project, self.dir / "target"))
        self.assertEqual(len(lines), 3)
        self.assertIn("0 proved by `cargo rattle prove`, 2 with a contract that no proof covers, "
                      "1 with no contract, 1 foreign", lines[0])
        self.assertIn("1 foreign function (app::getpid)", lines[1])
        self.assertIn("THREAT_MODEL.md", lines[1])
        self.assertIn("cargo rattle status", lines[2])
        self.assertTrue(all("nothing was proved" not in line for line in lines))

    def test_it_is_quick_on_a_large_crate(self):
        body = "".join("pub fn f%d(x: u8) -> u8 requires { x < 9 } { x }\n" % i for i in range(3000))
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {"src/main.rt": body})
        started = time.monotonic()
        self.assertEqual(len(self.states()), 3000)
        self.assertLess(time.monotonic() - started, 5.0)

    # --- a verdict counts by the contents of the files, never by their times

    def stand(self):
        """A program above a library, proved: what the record tests start from."""
        write_package(self.dir, {
            "app": {"path": ".", "deps": ["std", "base"]},
            "base": {"path": "base", "deps": ["std"]}}, {
            "src/main.rt": "#[total]\nfn main() {}\nfn quiet() {}\n",
            "specs/Lib.antt": "-- specs\n",
            "base/src/lib.rt": "#[total]\npub fn f() {}\n"})
        self.verdict()
        self.assertEqual(self.states()["app::main"], "proved")

    def assert_unproved(self, why):
        report = self.report()
        self.assertEqual(report["summary"]["proved"] + report["summary"]["proved-up-to"], 0, report)
        self.assertIn(why, "\n".join(c["why"] for c in report["crates"]))
        return report

    def assert_needs_linux(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", True):
            report, text = self.report(), self.status()
        self.assertEqual(report["summary"]["proved"] + report["summary"]["proved-up-to"], 0, report)
        for crate in report["crates"]:
            self.assertEqual(crate["state"], "unproved", crate)
            self.assertIn("proofs need Linux", crate["why"])
        self.assertNotIn("cargo rattle prove", text)
        self.assertNotIn("record", text)

    def test_on_windows_each_crate_says_that_proofs_need_linux(self):
        write_package(self.dir, {
            "app": {"path": ".", "deps": ["std"]},
            "base": {"path": "base", "deps": ["std"]},
            "odd": {"path": "odd", "deps": ["std"], "axioms": True}}, {
            "src/main.rt": "fn main() {}", "base/src/lib.rt": "pub fn f() {}",
            "odd/src/lib.rt": "pub fn g() {}"})
        self.assert_needs_linux()

    def test_on_windows_a_verdict_brought_from_linux_does_not_count(self):
        self.stand()
        self.assert_needs_linux()

    def test_prove_records_the_sum_of_what_it_read_and_of_its_tools(self):
        self.stand()
        record = self.stored_record()
        self.assertEqual(json.loads((self.dir / "target/prove/record.json").read_text(encoding="utf-8")), record)
        entry = record["programs"]["app"]
        self.assertEqual(sorted(entry["files"]), ["app:specs/Lib.antt", "app:src/main.rt",
                                                  "base:src/lib.rt"])
        self.assertEqual(entry["files"]["app:src/main.rt"], hashlib.sha256(
            (self.dir / "src/main.rt").read_bytes()).hexdigest())
        self.assertEqual(entry["verdict"], hashlib.sha256(
            (self.dir / "target/prove/bin/app").read_bytes()).hexdigest())
        self.assertEqual(sorted(entry["crates"]), ["app", "base"])
        self.assertIn("manifest:Rattle.json", entry["manifests"])
        self.assertEqual(record["compiler_sha256"], hashlib.sha256(
            (self.compiler / cargo_rattle.compiler_names()[0]).read_bytes()).hexdigest())
        self.assertEqual(record["kit_sha256"], hashlib.sha256(
            (self.kit / "KIT.json").read_bytes()).hexdigest())

    def test_no_record_is_written_unless_every_verdict_exists(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {"src/main.rt": "fn main() {}\n"})
        self.exec.fail_on = "verdict"
        code, _, _ = self.prove(self.dir)
        self.assertNotEqual(code, 0)
        self.assertFalse((self.dir / "target/prove/record.json").exists())
        self.assertFalse(self.stored() and self.stored().exists())
        seen = []
        self.exec.fail_on = None
        self.exec.after = lambda n: seen.append((self.dir / "target/prove/record.json").exists())
        self.verdict()
        self.assertEqual(seen, [False] * 5)
        self.assertTrue((self.dir / "target/prove/record.json").is_file())

    def test_a_source_edited_with_its_old_time_restored_is_unproved(self):
        self.stand()
        verdict_time = (self.dir / "target/prove/bin/app").stat().st_mtime_ns
        path = self.edit("src/main.rt", "#[total]\nfn main() { loop {} }\nfn quiet() {}\n")
        self.assertLess(path.stat().st_mtime_ns, verdict_time)
        self.assert_unproved("`src/main.rt` of the crate `app` changed after the proof")

    def test_an_edit_in_the_same_tick_as_the_verdict_is_unproved(self):
        self.stand()
        verdict = (self.dir / "target/prove/bin/app").stat()
        path = self.edit("src/main.rt", "#[total]\nfn main() { loop {} }\n", keep_time=False)
        os.utime(path, ns=(verdict.st_atime_ns, verdict.st_mtime_ns))
        self.assert_unproved("`src/main.rt` of the crate `app` changed")

    def test_a_dependency_edited_is_unproved_whatever_its_time(self):
        self.stand()
        self.edit("base/src/lib.rt", "#[total]\npub fn f() { loop {} }\n")
        report = self.assert_unproved("`src/lib.rt` of the crate `base` changed")
        self.assertIn("the program `app` over it", report["crates"][0]["why"])

    def test_a_file_added_is_unproved(self):
        self.stand()
        self.edit("proofs/Extra.antt", "-- a proof\n")
        self.assert_unproved("`proofs/Extra.antt` of the crate `app` was added")

    def test_a_file_removed_is_unproved(self):
        self.stand()
        (self.dir / "specs/Lib.antt").unlink()
        self.assert_unproved("`specs/Lib.antt` of the crate `app` was removed")

    def test_a_manifest_edited_is_unproved(self):
        self.stand()
        manifest = json.loads((self.dir / "Rattle.json").read_text(encoding="utf-8"))
        manifest["crates"]["app"]["large"] = True  # a setting that `prove` takes, but that it did not have
        before = (self.dir / "Rattle.json").stat()
        (self.dir / "Rattle.json").write_text(json.dumps(manifest), encoding="utf-8")
        os.utime(self.dir / "Rattle.json", ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assert_unproved("`Rattle.json` changed after the proof")

    def test_an_edit_while_prove_runs_gives_no_verdict_and_stays_unproved(self):
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {"src/main.rt": "#[total]\nfn main() {}\n"})
        self.exec.after = lambda n: n == 2 and (self.dir / "src/main.rt").write_text(
            "#[total]\nfn main() { loop {} }\n", encoding="utf-8")
        code, _, err = self.prove(self.dir)  # the proof read a copy: it would speak of text that is gone
        self.assertEqual(code, 4, err)
        self.assertIn("src/main.rt changed while the proof ran", err)
        self.assertNotIn("proved", self.states().values())

    def test_touching_or_copying_with_other_times_changes_nothing(self):
        self.stand()
        future = time.time() + 3600
        for rel in ("src/main.rt", "specs/Lib.antt", "base/src/lib.rt", "Rattle.json"):
            os.utime(self.dir / rel, (future, future))
        self.assertEqual(self.states()["app::main"], "proved")

    def test_a_compiler_replaced_after_the_proof_is_unproved(self):
        self.stand()
        exe = self.compiler / cargo_rattle.compiler_names()[0]
        exe.write_bytes(b"another compiler")
        seal(self.compiler)  # a kit that is made for this one: whole, and still not the one that proved
        self.assert_unproved("is not the one that proved it")

    def test_a_compiler_of_the_same_size_and_time_but_other_bytes_is_unproved(self):
        self.stand()
        exe = self.compiler / cargo_rattle.compiler_names()[0]
        was = exe.stat()
        data = exe.read_bytes()
        self.assertNotEqual(data, bytes(reversed(data)))
        exe.write_bytes(bytes(reversed(data)))
        self.assertEqual(exe.stat().st_size, was.st_size)
        os.utime(exe, ns=(was.st_atime_ns, was.st_mtime_ns))
        seal(self.compiler)  # a kit that is made for this one: whole, and still not the one that proved
        os.utime(exe, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.assertEqual(exe.stat().st_mtime_ns, was.st_mtime_ns)
        self.assert_unproved("is not the one that proved it")

    def test_a_proof_kit_replaced_after_the_proof_is_unproved(self):
        self.stand()
        (self.kit / "prebuilt/library/core/core.contracts").write_bytes(b"another contract")
        seal(self.compiler)
        self.assert_unproved("proof kit")

    def test_a_proof_kit_with_a_file_changed_is_not_taken_on_its_listing(self):
        self.stand()
        (self.kit / "prebuilt/library/core/core.contracts").write_bytes(b"another contract")
        self.assert_unproved("cannot be used")

    def test_no_compiler_to_check_against_means_unproved(self):
        self.stand()
        code, out, err = run_cargo_rattle("status", "--json", "--manifest-path", str(self.dir / "Rattle.json"))
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(report["summary"]["proved"], 0)
        self.assertIn("no compiler was found", report["crates"][-1]["why"])

    def test_a_record_cut_short_or_damaged_or_missing_is_unproved(self):
        self.stand()
        file = self.stored()
        whole = file.read_bytes()
        for broken in (whole[:len(whole) // 2], b"", b"[]", b"{}", whole.replace(b'"format": 1', b'"format": 2'),
                       whole.replace(b'"verdict"', b'"verdit"'), b"\xff\xfe"):
            self.put(file, broken)
            self.assert_unproved("damaged, cut short")
        file.unlink()
        self.assert_unproved("not proved here: run `cargo rattle prove`")
        self.put(file, whole)
        self.assertEqual(self.states()["app::main"], "proved")

    def test_a_record_with_a_sum_cut_short_is_damaged(self):
        self.stand()
        record = self.stored_record()
        record["programs"]["app"]["files"]["app:src/main.rt"] = record["programs"]["app"]["files"]["app:src/main.rt"][:30]
        self.keep(record)
        self.assert_unproved("damaged, cut short")

    # --- what `status` believes is kept in the user's folder, never in the project

    def forge_clone(self):
        """The attack: a proof of one text, then a copy of the project with its `target/` whose source says
        something else and whose record has the right sums of its own files. Returns the clone's folder."""
        self.stand()
        clone = self.work / "clone"
        shutil.copytree(self.dir, clone)
        text = "#[total]\nfn main() { loop {} }\nfn quiet() {}\n"
        (clone / "src/main.rt").write_bytes(text.encode())
        file = clone / "target/prove/record.json"
        record = json.loads(file.read_text(encoding="utf-8"))
        record["programs"]["app"]["files"]["app:src/main.rt"] = hashlib.sha256(text.encode()).hexdigest()
        file.write_text(json.dumps(record), encoding="utf-8")
        return clone

    def status_of(self, folder, *argv):
        code, out, err = run_cargo_rattle("status", "--json", "--manifest-path", str(Path(folder) / "Rattle.json"),
                                          "--compiler", str(self.compiler), *argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def says_not_proved_here(self, folder):
        report = self.status_of(folder)
        self.assertEqual(report["summary"]["proved"] + report["summary"]["proved-up-to"], 0, report)
        self.assertIn(cargo_rattle.NOT_PROVED_HERE, "\n".join(c["why"] for c in report["crates"]))

    def test_a_record_that_the_project_brings_never_counts(self):
        clone = self.forge_clone()
        self.says_not_proved_here(clone)

    def test_a_copy_of_the_project_with_its_record_is_not_proved_here(self):
        self.stand()
        clone = self.work / "copy"
        shutil.copytree(self.dir, clone)
        self.says_not_proved_here(clone)
        self.assertEqual(self.states()["app::main"], "proved")  # the original still stands

    def test_a_project_moved_to_another_path_is_not_proved_here(self):
        self.stand()
        moved = self.work / "moved"
        self.dir.rename(moved)
        self.says_not_proved_here(moved)

    def test_a_kept_record_copied_from_another_project_is_refused(self):
        self.stand()
        clone = self.work / "clone"
        shutil.copytree(self.dir, clone)
        folder, _ = cargo_rattle._record_folder(self.project_of(self.dir))
        theirs = folder / cargo_rattle._record_name(cargo_rattle._project_key(clone))
        self.put(theirs, self.stored().read_bytes())
        report = self.status_of(clone)
        self.assertEqual(report["summary"]["proved"], 0, report)
        self.assertIn("not this project's", "\n".join(c["why"] for c in report["crates"]))

    def test_a_kept_record_edited_by_hand_is_refused(self):
        self.stand()
        file = self.stored()
        data = json.loads(file.read_text(encoding="utf-8"))
        data["record"]["programs"]["app"]["files"]["app:src/main.rt"] = "0" * 64
        self.put(file, json.dumps(data).encode())
        self.assert_unproved("not this project's")

    def test_the_kept_record_is_private_to_the_user(self):
        self.stand()
        if hasattr(os, "geteuid"):
            self.assertEqual(self.stored().parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.stored().stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.stored().parent.name, "proved")

    def test_a_link_in_the_users_folder_is_refused(self):
        self.stand()
        file = self.stored()
        copy = file.with_name("elsewhere")
        self.put(copy, file.read_bytes())
        file.unlink()
        try:
            file.symlink_to(copy)
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        self.assert_unproved("is a link or not a plain file")
        file.unlink()
        copy.rename(file)
        self.assertEqual(self.states()["app::main"], "proved")
        folder = file.parent
        real = folder.with_name("real")
        folder.rename(real)
        folder.symlink_to(real, target_is_directory=True)
        self.assert_unproved("is a link or not a plain folder")

    @unittest.skipUnless(hasattr(os, "geteuid"), "owners and modes are those of POSIX")
    def test_a_record_of_another_user_or_open_to_writes_is_refused(self):
        self.stand()
        file = self.stored()
        with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            self.assert_unproved("belongs to another user")
        os.chmod(file, 0o666)
        self.assert_unproved("can be written by others")
        os.chmod(file, 0o600)
        os.chmod(file.parent, 0o777)
        self.assert_unproved("can be written by others")
        os.chmod(file.parent, 0o700)
        self.assertEqual(self.states()["app::main"], "proved")

    def test_a_folder_of_records_that_leads_into_the_project_is_never_used(self):
        self.stand()
        inside = self.dir / "target" / "home"
        with mock.patch.dict(os.environ, {"CARGO_RATTLE_HOME": str(inside)}):
            code, _, err = self.prove(self.dir)
            self.assertEqual(code, 0, err)
            self.assertIn("leads into the project", err)
            self.assertFalse(inside.exists())
            self.assert_unproved("leads into the project")
        with mock.patch.dict(os.environ, {"CARGO_RATTLE_HOME": "relative/home"}):
            self.assert_unproved("not an absolute path")

    def test_a_named_folder_keeps_the_proof_across_jobs(self):
        home = self.tmp / "ci-home"
        with mock.patch.dict(os.environ, {"CARGO_RATTLE_HOME": str(home)}):
            self.stand()
            self.assertTrue((home / "proved").is_dir())
            self.assertEqual(self.states()["app::main"], "proved")
        self.assert_unproved(cargo_rattle.NOT_PROVED_HERE)  # the default folder holds no record of it

    def test_a_proof_that_stops_leaves_no_old_record_standing(self):
        self.stand()
        self.edit("src/main.rt", "#[total]\nfn main() {}\nfn quiet() {}\n// more\n", keep_time=False)
        self.exec.fail_on = "verdict"
        code, _, _ = self.prove(self.dir)
        self.assertNotEqual(code, 0)
        self.assertFalse(self.stored().exists())
        self.assert_unproved(cargo_rattle.NOT_PROVED_HERE)

    def test_the_folder_is_taken_from_the_system_and_windows_paths_are_one_key(self):
        import ntpath
        folder = self.tmp / "Proj"
        self.assertEqual(cargo_rattle._project_key(folder, ntpath.normcase),
                         cargo_rattle._project_key(Path(str(folder).upper()), ntpath.normcase))
        self.assertNotEqual(cargo_rattle._project_key(folder), cargo_rattle._project_key(self.tmp / "Proj2"))
        env = {"XDG_CACHE_HOME": str(self.tmp / "xdg"), "LOCALAPPDATA": str(self.tmp / "local")}
        project = self.project_of(self.work / "p")
        with mock.patch.dict(os.environ, env):
            with mock.patch.object(cargo_rattle, "IS_WINDOWS", True):
                self.assertIsNone(cargo_rattle._keep_record(project, {}))
                self.assertTrue((self.tmp / "local" / "cargo-rattle" / "proved").is_dir())
            with mock.patch.object(cargo_rattle, "IS_WINDOWS", False):
                self.assertIsNone(cargo_rattle._keep_record(project, {}))
                self.assertTrue((self.tmp / "xdg" / "cargo-rattle" / "proved").is_dir())
        self.assertEqual(cargo_rattle._record_folder(project), (None, cargo_rattle.NOT_PROVED_HERE))

    def test_a_compiler_that_the_project_names_is_not_taken_for_the_one_that_proved(self):
        self.stand()
        other = make_compiler(self.tmp / "other-compiler")
        exe = other / cargo_rattle.compiler_names()[0]
        exe.write_bytes(exe.read_bytes() + b"\n# another compiler\n")
        make_kit(other)
        with mock.patch.dict(os.environ, {"RATTLE_COMPILER": str(other)}):
            code, out, err = run_cargo_rattle("status", "--json", "--manifest-path", str(self.dir / "Rattle.json"))
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(report["summary"]["proved"], 0, report)
        self.assertIn("is not the one that proved it", "\n".join(c["why"] for c in report["crates"]))

    def test_a_source_saved_while_the_proof_runs_is_refused_and_nothing_is_recorded_as_proved(self):
        old = b"#[total]\nfn main() {}\n"
        for step in (1, 2, 4):  # from the first step to the last one
            with self.subTest(step=step):
                shutil.rmtree(self.dir, ignore_errors=True)
                self.dir.mkdir()
                self.exec.calls.clear()
                write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {"src/main.rt": old.decode()})
                (self.dir / "src/main.rt").write_bytes(old)
                self.exec.after = lambda n: n == step and (self.dir / "src/main.rt").write_bytes(
                    b"#[total]\nfn main() { loop {} }\n")
                code, _, err = self.prove(self.dir)
                self.exec.after = None
                self.assertNotEqual((self.dir / "src/main.rt").read_bytes(), old)  # it was saved in the proof
                self.assertEqual(code, 4, err)  # the proof refuses: a file changed while it ran
                self.assertIn("changed while the proof ran", err)
                stored = self.stored()
                self.assertFalse(stored and stored.exists())  # nothing is kept as proved
                self.assert_unproved(cargo_rattle.NOT_PROVED_HERE)

    def test_a_manifest_saved_after_it_was_read_is_recorded_as_it_was_read(self):
        self.stand()
        manifest = self.dir / "Rattle.json"
        read = manifest.read_bytes()
        saved = []

        def save(project):  # the proof has read the manifest; now it is saved again, with another text
            manifest.write_bytes(read + b"\n\n")
            saved.append(True)

        with mock.patch.object(cargo_rattle, "_forget_record", save):
            self.verdict()
        self.assertTrue(saved)
        sums = self.stored_record()["programs"]["app"]["manifests"]
        self.assertEqual(sums["manifest:Rattle.json"], hashlib.sha256(read).hexdigest())
        self.assert_unproved("`Rattle.json` changed after the proof")

    def test_without_a_home_folder_the_proof_stands_and_status_says_why(self):
        with mock.patch.object(Path, "home", side_effect=RuntimeError("Could not determine home directory.")):
            write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}}, {"src/main.rt": "#[total]\nfn main() {}\n"})
            code, out, err = self.prove(self.dir)
            self.assertEqual(code, 0, err)
            self.assertNotIn("Traceback", err)
            self.assertIn("has no place to remember this proof", err)
            self.assertIn("CARGO_RATTLE_HOME", err)
            self.assertTrue((self.dir / "target/prove/bin/app").is_file())
            report = self.status_of(self.dir)
            self.assertEqual(report["summary"]["proved"], 0, report)
            why = "\n".join(c["why"] for c in report["crates"])
            self.assertIn("not proved here", why)
            self.assertIn("no home folder", why)
        with mock.patch.dict(os.environ, {"CARGO_RATTLE_HOME": str(self.tmp / "named")}):
            self.assertEqual(self.prove(self.dir)[0], 0)  # one folder named by the user is enough
            self.assertEqual(self.states()["app::main"], "proved")

    def test_a_record_without_features_stands_for_no_features_only(self):
        self.stand()
        file = self.dir / "target/prove/record.json"
        record = json.loads(file.read_text(encoding="utf-8"))
        del record["programs"]["app"]["features"]
        file.write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(self.states()["app::main"], "proved")
        manifest = self.dir / "Rattle.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["features"] = {"default": ["fast"], "fast": []}
        manifest.write_text(json.dumps(data), encoding="utf-8")
        # the manifest is one of the proved files, so write its new sum into the old record
        for key in list(record["programs"]["app"]["manifests"]):
            path = self.dir / "Rattle.json"
            if key.endswith("Rattle.json"):
                record["programs"]["app"]["manifests"][key] = cargo_rattle._hash_file(path)
        file.write_text(json.dumps(record), encoding="utf-8")
        self.assert_unproved("the features of `app` differ")

    def test_a_verdict_file_replaced_is_unproved(self):
        self.stand()
        (self.dir / "target/prove/bin/app").write_bytes(b"not the verdict")
        self.assert_unproved("is not the verdict that the proof made")

    def test_a_record_of_another_program_does_not_cover_this_one(self):
        self.stand()
        record = self.stored_record()
        record["programs"]["other"] = record["programs"].pop("app")
        self.keep(record)
        self.assert_unproved("made no verdict of this program")

    def test_the_build_summary_counts_what_the_record_vouches_for(self):
        self.stand()
        args = type("Args", (), {"manifest_path": str(self.dir / "Rattle.json"), "target_dir": None,
                                 "compiler": str(self.compiler)})()
        project = cargo_rattle.load_project(args)
        lines = cargo_rattle.status_lines(cargo_rattle.status_report(project, self.dir / "target",
                                                                     compiler=args.compiler))
        self.assertIn(": 2 proved by", lines[0])
        self.edit("src/main.rt", "#[total]\nfn main() { loop {} }\n")
        lines = cargo_rattle.status_lines(cargo_rattle.status_report(project, self.dir / "target",
                                                                     compiler=args.compiler))
        self.assertIn(": 0 proved by", lines[0])

    # --- `proved` comes only from what the proof names

    GOOD = "#[total]\nfn good() -> u8 ensures { result \u2261 1 } { 1 }\n"

    def trap(self, files, exports="scan"):
        """A program of src/main.rt with `good` and FILES, proved with a theorem step that names EXPORTS
        (a list as the real compiler wrote it, or None for no list). Returns {function: state}."""
        crate = {"app": {"path": ".", "deps": ["std"]}}
        write_package(self.dir, crate, dict({"src/main.rt": self.GOOD + "#[unconfined]\nfn main() {}\n"}, **files))
        if exports != "scan":
            self.exec.exports = {"app": exports}
        self.verdict()
        return self.states()

    def test_a_function_under_a_module_file_with_cfg_that_is_off_is_not_compiled(self):
        # real run: the proof named `good` and `main` only, and the false `total` of `ghostly` was never seen
        states = self.trap({"src/main.rt": self.GOOD + "mod m;\n#[unconfined]\nfn main() {}\n",
                            "src/m.rs": "#![cfg(any())]\n#[total]\npub fn ghostly() { loop {} }\n"},
                           ["good", "main", "main-string-0"])
        self.assertEqual(states, {"app::good": "proved", "app::main": "no-contract",
                                  "app::m::ghostly": "not-compiled"})
        self.assertIn("1 not compiled", self.status())

    def test_cfg_on_a_function_cfg_attr_and_twins_are_never_proved(self):
        states = self.trap({"src/main.rt": self.GOOD + "mod m;\n#[unconfined]\nfn main() {}\n",
                            "src/m.rs": "#[cfg(any())]\npub fn off() { loop {} }\n"
                                        "#[cfg_attr(any(), inline)]\npub fn attr() {}\n"
                                        "#[cfg(any())]\n#[total]\npub fn twin() { loop {} }\n"
                                        "#[cfg(not(any()))]\npub fn twin() {}\n"},
                           ["good", "main", "m-attr", "m-twin"])
        self.assertEqual(states["app::m::off"], "not-compiled")
        self.assertEqual(states["app::good"], "proved")
        report = self.report()
        notes = {f["name"]: f["notes"] for c in report["crates"] for f in c["functions"]}
        self.assertTrue(any("cfg_attr" in n for n in notes["app::m::attr"]), notes)
        twins = [f for c in report["crates"] for f in c["functions"] if f["name"] == "app::m::twin"]
        self.assertEqual(len(twins), 2)
        for twin in twins:  # which of the two the compiler read is not known
            self.assertNotEqual(twin["state"], "proved")
            self.assertTrue(any("spelled `m-twin` too" in n for n in twin["notes"]), twin)

    def test_a_function_that_the_proof_does_not_name_is_not_proved_whatever_the_scan_says(self):
        states = self.trap({"src/main.rt": self.GOOD + self.GOOD.replace("good", "unseen")
                            + "#[unconfined]\nfn main() {}\n"}, ["good", "main"])
        self.assertEqual(states["app::good"], "proved")
        self.assertEqual(states["app::unseen"], "unproved")
        self.assertIn("the proof names no function `unseen`", self.status())

    def test_with_no_list_from_the_compiler_only_a_function_with_no_doubt_is_proved(self):
        states = self.trap({"src/main.rt": self.GOOD + "mod m;\n#[unconfined]\nfn main() {}\n",
                            "src/m.rs": "#[cfg(any())]\npub fn off() {}\n"}, None)
        self.assertEqual(states["app::good"], "proved")
        self.assertEqual(states["app::m::off"], "no-contract")
        record = self.stored_record()
        self.assertIsNone(record["programs"]["app"]["named"])

    def test_a_path_attribute_is_never_taken_even_when_the_name_is_listed(self):
        states = self.trap({"src/main.rt": self.GOOD + '#[path = "other.rt"]\nmod m;\n'
                            "#[unconfined]\nfn main() {}\n",
                            "src/m.rt": "#[total]\npub fn here() ensures { result \u2261 1 } { 1 }\n"},
                           ["good", "main", "m-here"])
        self.assertEqual(states["app::m::here"], "unproved")
        self.assertIn("path", self.status())

    def test_a_function_that_a_macro_writes_is_not_listed_and_the_crate_says_so(self):
        # real run: the compiler named `made` and `inner-zz`; the scan does not see them, so it says nothing of them
        states = self.trap({"src/main.rt": self.GOOD + "macro_rules! m { () => { fn made() {} } }\nm!();\n"
                            "#[unconfined]\nfn main() {}\n"}, ["good", "main", "made", "inner-zz"])
        self.assertEqual(sorted(states), ["app::good", "app::main"])
        self.assertEqual(self.report()["crates"][0]["macros"], 2)

    def test_a_file_no_mod_names_a_tests_folder_and_a_nested_function_are_not_listed(self):
        states = self.trap({"src/extra.rt": "#[total]\npub fn orphan() { loop {} }\n",
                            "tests/a.rt": "#[total]\nfn in_tests() { loop {} }\n",
                            "src/main.rt": self.GOOD + "fn outer() {\n    #[total]\n    fn nested() {}\n}\n"
                            "#[unconfined]\nfn main() {}\n"},
                           ["good", "main", "outer", "outer-block-1-nested"])
        self.assertEqual(sorted(states), ["app::good", "app::main", "app::outer"])

    def test_a_trait_method_with_and_without_an_override_an_unused_impl_and_an_uncalled_generic(self):
        # real run: all of these were named, and a wrong override or a false generic contract was refused
        text = (self.GOOD + "mod inner {\n    #[total]\n    pub fn one() -> u8 ensures { result \u2261 1 } { 1 }\n}\n"
                "trait Tr {\n    #[total]\n    fn dflt(&self) -> u8 ensures { result \u2261 1 } { 1 }\n"
                "    #[total]\n    fn over(&self) -> u8 ensures { result \u2261 1 } { 1 }\n}\n"
                "struct Used;\nstruct Never;\nimpl Tr for Used {\n    fn over(&self) -> u8 { 1 }\n}\n"
                "impl Never {\n    #[total]\n    fn lonely(&self) -> u8 ensures { result \u2261 3 } { 3 }\n}\n"
                "#[total]\nfn generic<T>(x: T) -> T ensures { result \u2261 x } { x }\n"
                "#[unconfined]\nfn main() {}\n")
        states = self.trap({"src/main.rt": text}, ["Tr-dflt", "Tr-over", "generic", "good", "impl-Never-lonely",
                                                    "impl-Tr-for-Used-over", "inner-one", "main"])
        self.assertEqual(states, {
            "app::good": "proved", "app::inner::one": "proved", "app::Tr::dflt": "proved",
            "app::Tr::over": "proved", "app::Used::over": "no-contract", "app::Never::lonely": "proved",
            "app::generic": "proved", "app::main": "no-contract"})
        notes = {f["name"]: f["notes"] for c in self.report()["crates"] for f in c["functions"]}
        self.assertIn("trait's impl", " ".join(notes["app::Used::over"]))

    def test_the_names_that_the_proof_gave_are_part_of_the_record_and_a_bad_list_is_damage(self):
        self.stand()
        record = self.stored_record()
        self.assertEqual(sorted(record["programs"]["app"]["named"]), ["app", "base"])
        for bad in ("x", {"app": "x"}, {"app": [1]}):
            record["programs"]["app"]["named"] = bad
            self.keep(record)
            self.assert_unproved("damaged, cut short")
        del record["programs"]["app"]["named"]
        self.keep(record)
        self.assert_unproved("damaged, cut short")

    def test_the_compiler_names_what_the_scan_cannot_so_a_listed_name_changes_nothing_else(self):
        # the proof names `ghost`; the scan has no such function: it is never listed as proved
        states = self.trap({}, ["good", "main", "ghost"])
        self.assertEqual(states, {"app::good": "proved", "app::main": "no-contract"})

    # --- the file of a module is the compiler's: children in the folder of the module's name

    FALSE_F = "#[total]\npub fn f() -> u8 ensures { result \u2261 9 } { 1 }\n"
    TRUE_F = "#[total]\npub fn f() -> u8 ensures { result \u2261 1 } { 1 }\n"

    def functions(self):
        return {f["name"]: (f["state"], f["file"]) for c in self.report()["crates"] for f in c["functions"]}

    def main_with(self, line):
        return self.GOOD + line + "\n#[unconfined]\nfn main() {}\n"

    def test_a_module_in_an_inline_module_is_read_from_the_folder_of_its_parent(self):
        # real run: the compiler read src/a/b.rt, and never src/b.rt, which has the false contract
        for names in ("scan", ["good", "main", "a-b-f"]):
            with self.subTest(list=names):
                found = self.trap({"src/main.rt": self.main_with("mod a { pub mod b; }"),
                                   "src/b.rt": self.FALSE_F, "src/a/b.rt": self.TRUE_F}, names)
                self.assertEqual(self.functions()["app::a::b::f"], ("proved", "src/a/b.rt"))

    def test_a_module_with_no_file_where_the_compiler_looks_is_not_read_from_elsewhere(self):
        self.trap({"src/main.rt": self.main_with("mod a { pub mod b; }"), "src/b.rt": self.FALSE_F},
                  ["good", "main"])
        self.assertNotIn("app::a::b::f", self.functions())
        self.assertIn("no file for `mod b;`", self.status())

    def test_there_is_no_mod_rt_and_a_mod_rs_is_read_alone(self):
        self.trap({"src/main.rt": self.main_with("mod m;"), "src/m/mod.rs": "pub fn f() {}\n",
                   "src/m/mod.rt": self.FALSE_F}, ["good", "main", "m-f"])
        self.assertEqual(self.functions()["app::m::f"], ("no-contract", "src/m/mod.rs"))

    def test_the_children_of_a_file_called_lib_are_in_its_own_folder_unless_it_is_the_root(self):
        # real run: src/m/lib/b.rt is read, and src/m/b.rt, with the false contract, is not
        for names in ("scan", ["good", "main", "m-lib-b-f"]):
            with self.subTest(list=names):
                self.trap({"src/main.rt": self.main_with("mod m;"), "src/m.rt": "pub mod lib;\n",
                           "src/m/lib.rt": "pub mod b;\n", "src/m/b.rt": self.FALSE_F,
                           "src/m/lib/b.rt": self.TRUE_F}, names)
                self.assertEqual(self.functions()["app::m::lib::b::f"], ("proved", "src/m/lib/b.rt"))

    def test_a_module_with_two_candidate_files_is_read_from_neither_and_both_are_named(self):
        # real run: the compiler refuses it; here a fixture list is enough
        self.trap({"src/main.rt": self.main_with("mod b;"), "src/b.rt": self.TRUE_F, "src/b/mod.rs": "pub fn g() {}\n"},
                  ["good", "main"])
        self.assertNotIn("app::b::f", self.functions())
        text = self.status()
        self.assertIn("`mod b;` has two files", text)
        self.assertIn("src/b.rt", text)
        self.assertIn("src/b/mod.rs", text)

    def test_a_file_name_of_other_case_is_not_the_modules_file(self):
        self.trap({"src/main.rt": self.main_with("mod b;"), "src/B.rt": self.FALSE_F}, ["good", "main"])
        self.assertNotIn("app::b::f", self.functions())
        self.assertIn("no file for `mod b;`", self.status())

    def test_a_link_is_not_read_as_the_modules_file(self):
        (self.dir).mkdir(exist_ok=True)
        write_package(self.dir, {"app": {"path": ".", "deps": ["std"]}},
                      {"src/main.rt": self.main_with("mod b;"), "other.rt": self.FALSE_F})
        try:
            os.symlink(self.dir / "other.rt", self.dir / "src" / "b.rt")
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        self.assertNotIn("app::b::f", self.functions())

    def test_a_path_attribute_on_a_module_of_a_rs_file_is_not_followed(self):
        self.trap({"src/main.rt": self.main_with("mod m;"), "src/m.rs": '#[path = "x"]\nmod inner {\n    pub mod z;\n}\n',
                   "src/x/z.rs": "pub fn f() {}\n", "src/inner/z.rs": "pub fn f() {}\n"}, ["good", "main"])
        self.assertNotIn("app::m::inner::z::f", self.functions())
        self.assertIn("`mod z;` its folder is not known", self.status())

    def test_with_no_list_a_function_under_an_inner_cfg_test_is_a_test_and_never_proved(self):
        states = self.trap({"src/main.rt": self.main_with("mod b;"), "src/b.rt": "#![cfg(test)]\n" + self.FALSE_F},
                           None)
        self.assertNotIn("app::b::f", states)
        self.assertEqual(self.report()["summary"]["tests"], 1)


if __name__ == "__main__":
    unittest.main()
