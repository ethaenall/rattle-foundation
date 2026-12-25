# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""unread.py: a file in a folder with no BUILD file reaches no target, unless the root BUILD file names it."""
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import plan as P  # noqa: E402
import unread as U  # noqa: E402

ROOT_BUILD = '''
genrule(name = "bootstrapped", srcs = ["build/rattle"], outs = ["rattle"], cmd = "cp $< $@")
filegroup(name = "checked", srcs = glob(["build/checked/*.tar"], allow_empty = True))
'''


class Free:
    """A tree with no links, and the root package at the base everywhere."""

    config_changed = False

    def linked(self, path):
        return False

    def root_at_base(self, path, workspace):
        return True


FREE = Free()
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]


def make_repo(base_files, head_files=None, links=(), base_links=()):
    """A repository with a base commit and a head commit on it. `links` and `base_links` are {path: target}, made as
    mode 120000 entries without an operating system link. Returns (TemporaryDirectory, root)."""
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)

    def commit(files, lnk, message):
        subprocess.run(GIT + ["rm", "-rq", "--cached", "--ignore-unmatch", "."], cwd=root, check=True)
        for p, text in files.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text, encoding="utf-8")
            subprocess.run(GIT + ["add", "-f", p], cwd=root, check=True)
        for p, target in lnk.items():
            sha = subprocess.run(GIT + ["hash-object", "-w", "--stdin"], cwd=root, input=target.encode(), capture_output=True, check=True).stdout.decode().strip()
            subprocess.run(GIT + ["update-index", "--add", "--cacheinfo", f"120000,{sha},{p}"], cwd=root, check=True)
        subprocess.run(GIT + ["commit", "-qm", message, "--allow-empty"], cwd=root, check=True)

    commit(base_files, dict(base_links), "base")
    commit(head_files if head_files is not None else base_files, dict(links), "head")
    return tmp, root


class Reads(unittest.TestCase):
    def test_a_file_the_root_build_does_not_name_is_read_by_nothing(self):
        self.assertFalse(U.root_reads(ROOT_BUILD, "benchmarks/rust/bench.py"))
        self.assertFalse(U.root_reads(ROOT_BUILD, "examples/hello/main.rt"))

    def test_a_file_it_names_or_globs_is_read(self):
        self.assertTrue(U.root_reads(ROOT_BUILD, "build/rattle"))
        self.assertTrue(U.root_reads(ROOT_BUILD, "build/checked/a.tar"))
        self.assertFalse(U.root_reads(ROOT_BUILD, "build/checked/deeper/a.tar"))
        self.assertTrue(U.root_reads('x = glob(["**/*.rt"])', "a/b/c.rt"))
        self.assertTrue(U.root_reads('x = glob(include = ["docs/*"], exclude = [])', "docs/a.md"))
        self.assertTrue(U.root_reads("x = ['data/one.txt']", "data/one.txt"))
        self.assertFalse(U.root_reads('x = glob(["data/*.txt"])', "data/deeper/one.txt"))

    def test_anything_in_doubt_is_read(self):
        for text in (None, 'load("//bazel:m.bzl", "m")\nm(name = "a")', 'x = glob(PATTERNS)', 'x = glob(["a/*"]) + glob(more())'):
            self.assertTrue(U.root_reads(text, "benchmarks/rust/bench.py"), text)


class Reason(unittest.TestCase):
    def test_a_new_folder_under_rattle_with_no_build_file_is_read_by_nothing(self):
        self.assertTrue(U.reason("rattle/benchmarks/rust/bench.py", ROOT_BUILD, "rattle", tree=FREE))
        self.assertTrue(U.reason("rattle/benchmarks/rust/Dockerfile", ROOT_BUILD, "rattle", tree=FREE))

    def test_a_file_of_a_package_is_never_judged_here(self):
        self.assertIsNone(U.reason("rattle/library/std/a.rt", ROOT_BUILD, "rattle/library/std", tree=FREE))
        self.assertIsNone(U.reason("rattle/library/std/a.rt", ROOT_BUILD, None, tree=FREE))

    def test_a_file_straight_in_the_workspace_is_never_judged_here(self):
        self.assertIsNone(U.reason("rattle/BUILD.bazel", ROOT_BUILD, "rattle", tree=FREE))
        self.assertIsNone(U.reason("rattle/Makefile", ROOT_BUILD, "rattle", tree=FREE))

    def test_what_every_rule_reads_stays_read_but_the_readmes_of_the_bootstrap_folder(self):
        for f in ("rattle/bootstrap/steps.sh", "rattle/bootstrap/release/pack.py", "rattle/bootstrap/release/hello-linux.rt",
                  "rattle/bazel/rules/x.bzl", "rattle/third_party/z/a.c", "rattle/antt/a.antt", "rattle/tests/m/x.bzl"):
            self.assertIsNone(U.reason(f, ROOT_BUILD, "rattle", tree=FREE), f)
        for f in ("rattle/bootstrap/release/README-linux.md", "rattle/bootstrap/README.md", "rattle/bootstrap/macos/README.md"):
            self.assertIn("README", U.reason(f, ROOT_BUILD, "rattle", tree=FREE), f)
        self.assertIsNone(U.reason("rattle/bootstrap/release/NOTES.md", ROOT_BUILD, "rattle", tree=FREE))

    def test_a_root_build_that_reads_the_folder_makes_it_read(self):
        self.assertIsNone(U.reason("rattle/benchmarks/rust/bench.py", 'x = glob(["benchmarks/**"])', "rattle", tree=FREE))

    def test_a_label_of_the_root_package_in_another_build_file_makes_the_file_read(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "rattle/library/std").mkdir(parents=True)
            (root / "rattle/library/std/BUILD.bazel").write_text('test(srcs = ["//:benchmarks/rust/bench.py"])\n', encoding="utf-8")
            labels = U.Labels(root)
            self.assertTrue(labels("benchmarks/rust/bench.py"))
            self.assertFalse(labels("benchmarks/rust/other.py"))
            self.assertIsNone(U.reason("rattle/benchmarks/rust/bench.py", ROOT_BUILD, "rattle", labels, FREE))
            self.assertTrue(U.reason("rattle/benchmarks/rust/other.py", ROOT_BUILD, "rattle", labels, FREE))
            # a label of a .bzl file of a stack workspace, written through @rattle
            (root / "rattle/bazel").mkdir()
            (root / "rattle/bazel/m.bzl").write_text('x = "@rattle//:benchmarks/rust/new.py"\n', encoding="utf-8")
            self.assertIsNone(U.reason("rattle/benchmarks/rust/new.py", ROOT_BUILD, "rattle", U.Labels(root), FREE))
            # a folder that cannot be searched counts every name as named
            self.assertTrue(U.Labels(root / "nowhere")("benchmarks/x"))

    def test_a_label_written_with_a_colon_in_the_root_build_file_reads_the_file(self):
        self.assertTrue(U.root_reads('x = [":benchmarks/rust/bench.py"]', "benchmarks/rust/bench.py"))
        self.assertTrue(U.root_reads('x = ["//:benchmarks/rust/bench.py"]', "benchmarks/rust/bench.py"))

    def test_the_list_of_what_every_rule_reads_is_the_one_of_the_plan(self):
        self.assertEqual(U.GLOBAL.pattern, P.BAZEL_BUILD.pattern)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proofs"))
        import reach
        # (reach.py reads the workspace files by name, one step before this pattern)
        for f in ("rattle/bazel/a", "rattle/third_party/a", "rattle/bootstrap/a", "rattle/bootstrap.sh",
                  "rattle/antt/a", "rattle/x.bzl", "rattle/library/a.rt", "rattle/benchmarks/a.py", "rattle/docs/a.md"):
            self.assertEqual(bool(U.GLOBAL.search(f)), bool(reach.RATTLE_GLOBAL.search(f)), f)


class Links(unittest.TestCase):
    """Bazel reads the target of a link, git reports the target as changed: the target is read."""
    FILES = {"rattle/BUILD.bazel": ROOT_BUILD, "rattle/library/alloc/BUILD.bazel": "",
             "rattle/library/third_party/rust/alloc/src/vec/buffer.rt": "1", "rattle/library/third_party/rust/alloc/src/vec/raw.rt": "1",
             "rattle/benchmarks/rust/bench.py": "1", "rattle/library/third_party/rust/alloc/src/other/x.rt": "1"}
    LINKS = {"rattle/library/alloc/src/vec/buffer.rt": "../../../third_party/rust/alloc/src/vec/buffer.rt"}

    def reason(self, path, links, base_links=(), files=None, head=None):
        tmp, root = make_repo(files or self.FILES, head, links=links, base_links=base_links)
        with tmp:
            tree = U.Tree(root, "HEAD^1")
            return U.reason(path, ROOT_BUILD, "rattle", None, tree), tree.linked(path)

    def test_without_the_link_the_file_is_read_by_nothing(self):
        self.assertTrue(self.reason("rattle/library/third_party/rust/alloc/src/vec/buffer.rt", {})[0])

    def test_the_target_of_a_link_is_read(self):
        why, linked = self.reason("rattle/library/third_party/rust/alloc/src/vec/buffer.rt", self.LINKS)
        self.assertEqual((why, linked), (None, True))
        self.assertTrue(self.reason("rattle/library/third_party/rust/alloc/src/vec/raw.rt", self.LINKS)[0])

    def test_a_file_below_a_linked_folder_is_read(self):
        links = {"rattle/library/alloc/src/other": "../../third_party/rust/alloc/src/other"}
        self.assertIsNone(self.reason("rattle/library/third_party/rust/alloc/src/other/x.rt", links)[0])
        self.assertTrue(self.reason("rattle/library/third_party/rust/alloc/src/vec/raw.rt", links)[0])

    def test_a_chain_of_links_is_followed_to_its_end(self):
        links = {"rattle/library/alloc/src/a": "b", "rattle/library/alloc/src/b": "../../third_party/rust/alloc/src/vec/buffer.rt"}
        self.assertIsNone(self.reason("rattle/library/third_party/rust/alloc/src/vec/buffer.rt", links)[0])
        # a link to a link of a linked folder
        links = {"rattle/library/alloc/src/dir": "../../third_party/rust/alloc/src/vec", "rattle/library/alloc/src/f": "dir/raw.rt"}
        self.assertIsNone(self.reason("rattle/library/third_party/rust/alloc/src/vec/raw.rt", links)[0])
        self.assertIsNone(self.reason("rattle/library/third_party/rust/alloc/src/vec/buffer.rt", links)[0])
        self.assertTrue(self.reason("rattle/library/third_party/rust/alloc/src/other/x.rt", links)[0])

    def test_a_link_that_the_change_removes_still_reads_its_target(self):
        why, _ = self.reason("rattle/library/third_party/rust/alloc/src/vec/buffer.rt", {}, base_links=self.LINKS)
        self.assertIsNone(why)

    def test_a_link_that_the_change_adds_reads_its_target(self):
        why, _ = self.reason("rattle/library/third_party/rust/alloc/src/vec/buffer.rt", self.LINKS, base_links={})
        self.assertIsNone(why)

    def test_nothing_is_judged_when_git_cannot_say(self):
        tree = U.Tree(Path(tempfile.gettempdir()) / "no-such-repository-folder", "HEAD^1")
        self.assertTrue(tree.linked("rattle/benchmarks/x.py"))
        self.assertIsNone(U.reason("rattle/benchmarks/rust/bench.py", ROOT_BUILD, "rattle", None, tree))
        self.assertIsNone(U.reason("rattle/benchmarks/rust/bench.py", ROOT_BUILD, "rattle", None, None))


class Packages(unittest.TestCase):
    def test_a_file_that_bazel_loads_is_never_unread(self):
        for f in ("rattle/x/BUILD.bazel", "rattle/x/y/BUILD", "rattle/x/MODULE.bazel", "rattle/x/REPO.bazel", "rattle/x/rules.bzl",
                  "rattle/deep/er/lock/MODULE.bazel.lock", "rattle/x/.bazelrc", "rattle/x/WORKSPACE"):
            self.assertIsNone(U.reason(f, ROOT_BUILD, "rattle", None, FREE), f)

    def test_a_file_of_a_package_that_the_change_deletes_is_not_unread(self):
        base = {"rattle/BUILD.bazel": ROOT_BUILD, "rattle/x/BUILD.bazel": "", "rattle/x/src/a.rt": "1", "rattle/y/z.txt": "1"}
        head = {"rattle/BUILD.bazel": ROOT_BUILD, "rattle/y/z.txt": "1"}
        tmp, root = make_repo(base, head)
        with tmp:
            tree = U.Tree(root, "HEAD^1")
            self.assertIsNone(U.reason("rattle/x/BUILD.bazel", ROOT_BUILD, "rattle", None, tree))
            self.assertIsNone(U.reason("rattle/x/src/a.rt", ROOT_BUILD, "rattle", None, tree))
            self.assertTrue(U.reason("rattle/y/z.txt", ROOT_BUILD, "rattle", None, tree))
            self.assertTrue(tree.root_at_base("rattle/y/z.txt", "rattle"))
            self.assertFalse(tree.root_at_base("rattle/x/src/a.rt", "rattle"))


class RealTree(unittest.TestCase):
    """Over this very repository, with git alone: no file that a link of the tree resolves to is judged unread, and no
    file that Bazel loads is."""

    @classmethod
    def setUpClass(cls):
        try:
            out = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
        except (OSError, subprocess.SubprocessError):
            raise unittest.SkipTest("not a git checkout")
        cls.links = {}
        for line in out.decode("utf-8", "replace").split("\0"):
            if line.startswith("120000 "):
                meta, _, path = line.partition("\t")
                blob = subprocess.run(["git", "cat-file", "blob", meta.split()[1]], cwd=ROOT, capture_output=True, check=True).stdout
                cls.links[path] = blob.decode("utf-8", "replace")
        if not cls.links:
            raise unittest.SkipTest("the tree has no links")

    def targets(self):
        out = {}
        for path, text in self.links.items():
            import posixpath
            out[path] = posixpath.normpath(posixpath.join(posixpath.dirname(path), text))
        return out

    def test_the_tree_has_links_into_folders_without_a_build_file(self):
        into = [t for t in self.targets().values() if t.startswith("rattle/") and t.count("/") >= 2]
        self.assertGreater(len(into), 100)

    def test_no_target_of_a_link_is_judged_unread(self):
        try:
            build = (ROOT / "rattle/BUILD.bazel").read_text(encoding="utf-8")
        except OSError:
            self.skipTest("no rattle/BUILD.bazel")
        tree = U.Tree(ROOT, None)
        tree.targets, tree.ok = set(), True
        # Without the links in the set every target that no package owns would be judged unread: the control of this test.
        judged_without = [t for t in self.targets().values() if U.reason(t, build, "rattle", None, FREE)]
        self.assertTrue(judged_without, "the tree has no link into a folder with no BUILD file; the test would prove nothing")
        tree = U.Tree(ROOT, "HEAD")
        for target in self.targets().values():
            self.assertIsNone(U.reason(target, build, "rattle", None, tree), target)



    def test_the_strings_of_the_tree_are_complete_so_that_the_change_is_worth_it(self):
        """With the rule that any label put together makes every file read, the tree itself must still leave files unread:
        the labels of its BUILD and .bzl files are all plain, or one of the sites in U.EXEMPT. A new site that joins a label
        fails here, and the change that adds it has to be read for what it does."""
        if not (ROOT / "rattle/MODULE.bazel").exists():
            self.skipTest("no rattle/")
        labels = U.Labels(ROOT)
        self.assertFalse(labels("some/folder/that/is/not/named.txt"), "a string of the tree is put together out of a label of the root package")
        for site in U.EXEMPT:
            self.assertTrue((ROOT / site).exists(), site)


class MiddleLinks(unittest.TestCase):
    """A link that another link's path goes through: retargeting it changes what the first link reads."""
    BUILD = {"rattle/BUILD.bazel": ROOT_BUILD, "rattle/pkg/BUILD.bazel": "", "rattle/v1/f": "1", "rattle/v2/f": "2"}

    def reason(self, links, base_links=None, path="rattle/d/cur"):
        tmp, root = make_repo(self.BUILD, links=links, base_links=links if base_links is None else base_links)
        with tmp:
            return U.reason(path, ROOT_BUILD, "rattle", None, U.Tree(root, "HEAD^1"))

    def test_a_link_to_a_folder_in_the_middle_of_a_link_path_is_read(self):
        links = {"rattle/pkg/f": "../d/cur/f", "rattle/d/cur": "../v1"}
        self.assertIsNone(self.reason(links))
        self.assertTrue(self.reason({"rattle/pkg/f": "../d/cur/f"}, path="rattle/d/other"))

    def test_the_same_when_the_change_removes_the_link_to_the_folder(self):
        self.assertIsNone(self.reason({"rattle/pkg/f": "../d/cur/f"}, base_links={"rattle/pkg/f": "../d/cur/f", "rattle/d/cur": "../v1"}))

    def test_a_chain_of_folders_reads_every_link_on_the_way(self):
        links = {"rattle/pkg/f": "../d/a/f", "rattle/d/a": "../e/b", "rattle/e/b": "../v1"}
        self.assertIsNone(self.reason(links, path="rattle/d/a"))
        self.assertIsNone(self.reason(links, path="rattle/e/b"))

    def test_a_link_through_dot_dot_after_a_link_is_in_doubt(self):
        links = {"rattle/pkg/f": "../d/cur/../v2/f", "rattle/d/cur": "../v1"}
        self.assertIsNone(self.reason(links, path="rattle/anything/at/all.txt"))

    def test_a_link_that_loops_is_in_doubt(self):
        links = {"rattle/pkg/f": "../d/a/f", "rattle/d/a": "../d/b", "rattle/d/b": "../d/a"}
        self.assertIsNone(self.reason(links, path="rattle/anything/at/all.txt"))


class Known(unittest.TestCase):
    """A name that the root BUILD file might read is read: only plain strings count as known."""

    def reads(self, text, name="bench/data/x.txt"):
        return U.root_reads(text, name)

    def test_a_folder_named_as_a_source_reads_what_is_in_it(self):
        for text in ('srcs = ["bench"]', 'srcs = [":bench"]', 'srcs = ["//:bench/"]', 'srcs = ["Bench"]', "srcs = ['bench/data']"):
            self.assertTrue(self.reads(text), text)
        self.assertFalse(self.reads('srcs = ["benchmark"]'), "a longer name is not a folder above it")
        self.assertFalse(self.reads('srcs = ["bench/data/y.txt"]'))

    def test_a_glob_that_is_not_a_list_of_strings_is_in_doubt(self):
        for text in ('D = "bench"\nx = glob([d + "/data/*.txt" for d in D])', 'D = ["bench"]\nx = glob(["%s/data/*.txt" % d for d in D])',
                     'D = "bench"\nx = glob(["a/*"] + [D + "/data/x.txt"])', "P = []\nx = glob(P)", "x = glob(include = P)",
                     'x = glob(["a/*"], exclude = E)', 'x = glob(["a/*"], allow_empty = FLAG)'):
            self.assertTrue(self.reads(text), text)

    def test_a_glob_of_plain_strings_is_judged_by_its_patterns(self):
        for text in ('x = glob(["a/*"])', 'x = glob(include = ["a/*"], exclude = ["a/b"], allow_empty = True)',
                     'x = glob(["a/*", "b/**"], ["c"])', 'x = glob(\n    ["a/*"],  # comment with a ) and a "string\n    allow_empty = True,\n)'):
            self.assertFalse(self.reads(text), text)
        self.assertTrue(self.reads('x = glob(["bench/**/*.txt"], exclude = ["bench/data/y"])'))

    def test_a_glob_that_may_return_folders_is_in_doubt(self):
        for text in ('x = glob(["ben*"], exclude_directories = 0)', 'x = glob(["bench/*"], [], 0)', 'x = glob(["*"], exclude_directories=0, allow_empty=True)',
                     'x = glob(["a/*"], exclude_directories = 1)'):
            self.assertTrue(self.reads(text), text)

    def test_what_computes_a_name_leaves_the_file_in_doubt(self):
        for text in ('srcs = ["a" + "b"]', 'srcs = ["%s" % "a"]', 'srcs = ["{}".format("a")]', 'srcs = [x for x in ["a"]]', "def f():\n    pass",
                     'load("//bazel:m.bzl", "m")', "srcs = select({})", "x = native.subpackages(include = [])", "x = '''a'''",
                     "x = lambda: 1", "f(**kw)", "x = struct(a = 1)"):
            self.assertTrue(self.reads(text), text)
        self.assertTrue(U.root_reads(None, "a/b"))
        self.assertTrue(self.reads('srcs = ["unclosed]'))
        self.assertFalse(self.reads('# a + b and load( in a comment\nsrcs = ["a"]'))

    def test_the_real_root_build_file_is_known_so_that_the_change_is_worth_it(self):
        if not (ROOT / "rattle/BUILD.bazel").exists():
            self.skipTest("no rattle/BUILD.bazel in this copy")
        text = (ROOT / "rattle/BUILD.bazel").read_text(encoding="utf-8")
        self.assertTrue(U.known(text))
        self.assertFalse(U.root_reads(text, "benchmarks/rust/bench.py"))
        self.assertTrue(U.root_reads(text, "build/rattle"))
        self.assertTrue(U.root_reads(text, "build/checked/x.tar"))


class OtherWays(unittest.TestCase):
    """Every other way in which Bazel reads a file of the root package, or one that no package owns."""

    def labels(self, files):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        for p, text in files.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text, encoding="utf-8")
        self.addCleanup(tmp.cleanup)
        return U.Labels(root)

    def test_a_label_with_a_space_or_in_a_capital_is_read(self):
        labels = self.labels({"rattle/x/BUILD.bazel": 'f(srcs = ["//:benchmarks/my file.txt", "@rattle//:Benchmarks/Cap.py"])\n'})
        self.assertTrue(labels("benchmarks/my file.txt"))
        self.assertTrue(labels("benchmarks/cap.py"))
        self.assertTrue(labels("Benchmarks/CAP.PY"))
        self.assertFalse(labels("benchmarks/other.txt"))

    def test_a_label_in_a_file_named_just_build_is_read(self):
        for build in ("BUILD", "rattle/x/BUILD"):
            self.assertTrue(self.labels({build: 'f(srcs = ["@rattle//:benchmarks/x.py"])\n'})("benchmarks/x.py"), build)

    def test_a_folder_named_by_a_label_is_read(self):
        self.assertTrue(self.labels({"rattle/x/BUILD.bazel": 'f(srcs = ["//:benchmarks"])\n'})("benchmarks/rust/x.py"))

    def test_a_label_built_out_of_a_variable_makes_every_file_read(self):
        for text in ('f(srcs = ["//:" + name])\n', "f(srcs = ['@rattle//:' + name])\n"):
            labels = self.labels({"rattle/bazel/m.bzl": text})
            self.assertTrue(labels("benchmarks/rust/x.py"), text)

    def test_a_string_of_a_bzl_file_or_a_module_file_names_what_is_read(self):
        labels = self.labels({"rattle/bazel/m.bzl": 'x = "benchmarks/rust"\n', "rattle/MODULE.bazel": 'module(name = "rattle")\nuse(file = "docs/y.txt")\n'})
        self.assertTrue(labels("benchmarks/rust/x.py"))
        self.assertTrue(labels("docs/y.txt"))
        self.assertFalse(labels("benchmarks/other/x.py"))

    def test_a_local_path_override_reads_the_folder_it_points_to(self):
        labels = self.labels({"rattle/tests/outside/MODULE.bazel": 'local_path_override(module_name = "x", path = "../../benchmarks")\n'})
        self.assertTrue(labels("benchmarks/rust/x.py"))
        self.assertFalse(labels("benchmarks2/rust/x.py"))
        # the workspace pointing at its own root reads nothing new
        labels = self.labels({"stack/crypto/MODULE.bazel": 'local_path_override(module_name = "rattle", path = "../../rattle")\n'})
        self.assertFalse(labels("benchmarks/rust/x.py"))

    def test_a_repository_rule_that_writes_a_path_outside_its_folder_makes_every_file_read(self):
        rule = 'def _i(rctx):\n    rctx.read("%s")\nr = repository_rule(implementation = _i)\n'
        self.assertTrue(self.labels({"rattle/bazel/r.bzl": rule % "../benchmarks/x"})("anything/at/all.txt"))
        self.assertFalse(self.labels({"rattle/bazel/r.bzl": rule % "//pkg:x"})("anything/at/all.txt"), "a label is not a path")
        self.assertFalse(self.labels({"rattle/bazel/r.bzl": rule % "locked/x"})("anything/at/all.txt"))
        self.assertFalse(self.labels({"rattle/bazel/r.bzl": 'x = "../a"\n'})("anything/at/all.txt"), "a plain .bzl file is no repository rule")

    def test_a_word_of_bazelrc_names_what_is_read(self):
        labels = self.labels({"rattle/.bazelrc": "build --workspace_status_command=%workspace%/benchmarks/status.sh\ntry-import %workspace%/user.bazelrc\n"})
        self.assertTrue(labels("benchmarks/status.sh"))
        self.assertTrue(labels("user.bazelrc"))
        self.assertFalse(labels("benchmarks/other.sh"))

    def test_a_change_that_edits_a_file_bazel_loads_skips_no_file(self):
        class Changed(Free):
            config_changed = True
        self.assertIsNone(U.reason("rattle/benchmarks/rust/bench.py", ROOT_BUILD, "rattle", None, Changed()))
        for f in ("rattle/.bazelignore", "rattle/user.bazelrc", "x/rules.bzl", "rattle/a/BUILD", "rattle/MODULE.bazel.lock"):
            self.assertTrue(U.BAZEL_FILE.search(f), f)
        self.assertFalse(U.BAZEL_FILE.search("rattle/benchmarks/build.py"))


class Joined(OtherWays):
    """A label of the root package that is put together out of pieces. A file may be called unread only when every string of the BUILD
    and .bzl files that could name it is a complete literal, given to a call or an attribute that takes labels; any other string that
    is, or may become, a label of the root package makes every file read."""

    SPELLINGS = (
        '"//:bench/" + n', '"//:bench/%s" % n', '"//:%s" % n', '"//:{}".format(n)', '"//:ben" + n', '"@rattle//:bench/" + n',
        '"//:" + n', '"//" + ":bench/" + n', '"".join(["//:", n])', '"//:bench/%s" % (n,)', '("//:bench/" + n)', '"//:bench/".join([n])',
        '"//:bench/{}/x".format(n)', '("//:bench/%s") % n', '("//:{}").format(n)', '("//:ben") + n', '(("//:ben" )) + n', 'Label("//:ben") + n', 'Label("//:ben")[0:] + n', '"//:bench/" . format(n)', '"//:bench/"\n+ n', '"//:bench/" # a word\n+ n', '"//:bench/"[:] + n',
    )

    def test_a_label_put_together_in_a_build_file_makes_every_file_read(self):
        for spelling in self.SPELLINGS:
            text = f"n = 'x'\nfilegroup(name = 't', srcs = [{spelling}])\n"
            self.assertTrue(self.labels({"rattle/pkg/BUILD.bazel": text})("benchmarks/rust/x.py"), spelling)

    def test_a_label_put_together_in_a_bzl_file_makes_every_file_read(self):
        for spelling in self.SPELLINGS:
            text = f"def m(n):\n    native.filegroup(name = 't', srcs = [{spelling}])\n"
            self.assertTrue(self.labels({"rattle/bazel/m.bzl": text})("benchmarks/rust/x.py"), spelling)
            text = f"def m(n):\n    return {spelling}\n"
            self.assertTrue(self.labels({"rattle/bazel/m.bzl": text})("benchmarks/rust/x.py"), spelling)

    # Each of them is `//:bench/x.py` when `n` is `ch/x.py`, `m` is `x` and `b` is `:bench/x.py`.
    BEHIND_FOR = ('[f % m for f in ["//:bench/%s.py"]]', '[r + b for r in ["//"]]', '[r + b for r in ("//", )]', '[f.format(m) for f in ["//:bench/{}.py"]]',
                  '[p + n for p in ["//:ben"]]', '[p + q for p in ["//:ben"] for q in [n]]', '[p + n for p in {"//:ben": 1}]',
                  '[p + n for p in [q for q in ["//:ben"]]]', '[p + n for p in ["//:ben"] if p]')
    INDEXED = ('[["//:ben"][0] + n]', '[["a", "//:ben"][1] + n]', '[{"k": "//:ben"}["k"] + n]', '[{"k": "//:ben"}.get("k") + n]', '[("//:ben", "a")[0] + n]',
               '[(["//:ben"] + ["a"])[0] + n]', '[["//:ben"] [0] + n]', '[["//:ben"] # a word\n[0] + n]')
    WHOLE = ('[("//:ben" if n else "//:x") + n]', '[("//:x" if not n else "//:ben") + n]')
    INTO_A_FORMAT = ('["%s.py" % "//:bench/x"]', '["%s/x.py" % "//:bench"]')

    def test_a_label_that_reaches_other_text_by_a_detour_is_in_doubt(self):
        scope = {"n": "ch/x.py", "m": "x", "b": ":bench/x.py"}
        for kind in ("BEHIND_FOR", "INDEXED", "WHOLE", "INTO_A_FORMAT"):
            for spelling in getattr(self, kind):
                with self.subTest(kind, spelling=spelling):
                    self.assertEqual(eval(spelling, dict(scope)), ["//:bench/x.py"], "the example is wrong")
                    self.assertTrue(U.in_doubt(f"filegroup(name = 't', srcs = {spelling})\n"))
                    self.assertTrue(U.in_doubt(f"def f(n, m, b):\n    native.filegroup(name = 't', srcs = {spelling})\n"))

    def test_a_format_that_is_given_plainly_is_in_doubt(self):
        for text in ('m(srcs = ["//:bench/%s.py"])\n', 'm(srcs = ["//:bench/{}.py"])\n', 'm(data = "//:{x}")\n'):
            self.assertTrue(U.in_doubt(text), text)

    def test_a_complete_label_beside_a_comprehension_or_an_index_reads_its_own_file_only(self):
        for text in ('[filegroup(name = n, srcs = ["//:bench/x.py"]) for n in ["a", "b"]]\n',
                     'filegroup(name = "t", srcs = ["//:bench/x.py"])\n\n[f(name = n) for n in ["a"]]\n',
                     'filegroup(name = "t", srcs = ["//:bench/x.py"] + glob(["a/*"]))\n',
                     'filegroup(name = "t", srcs = ["//:bench/x.py"] + [":" + n for n in ["a"]])\n',
                     'filegroup(name = NAMES[0], srcs = ["//:bench/x.py"], tags = ["a"][0:1])\n',
                     'f(data = select({"//cond:a": ["//:bench/x.py"], "//conditions:default": []}) + ["a"])\n'):
            self.assertFalse(U.in_doubt(text), text)
            self.assertEqual(U.plain_labels(text), ["bench/x.py"], text)

    def test_a_literal_that_is_assigned_or_given_to_a_call_that_is_not_listed_is_in_doubt(self):
        for text in ('prefix = "//:ben"\n', 'def f():\n    return "//:bench"\n', 'x = helper("//:bench/x.py")\n', 'x = {"k": "//:bench"}\n',
                     'X = ["//:bench/x.py"]\n', 'f(a = g("@rattle//:bench/x.py"))\n'):
            self.assertTrue(self.labels({"rattle/bazel/m.bzl": text})("anything/at/all.txt"), text)

    def test_a_literal_given_plainly_reads_its_own_file_only(self):
        for text in ('filegroup(name = "t", srcs = ["//:bench/x.py", "@rattle//:bench/y.py"])\n', 'f(default = Label("//:bench/x.py"))\n',
                     'cc_library(name = "l", data = select({"//cond:a": ["//:bench/x.py"], "//conditions:default": []}))\n',
                     'x = attr.label(default = "//:bench/x.py")\n'):
            labels = self.labels({"rattle/bazel/m.bzl": text})
            self.assertTrue(labels("bench/x.py"), text)
            self.assertFalse(labels("bench/z.py"), text)

    def test_a_joined_string_that_cannot_become_a_label_of_the_root_package_does_not_matter(self):
        text = ('a = "//library/" + n\nb = "%s/%s" % (n, m)\nc = "/".join(x)\nd = "@other//:" + n\n'
                'e = "".join(x)\nf = "cp %s $@" % n\ng = "//library/" + pkg\n')
        self.assertFalse(self.labels({"rattle/bazel/m.bzl": text})("bench/x.py"))

    def test_the_sites_of_the_tree_that_were_read_are_not_in_doubt_and_a_new_one_is(self):
        site = 'def _dep(name):\n    return "//" + name\n'
        self.assertFalse(self.labels({"rattle/bazel/crates.bzl": site})("bench/x.py"))
        self.assertTrue(self.labels({"rattle/bazel/other.bzl": site})("bench/x.py"))
        self.assertTrue(self.labels({"rattle/bazel/crates.bzl": site + 'def _x(name):\n    return "//" + name + ":x"\n'})("bench/x.py"), "a second site in the file")

    def test_what_a_random_spelling_reads_is_never_called_unread(self):
        rng = random.Random(363)
        label = "//:bench/rust/x.py"
        for case in range(200):
            cuts = sorted(rng.sample(range(2, len(label)), rng.randint(0, 3)))
            pieces = [label[a:b] for a, b in zip([0] + cuts, cuts + [len(label)])]
            names, lines, parts = {}, [], []
            for k, piece in enumerate(pieces):
                if rng.random() < 0.5:
                    names[f"v{k}"] = piece
                    lines.append(f'v{k} = "{piece}"')
                    parts.append(f"v{k}")
                else:
                    parts.append(f'"{piece}"')
            how = rng.choice(("+", "%", "format", "join", "paren", "for", "index"))
            if how == "+":
                expr = " + ".join(parts)
            elif how == "%":
                expr = '"' + "%s" * len(parts) + '" % (' + ", ".join(parts) + ",)"
            elif how == "format":
                expr = '"' + "{}" * len(parts) + '".format(' + ", ".join(parts) + ")"
            elif how == "join":
                expr = '"".join([' + ", ".join(parts) + "])"
            elif how == "for":
                expr = "[" + " + ".join(["p"] + parts[1:]) + f" for p in [{parts[0]}]][0]"
            elif how == "index":
                expr = " + ".join([f"[{parts[0]}][0]"] + parts[1:])
            else:
                expr = "(" + " + ".join(parts) + ")"
            scope = {}
            exec("\n".join(f"{n} = {v!r}" for n, v in names.items()), scope)
            really = eval(expr, scope)
            self.assertEqual(really, label, (case, expr))
            body = "\n".join(lines) + f"\nfilegroup(name = 't', srcs = [{expr}])\n"
            for path in ("rattle/pkg/BUILD.bazel", "rattle/bazel/m.bzl"):
                text = body if path.endswith("BUILD.bazel") else "\n".join(lines) + f"\ndef m():\n    native.filegroup(name = 't', srcs = [{expr}])\n"
                self.assertTrue(self.labels({path: text})(really.partition("//:")[2]), (path, text))


if __name__ == "__main__":
    unittest.main()
