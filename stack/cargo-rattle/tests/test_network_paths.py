# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A path in a manifest that names a share on another computer is refused in every place that takes a path, with
either kind of slash, and so is a `file:` address that does.

Run: python3 -m unittest discover -s tests -v
"""

import json
import tempfile
import unittest
from pathlib import Path

from test_cargo_rattle import _cwd, cargo_rattle, run_cargo_rattle

SPELLINGS = ("//host/share", "\\\\host\\share", "/\\host\\share", "\\/host/share", "\\\\?\\UNC\\host\\share")


class NetworkPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        (self.dir / "src").mkdir()
        (self.dir / "src/lib.rt").write_text("pub fn f() {}\n")
        (self.dir / "benches").mkdir()
        (self.dir / "benches/b.rt").write_text("pub fn main() {}\n")

    def run_with(self, manifest, *argv):
        (self.dir / "Rattle.json").write_text(json.dumps(manifest))
        with _cwd(self.dir):
            return run_cargo_rattle(*argv)

    def test_the_decision_is_one_function(self):
        for text in SPELLINGS:
            self.assertTrue(cargo_rattle.is_other_computer(text), text)
        for text in ("/home/a", "a/b", "C:\\x", "C:/x", "./a", "..\\a", "", "a//b"):
            self.assertFalse(cargo_rattle.is_other_computer(text), text)

    @staticmethod
    def commands(where):
        """What reads each place: `test --doc`, `bench` and `fuzz` read the crates' paths themselves."""
        base = [("check",), ("lock",), ("vendor",), ("tree",)]
        return base + [("test", "--doc"), ("bench",)] if where == "a crate's path" else base

    def test_every_place_that_takes_a_path_refuses_one(self):
        base = {"name": "app", "version": "0.1.0", "crates": {"app": {"path": "."}}}
        shapes = {
            "a dependency's path": lambda p: dict(base, packages={"dep": {"version": "0.1.0", "path": p}}),
            "a crate's path": lambda p: dict(base, crates={"app": {"path": p}}),
            "a workspace member": lambda p: {"members": [p]},
            "an excluded member": lambda p: {"members": ["a"], "exclude": [p]},
        }
        for where, shape in shapes.items():
            for spelling in SPELLINGS:
                for command in self.commands(where):
                    code, _, err = self.run_with(shape(spelling), *command)
                    self.assertNotEqual(code, 0, (where, spelling, command))
                    self.assertIn("another computer", str(err), (where, spelling, command))

    # Every place that reads JSON is either one of the two functions that refuse a path on another computer, or
    # reads a file that is no manifest and no lock. A new one fails here, so that it is put through one of them.
    CHECKED = {"read_json", "_manifest_json"}
    NOT_A_MANIFEST = {"identity", "submit", "read_saved_samples", "read_listing", "read_install_record",
                      "_named_functions", "_load_record", "read_recipe", "load",
                      "read_releases",  # the list of releases, as it came over https
                      "_contract_lines",  # the contracts that the compiler lists; none of their paths is opened
                      "_prove_done",  # the JSON lines that `cargo rattle prove` printed, read by `watch --prove`
                      "_compiler_facts",  # the sums of the compiler, written by cargo-rattle itself in the user's own folder
                      "restore"}  # the seal of a kept proof cache: written by `prove` itself, in the user's own folder

    def test_no_manifest_is_read_in_a_way_that_skips_the_check(self):
        import ast
        source = Path(cargo_rattle.__file__ if hasattr(cargo_rattle, "__file__") else "").read_text(encoding="utf-8") \
            if hasattr(cargo_rattle, "__file__") else None
        if source is None:
            source = (Path(__file__).resolve().parent.parent / "cargo-rattle").read_text(encoding="utf-8")
        found, reads = [], []

        class Walk(ast.NodeVisitor):
            def __init__(self):
                self.stack = []

            def visit_FunctionDef(self, node):
                self.stack.append(node.name)
                self.generic_visit(node)
                self.stack.pop()

            def visit_Call(self, node):
                f, where = node.func, (self.stack[-1] if self.stack else "<module>")
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "json" \
                        and f.attr in ("load", "loads"):
                    found.append((where, node.lineno))
                if isinstance(f, ast.Attribute) and f.attr in ("read_text", "read_bytes", "open"):
                    seg = (ast.get_source_segment(source, f.value) or "").lower()
                    if "manifest" in seg or "rattle.json" in seg:
                        reads.append((where, node.lineno))
                self.generic_visit(node)

        Walk().visit(ast.parse(source))
        for where, line in found:
            self.assertIn(where, self.CHECKED | self.NOT_A_MANIFEST,
                          "line %d: `%s` reads JSON on its own: a manifest or a lock goes through read_json or "
                          "_manifest_json, which refuse a path on another computer" % (line, where))
        # The one place that reads a manifest's text itself hands it to `_manifest_json` at once.
        for where, line in reads:
            self.assertIn(where, {"_load_dependency"}, "line %d: `%s` reads a manifest's text" % (line, where))

    def test_a_file_address_with_mixed_slashes_is_refused(self):
        for text in ("file:////host/share/a.zip", "file:///%5C/host/s/a.zip", "file://///host/s/a.zip", "file:///%5C%5Chost/s/a.zip"):
            with self.assertRaises(SystemExit, msg=text):
                cargo_rattle.file_url_path(text)

    def test_the_manifest_of_an_archive_has_none_either(self):
        text = json.dumps({"name": "tiny", "version": "0.1.0", "crates": {"tiny": {"path": "//host/share"}}})
        with self.assertRaises(cargo_rattle.Refusal):
            cargo_rattle.read_manifest(text)


if __name__ == "__main__":
    unittest.main()
