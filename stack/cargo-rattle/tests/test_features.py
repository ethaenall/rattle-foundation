# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for feature flags in Rattle.json: `features`, `default`, optional dependencies,
dependency feature unification (union), and `--features` / `--no-default-features` /
`--all-features` on `build`, `run`, `check`, `test` and `prove`.

Run: python3 -m unittest discover -s tests -v
"""

import json
import tempfile
import unittest
from pathlib import Path

from test_build import Base, POSIX, write
from test_cargo_rattle import _cwd, cargo_rattle, interface_package, run_cargo_rattle
from test_prove import ProveBase


def feature_args(command):
    """The values passed after `--feature` in a recorded compiler command."""
    return [command[i + 1] for i, w in enumerate(command) if w == "--feature"]


class BuildFeatures(Base):
    def make_pkg(self, folder, name, *, deps=("std",), features=None, packages=None,
                 requires=None, kind="lib"):
        folder = Path(folder)
        root = "main.rt" if kind == "bin" else "lib.rt"
        write(folder / "src" / root, "fn main() {}\n" if kind == "bin" else "pub fn f() {}\n")
        manifest = {
            "name": name,
            "version": "0.1.0",
            "crates": {name: {"path": ".", "deps": list(deps)}},
        }
        if features is not None:
            manifest["features"] = features
        if packages is not None:
            manifest["packages"] = packages
        if requires is not None:
            manifest["requires"] = requires
        write(folder / "Rattle.json", json.dumps(manifest))
        return folder

    def test_default_features_and_flags_on_build(self):
        folder = self.make_pkg(
            self.work / "app", "app", kind="bin",
            features={"default": ["a"], "a": [], "b": []},
        )
        code, _, err = self.build(folder)
        self.assertEqual(code, 0, err)
        self.assertEqual(feature_args(self.fake.commands("build")[-1]), ["app/a", "app/default"])

        # Changing features must not reuse the cached build.
        code, _, err = self.build(folder, "--no-default-features")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.fake.commands("build")), 2)
        self.assertEqual(feature_args(self.fake.commands("build")[-1]), [])

        code, _, err = self.build(folder, "--no-default-features", "--features", "b")
        self.assertEqual(code, 0, err)
        self.assertEqual(feature_args(self.fake.commands("build")[-1]), ["app/b"])

        code, _, err = self.build(folder, "--all-features")
        self.assertEqual(code, 0, err)
        self.assertEqual(feature_args(self.fake.commands("build")[-1]),
                         ["app/a", "app/b", "app/default"])

    def test_features_flag_accepts_commas_spaces_and_repeats(self):
        folder = self.make_pkg(
            self.work / "app", "app", kind="bin",
            features={"a": [], "b": [], "c": []},
        )
        code, _, err = self.build(folder, "-F", "a,b", "--features", "c a")
        self.assertEqual(code, 0, err)
        self.assertEqual(feature_args(self.fake.commands("build")[-1]),
                         ["app/a", "app/b", "app/c"])

    def test_check_and_run_pass_features_to_compiler(self):
        folder = self.make_pkg(
            self.work / "app", "app", kind="bin",
            features={"fast": []},
        )
        code, _, err = self.run_in(folder, "check", "--compiler", str(self.compiler),
                                   "--features", "fast")
        self.assertEqual(code, 0, err)
        for step in ("interface", "bodies"):
            self.assertEqual(feature_args(self.fake.commands(step)[-1]), ["app/fast"])
        if POSIX:
            code, _, err = self.run_in(folder, "run", "--compiler", str(self.compiler),
                                       "--features", "fast")
            self.assertEqual(code, 0, err)
            self.assertEqual(feature_args(self.fake.commands("build")[-1]), ["app/fast"])

    def test_unknown_feature_is_refused_and_names_it(self):
        folder = self.make_pkg(
            self.work / "app", "app", kind="bin",
            features={"a": []},
        )
        code, _, err = self.build(folder, "--features", "nope")
        self.assertEqual(code, 1)
        self.assertIn("nope", err)
        self.assertIn("app", err)
        self.assertEqual(self.fake.calls, [])

        bad = self.make_pkg(
            self.work / "bad", "bad", kind="bin",
            features={"a": ["ghost"]},
        )
        code, _, err = self.build(bad, "--features", "a")
        self.assertEqual(code, 1)
        self.assertIn("ghost", err)
        self.assertEqual(self.fake.calls, [])

    def test_optional_dependency_implicit_and_dep_syntax(self):
        self.make_pkg(self.work / "opt", "opt", kind="lib")
        folder = self.make_pkg(
            self.work / "app", "app", kind="bin", deps=["std", "opt"],
            packages={"opt": {"version": "0.1.0", "path": "../opt", "optional": True}},
        )
        # Disabled by default: opt is omitted from the build.
        code, _, err = self.build(folder)
        self.assertEqual(code, 0, err)
        cmd = self.fake.commands("build")[-1]
        self.assertFalse(any(a.startswith("opt=") for a in cmd), cmd)
        self.assertEqual(feature_args(cmd), [])

        # Enabled via implicit feature `opt`.
        code, _, err = self.build(folder, "--features", "opt")
        self.assertEqual(code, 0, err)
        cmd = self.fake.commands("build")[-1]
        self.assertTrue(any(a.startswith("opt=") for a in cmd), cmd)
        self.assertEqual(feature_args(cmd), ["app/opt"])

        # Explicit `dep:opt` suppresses the implicit `opt` feature.
        folder2 = self.make_pkg(
            self.work / "app2", "app2", kind="bin", deps=["std", "opt"],
            features={"tls": ["dep:opt"]},
            packages={"opt": {"version": "0.1.0", "path": "../opt", "optional": True}},
        )
        code, _, err = self.build(folder2, "--features", "opt")
        self.assertEqual(code, 1)
        self.assertIn("opt", err)

        code, _, err = self.build(folder2, "--features", "tls")
        self.assertEqual(code, 0, err)
        cmd = self.fake.commands("build")[-1]
        self.assertTrue(any(a.startswith("opt=") for a in cmd), cmd)
        self.assertEqual(feature_args(cmd), ["app2/tls"])

    def test_two_packages_asking_for_different_features_of_a_third_get_the_union(self):
        self.make_pkg(
            self.work / "shared", "shared", kind="lib",
            features={"default": ["gamma"], "alpha": [], "beta": [], "gamma": []},
        )
        self.make_pkg(
            self.work / "left", "left", kind="lib", deps=["std", "shared"],
            requires={"shared": {"version": "0.1.0", "default_features": False,
                                 "features": ["alpha"]}},
        )
        self.make_pkg(
            self.work / "right", "right", kind="lib", deps=["std", "shared"],
            requires={"shared": {"version": "0.1.0", "default_features": False,
                                 "features": ["beta"]}},
        )
        app = self.make_pkg(
            self.work / "app", "app", kind="bin", deps=["std", "left", "right"],
            packages={
                "left": {"version": "0.1.0", "path": "../left"},
                "right": {"version": "0.1.0", "path": "../right"},
                "shared": {"version": "0.1.0", "path": "../shared"},
            },
        )
        code, _, err = self.build(app)
        self.assertEqual(code, 0, err)
        feats = feature_args(self.fake.commands("build")[-1])
        self.assertEqual(feats, ["shared/alpha", "shared/beta"])

        # If one of them enables default features of `shared`, the union includes default + gamma.
        self.make_pkg(
            self.work / "left", "left", kind="lib", deps=["std", "shared"],
            requires={"shared": {"version": "0.1.0", "features": ["alpha"]}},
        )
        code, _, err = self.build(app)
        self.assertEqual(code, 0, err)
        feats = feature_args(self.fake.commands("build")[-1])
        self.assertEqual(feats, ["shared/alpha", "shared/beta", "shared/default", "shared/gamma"])

    def test_weak_dependency_feature(self):
        self.make_pkg(
            self.work / "opt", "opt", kind="lib",
            features={"extra": [], "fast": []},
        )
        app = self.make_pkg(
            self.work / "app", "app", kind="bin", deps=["std", "opt"],
            features={"weak": ["opt?/extra"], "strong": ["opt/fast"]},
            packages={"opt": {"version": "0.1.0", "path": "../opt", "optional": True}},
        )
        # Weak feature alone does not activate optional `opt`.
        code, _, err = self.build(app, "--features", "weak")
        self.assertEqual(code, 0, err)
        cmd = self.fake.commands("build")[-1]
        self.assertFalse(any(a.startswith("opt=") for a in cmd), cmd)
        self.assertEqual(feature_args(cmd), ["app/weak"])

        # Combined with `strong`, `opt` is activated and gets both `extra` and `fast`.
        code, _, err = self.build(app, "--features", "weak,strong")
        self.assertEqual(code, 0, err)
        cmd = self.fake.commands("build")[-1]
        self.assertTrue(any(a.startswith("opt=") for a in cmd), cmd)
        self.assertEqual(feature_args(cmd), ["opt/extra", "opt/fast", "app/strong", "app/weak"])

    def test_feature_cycle_terminates(self):
        folder = self.make_pkg(
            self.work / "app", "app", kind="bin",
            features={"a": ["b"], "b": ["a"]},
        )
        code, _, err = self.build(folder, "--features", "a")
        self.assertEqual(code, 0, err)
        self.assertEqual(feature_args(self.fake.commands("build")[-1]), ["app/a", "app/b"])


class ProveFeatures(ProveBase):
    def make_featured(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        data = json.loads((pkg / "Rattle.json").read_text(encoding="utf-8"))
        data["features"] = {"default": ["fast"], "fast": [], "extra": []}
        (pkg / "Rattle.json").write_text(json.dumps(data), encoding="utf-8")
        return pkg

    def test_prove_passes_features_and_reports_which_features_were_proved(self):
        pkg = self.make_featured()
        code, _, err = self.prove(pkg)
        self.assertEqual(code, 0, err)
        for cmd, _ in self.exec.calls:
            if cmd[1] in ("interface", "bodies", "theorem"):
                self.assertEqual(feature_args(cmd), ["app/default", "app/fast"])
        self.assertIn("app: default, fast", err)
        record = json.loads((pkg / "target/prove/record.json").read_text(encoding="utf-8"))
        self.assertEqual(record["programs"]["app"]["features"], {"app": ["default", "fast"]})

        self.exec.calls.clear()
        code, _, err = self.prove(pkg, "--no-default-features")
        self.assertEqual(code, 0, err)
        for cmd, _ in self.exec.calls:
            if cmd[1] in ("interface", "bodies", "theorem"):
                self.assertEqual(feature_args(cmd), [])
        self.assertIn("no features", err)

        self.exec.calls.clear()
        code, _, err = self.prove(pkg, "--features", "extra")
        self.assertEqual(code, 0, err)
        self.assertIn("app: default, extra, fast", err)

    def test_prove_refuses_unknown_feature_before_any_step(self):
        pkg = self.make_featured()
        code, _, err = self.prove(pkg, "--features", "bogus")
        self.assertEqual(code, 1)
        self.assertIn("bogus", err)
        self.assertEqual(self.exec.calls, [])


class TestCommandFeatures(unittest.TestCase):
    def test_bazel_test_refuses_feature_flags_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "MODULE.bazel").write_text('module(name = "demo")\n', encoding="utf-8")
            for flag in (("--features", "foo"), ("--no-default-features",), ("--all-features",)):
                with _cwd(root):
                    code, _, err = run_cargo_rattle("test", *flag)
                self.assertEqual(code, 1, flag)
                self.assertIn("rattle_test", err)
                self.assertIn("test --doc", err)

    @interface_package()
    def test_doc_test_refuses_unknown_feature_and_passes_features_to_app_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "tiny"
            (pkg / "src").mkdir(parents=True)
            (pkg / "src/lib.rt").write_text("/// ```\n/// 1\n/// ```\npub fn f() {}\n",
                                            encoding="utf-8")
            (pkg / "Rattle.json").write_text(json.dumps({
                "name": "tiny", "version": "0.1.0",
                "features": {"fast": []},
                "crates": {"tiny": {"path": ".", "deps": ["std"]}},
            }), encoding="utf-8")
            with _cwd(pkg):
                code, _, err = run_cargo_rattle("test", "--doc", "--features", "missing")
            self.assertEqual(code, 1)
            self.assertIn("missing", err)

            compiler = Path(tmp) / "compiler"
            (compiler / "std").mkdir(parents=True)
            (compiler / "std/std.rti").write_bytes(b"x")
            cmd = cargo_rattle.app_command(
                compiler, {"tiny": (pkg / "src/lib.rt", ["std"])}, ["tiny"],
                pkg / "ex.rt", pkg / "ex.bin", features={"tiny": ["fast"]},
            )
            self.assertEqual(feature_args(cmd), ["tiny/fast"])


if __name__ == "__main__":
    unittest.main()
