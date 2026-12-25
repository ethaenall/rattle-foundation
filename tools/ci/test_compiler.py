# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""compiler.py: a download is used only when its sum is the pinned one, and only its one member is unpacked."""
import contextlib
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compiler as C  # noqa: E402

URL = "https://github.com/rattle-foundation/rattle/releases/download/v1/rattle-x86_64-linux.tar.gz"


def targz(files, links=(), mode="w:gz"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        for name, target in links:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            t.addfile(info)
    return buf.getvalue()


def pin(blob, binary=None, url=URL):
    """`binary`: the bytes of the compiler inside the archive (the archive itself when it is a bare executable)."""
    inner = blob if binary is None else binary
    return {"url": url, "sha256": hashlib.sha256(blob).hexdigest(), "binary_sha256": hashlib.sha256(inner).hexdigest(), "member": "rattle"}


def serve(blob):
    def fetcher(url, dest):
        Path(dest).write_bytes(blob)
    return fetcher


class Pin(unittest.TestCase):
    def test_the_file_in_the_repository_is_valid_and_pins_a_release_of_this_organization(self):
        seed = C.load()
        self.assertEqual(C.problems(seed), [])
        self.assertTrue(C.pinned(seed))
        self.assertTrue(seed["url"].startswith("https://github.com/rattle-foundation/rattle/releases/download/"))

    def test_a_complete_pin_is_pinned(self):
        self.assertTrue(C.pinned(pin(b"x")))

    def test_half_a_pin_is_wrong_not_unpinned(self):
        self.assertTrue(C.problems({"url": URL, "sha256": ""}))
        self.assertTrue(C.problems({"url": "", "sha256": "a" * 64}))
        self.assertFalse(C.pinned({"url": URL, "sha256": ""}))

    def test_an_address_that_is_not_a_github_release_is_refused(self):
        for url in ("http://github.com/a/b/releases/download/v1/x", "https://example.com/rattle", "https://github.com/a/b/archive/main.tar.gz"):
            self.assertTrue(C.problems(pin(b"x", url=url)), url)

    def test_an_unreadable_pin_file_is_a_problem(self):
        self.assertTrue(C.problems(C.load("/no/such/file")))

    def test_a_sum_in_capitals_or_too_short_is_refused(self):
        self.assertTrue(C.problems({"url": URL, "sha256": "A" * 64}))
        self.assertTrue(C.problems({"url": URL, "sha256": "a" * 63}))


class Fetch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "build" / "rattle"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_compiler_in_an_archive_is_unpacked_and_made_executable(self):
        blob = targz({"rattle-1/rattle": b"binary", "rattle-1/LICENSE": b"text"})
        digest = C.fetch(pin(blob, b"binary"), self.out, serve(blob))
        self.assertEqual(self.out.read_bytes(), b"binary")
        self.assertEqual(digest, hashlib.sha256(b"binary").hexdigest())
        if os.name != "nt":  # Windows has no execute bit
            self.assertTrue(self.out.stat().st_mode & 0o100)

    def test_a_download_with_another_sum_is_refused_and_nothing_is_written(self):
        blob = targz({"rattle": b"binary"})
        with self.assertRaises(SystemExit) as e:
            C.fetch(pin(blob, b"binary"), self.out, serve(blob + b"x"))
        self.assertIn("refused", str(e.exception))
        self.assertFalse(self.out.exists())

    def test_a_compiler_in_the_archive_that_is_not_the_pinned_one_is_refused_and_removed(self):
        blob = targz({"rattle-1/rattle": b"other"})
        with self.assertRaises(SystemExit) as e:
            C.fetch(pin(blob, b"binary"), self.out, serve(blob))
        self.assertIn("refused", str(e.exception))
        self.assertFalse(self.out.exists())

    def test_a_pin_without_the_sum_of_the_compiler_is_not_usable(self):
        blob = targz({"rattle": b"binary"})
        seed = pin(blob, b"binary")
        del seed["binary_sha256"]
        self.assertTrue(C.problems(seed))
        self.assertFalse(C.pinned(seed))

    def test_the_kept_compiler_is_used_without_a_download(self):
        blob = targz({"rattle-1/rattle": b"binary"})
        kept = Path(self.tmp.name) / "kept"
        kept.mkdir()
        (kept / "rattle").write_bytes(b"binary")
        def never(url, dest):
            raise AssertionError("downloaded")
        digest = C.fetch(pin(blob, b"binary"), self.out, never, cache=kept)
        self.assertEqual(self.out.read_bytes(), b"binary")
        self.assertEqual(digest, hashlib.sha256(b"binary").hexdigest())

    def test_a_kept_file_with_another_sum_is_not_trusted(self):
        blob = targz({"rattle-1/rattle": b"binary"})
        kept = Path(self.tmp.name) / "kept"
        kept.mkdir()
        (kept / "rattle").write_bytes(b"poisoned")
        C.fetch(pin(blob, b"binary"), self.out, serve(blob), cache=kept)
        self.assertEqual(self.out.read_bytes(), b"binary")
        self.assertEqual((kept / "rattle").read_bytes(), b"binary")

    def test_a_download_is_kept_for_the_next_run(self):
        blob = targz({"rattle-1/rattle": b"binary"})
        kept = Path(self.tmp.name) / "kept"
        C.fetch(pin(blob, b"binary"), self.out, serve(blob), cache=kept)
        self.assertEqual((kept / "rattle").read_bytes(), b"binary")

    def test_an_empty_pin_is_refused_before_any_download(self):
        def never(url, dest):
            raise AssertionError("downloaded")
        with self.assertRaises(SystemExit):
            C.fetch({"url": "", "sha256": ""}, self.out, never)

    def test_an_archive_with_two_candidates_is_refused(self):
        blob = targz({"a/rattle": b"1", "b/rattle": b"2"})
        with self.assertRaises(SystemExit):
            C.fetch(pin(blob, b"1"), self.out, serve(blob))

    def test_a_link_named_like_the_compiler_is_not_taken(self):
        blob = targz({"x/other": b"1"}, links=[("rattle", "/etc/passwd")])
        with self.assertRaises(SystemExit):
            C.fetch(pin(blob), self.out, serve(blob))

    def test_an_xz_archive_is_unpacked_like_a_gzip_one(self):
        blob = targz({"rattle-x86_64-linux/rattle": b"binary", "rattle-x86_64-linux/LICENSE": b"text"}, mode="w:xz")
        C.fetch(pin(blob, b"binary", url=URL.replace(".tar.gz", ".tar.xz")), self.out, serve(blob))
        self.assertEqual(self.out.read_bytes(), b"binary")

    def test_a_bare_executable_is_accepted(self):
        blob = b"\x7fELF not an archive"
        C.fetch(pin(blob), self.out, serve(blob))
        self.assertEqual(self.out.read_bytes(), blob)

    def test_the_command_line_says_not_pinned_with_status_one(self):
        f = Path(self.tmp.name) / "pin.json"
        f.write_text(json.dumps({"seed": {"url": "", "sha256": ""}}))
        self.assertEqual(C.main(["status", "--pin", str(f)]), 1)
        f.write_text(json.dumps({"seed": pin(b"x")}))
        self.assertEqual(C.main(["status", "--pin", str(f)]), 0)
        self.assertEqual(C.main(["sha256", "--pin", str(f)]), 0)
        f.write_text(json.dumps({"seed": {"url": "", "sha256": ""}}))
        self.assertEqual(C.main(["sha256", "--pin", str(f)]), 1)
        f.write_text(json.dumps({"seed": {"url": "ftp://x", "sha256": "1"}}))
        self.assertEqual(C.main(["status", "--pin", str(f)]), 2)


OPENS = re.compile(r"[/r\"']")


def rust_code(text):
    """The text of a Rust source with every comment (line, doc and block, which nest) blanked out and nothing else changed:
    a `//` inside a string, a raw string or a character literal is not a comment, and what follows it stays."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "//":
            while i < n and text[i] != "\n":
                i += 1
        elif two == "/*":
            depth = 0
            while i < n:
                if text[i:i + 2] == "/*":
                    depth, i = depth + 1, i + 2
                elif text[i:i + 2] == "*/":
                    depth, i = depth - 1, i + 2
                    if depth == 0:
                        break
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
            out.append(" ")
        elif c == "r" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) and text[i + 1:i + 2] in ('"', "#"):
            j = i + 1
            while j < n and text[j] == "#":
                j += 1
            if j < n and text[j] == '"':
                close = '"' + "#" * (j - i - 1)
                end = text.find(close, j + 1)
                end = n if end < 0 else end + len(close)
                out.append(text[i:end])
                i = end
            else:
                out.append(c)
                i += 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif c == "'":
            # a character literal ('a', '\n', '"') is closed within a few characters; a lifetime ('a) is not
            lit = re.match(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^\\'])'", text[i:i + 12])
            if lit:
                out.append(lit.group(0))
                i += len(lit.group(0))
            else:
                out.append(c)
                i += 1
        else:
            # nothing opens before the next of these four, so all of it is taken at once
            following = OPENS.search(text, i + 1)
            end = following.start() if following else n
            out.append(text[i:end])
            i = end
    return "".join(out)


STAMP = "ab" * 32
SUM = "cd" * 32
REPO = "rattle-foundation/rattle"


def api(runs, artifacts):
    """A GET that answers like GitHub: `artifacts` is what `?name=main-compiler-STAMP` finds, `runs` maps a run id to (run, its artifacts)."""
    asked = []

    def get(url, token):
        asked.append(url)
        if "/actions/artifacts" in url:
            page = int((re.search(r"[?&]page=(\d+)", url) or [0, 1])[1])
            return {"artifacts": artifacts[100 * (page - 1):100 * page]}
        rid = int(re.search(r"/runs/(\d+)", url).group(1))
        run, listed = runs.get(rid, ({}, []))
        return {"artifacts": listed} if url.split("?")[0].endswith("/artifacts") else run
    get.asked = asked
    return get


def of_main(rid=7, **change):
    run = {"id": rid, "head_branch": "main", "head_repository_id": 1, "repository_id": 1}
    run.update(change)
    return {"name": f"main-compiler-{STAMP}", "expired": False, "workflow_run": run}


RUN = {"event": "push", "path": C.PUBLISHER, "head_branch": "main", "status": "completed", "conclusion": "success", "head_repository": {"full_name": REPO}}
LISTED = [{"name": f"main-compiler-sha-{STAMP}-{SUM}", "expired": False}, {"name": f"main-compiler-{STAMP}", "expired": False}]


class Published(unittest.TestCase):
    """What main says about its compiler: the cache may hold an entry that a pull request stored under main's key."""

    def sums(self, runs, artifacts, **kw):
        return C.main_sums(STAMP, REPO, "t", get=api(runs, artifacts))

    def test_the_sum_that_a_push_to_main_published_is_found(self):
        self.assertEqual(self.sums({7: (RUN, LISTED)}, [of_main()]), {SUM})

    def test_nothing_published_is_nothing_and_not_an_error(self):
        self.assertEqual(self.sums({}, []), set())

    def test_an_artifact_of_a_pull_request_or_a_fork_is_not_main(self):
        self.assertEqual(self.sums({7: (RUN, LISTED)}, [of_main(head_branch="feature")]), set())
        self.assertEqual(self.sums({7: (RUN, LISTED)}, [of_main(head_repository_id=2)]), set(), "a branch of a fork that is called main")

    def test_a_run_that_is_not_a_successful_push_of_the_publishing_workflow_of_this_repository_is_not_main(self):
        for change in ({"event": "pull_request"}, {"path": ".github/workflows/ci.yml"}, {"head_branch": "x"}, {"conclusion": "failure"},
                       {"status": "in_progress"}, {"head_repository": {"full_name": "someone/rattle"}}, {"head_repository": None}):
            run = dict(RUN, **change)
            self.assertEqual(self.sums({7: (run, LISTED)}, [of_main()]), set(), change)

    def test_an_expired_artifact_and_a_name_of_another_tree_are_not_taken(self):
        listed = [{"name": f"main-compiler-sha-{STAMP}-{SUM}", "expired": True}, {"name": f"main-compiler-sha-{'ef' * 32}-{SUM}", "expired": False},
                  {"name": f"main-compiler-sha-{STAMP}-XYZ", "expired": False}]
        self.assertEqual(self.sums({7: (RUN, listed)}, [of_main()]), set())
        self.assertEqual(self.sums({7: (RUN, LISTED)}, [dict(of_main(), expired=True)]), set())

    def test_two_runs_that_published_two_sums_give_both_and_a_run_is_asked_once(self):
        other = "12" * 32
        runs = {7: (RUN, LISTED), 8: (RUN, [{"name": f"main-compiler-sha-{STAMP}-{other}", "expired": False}])}
        get = api(runs, [of_main(7), of_main(8), of_main(7)])
        self.assertEqual(C.main_sums(STAMP, REPO, "t", get=get), {SUM, other})
        self.assertEqual(sum(1 for u in get.asked if u.split("?")[0].endswith("/runs/7")), 1)

    def test_artifacts_of_forks_that_fill_the_first_pages_do_not_hide_what_main_published(self):
        forks = [of_main(100 + n, head_repository_id=2) for n in range(250)]
        self.assertEqual(self.sums({7: (RUN, LISTED)}, forks + [of_main()]), {SUM})

    def test_no_page_is_asked_for_after_the_one_with_main_s_run_and_never_more_than_the_limit(self):
        forks = [of_main(100 + n, head_repository_id=2) for n in range(100 * (C.PAGES + 2))]
        for artifacts, pages in (([of_main()], 1), ([of_main()] + forks, 1), (forks, C.PAGES)):
            get = api({7: (RUN, LISTED)}, artifacts)
            C.main_sums(STAMP, REPO, "t", get=get)
            self.assertEqual(sum(1 for u in get.asked if "/actions/artifacts" in u), pages)

    def test_a_stamp_or_a_repository_that_is_not_one_is_refused_before_anything_is_asked(self):
        get = api({}, [])
        for stamp, repo in (("../x", REPO), (STAMP, "a/b/c"), (STAMP[:-1], REPO), (STAMP, "x y/z")):
            with self.assertRaises(ValueError):
                C.main_sums(stamp, repo, "t", get=get)
        self.assertEqual(get.asked, [])

    def test_the_api_is_the_only_host_that_is_asked(self):
        with self.assertRaises(SystemExit):
            C.api_get("https://example.com/x", "secret")

    def test_the_stamp_is_the_end_of_the_key_of_main(self):
        self.assertEqual(C.stamp_of_key(f"rattle-compiler-{'11' * 32}-{STAMP}"), STAMP)
        for key in ("", None, f"rattle-compiler-{'11' * 32}-none", f"rattle-seed-{'11' * 32}", f"x/rattle-compiler-{'11' * 32}-{STAMP}"):
            with self.assertRaises(ValueError):
                C.stamp_of_key(key)

    def test_the_command_verifies_a_file_only_when_main_published_its_sum(self):
        import contextlib
        good = Path(tempfile.mkdtemp()) / "rattle"
        good.write_bytes(b"compiler")
        sums = {hashlib.sha256(b"compiler").hexdigest()}
        orig = C.main_sums
        try:
            C.main_sums = lambda stamp, repo, token, get=None: sums
            for data, want in ((b"compiler", 0), (b"another", 1)):
                good.write_bytes(data)
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    got = C.main(["verify", "--stamp", STAMP, "--repo", REPO, "--file", str(good)])
                self.assertEqual(got, want, err.getvalue())
            C.main_sums = lambda *a, **k: set()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(C.main(["verify", "--stamp", STAMP, "--repo", REPO, "--file", str(good)]), 1, "nothing published")
                self.assertEqual(C.main(["main-sums", "--stamp", STAMP, "--repo", REPO]), 1)

            def broken(*a, **k):
                raise OSError("no network")
            C.main_sums = broken
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(C.main(["verify", "--stamp", STAMP, "--repo", REPO, "--file", str(good)]), 2, "a question that cannot be asked is a no")
        finally:
            C.main_sums = orig


class Stamp(unittest.TestCase):
    """A compiler of main is found by the hash of the trees it was built from: the same tree finds it, any other tree does not."""

    def setUp(self):
        import subprocess
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.run_git = lambda *a: subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True, text=True,
                                                 env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                                                      "GIT_COMMITTER_EMAIL": "t@t"})
        self.run_git("init", "-q")
        self.write("rattle/compiler/a.rs", "one")
        self.write("rattle/library/b.rs", "two")
        self.write("docs/x.md", "doc")
        self.commit("first")
        self.seed = pin(b"seed")
        self.seed["binary_sha256"] = hashlib.sha256(b"seed").hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, text):
        f = Path(self.root) / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    def commit(self, msg):
        self.run_git("add", "-A")
        self.run_git("commit", "-q", "-m", msg)

    def key(self):
        return C.cache_key(self.seed, "HEAD", self.root)

    def test_the_command_prints_the_stamp_that_the_key_ends_in(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(C.main(["stamp", "--root", self.root]), 0)
        self.assertTrue(self.key().endswith("-" + out.getvalue().strip()), out.getvalue())

    def test_fresh_the_same_trees_have_the_same_key_whatever_else_changed(self):
        before = self.key()
        self.write("docs/x.md", "another doc")
        for path in ("antt/docs/a.md", "antt/fixtures/f.antt", "antt/crates/antt-elab/tests/t.rs", "antt/tools/words/w.py", "antt/mathlib/M.antt",
                     "antt/kernels/judge/examples/e.rs", "rattle/tests/x/a.rt", "rattle/docs/a.md"):
            self.write(path, "other")
        self.commit("docs and the rest")
        self.assertEqual(self.key(), before)

    def test_stale_a_change_to_any_tree_of_the_compiler_changes_the_key(self):
        before = self.key()
        for path in ("rattle/compiler/a.rs", "rattle/library/b.rs", "rattle/bazel/new.bzl", "rattle/bootstrap.sh", "rattle/reference/r.antt",
                     "rattle/logic/l.antt", "rattle/antt/BUILD.bazel", "antt/crates/antt-elab/src/lib.rs", "antt/crates/antt-elab/build.rs",
                     "antt/Cargo.lock", "antt/lib/std/s.antt", "antt/port/seplogic/p.antt", "antt/kernels/proved/kernel/src/lib.rs",
                     "antt/tools/cfg/recheck.toml", "x86-model/X86/a.lean"):
            self.write(path, "changed " + path)
            self.commit(path)
            after = self.key()
            self.assertNotEqual(after, before, path)
            before = after

    def test_seed_only_another_seed_is_another_key_and_the_key_names_it(self):
        mine = self.key()
        self.seed["binary_sha256"] = hashlib.sha256(b"newer seed").hexdigest()
        self.assertNotEqual(self.key(), mine)
        self.assertTrue(mine.startswith("rattle-compiler-" + hashlib.sha256(b"seed").hexdigest() + "-"))

    def test_a_key_is_never_empty_and_an_unpinned_seed_has_none(self):
        self.assertRegex(self.key(), r"^rattle-compiler-[0-9a-f]{64}-[0-9a-f]{64}$")
        with self.assertRaises(SystemExit):
            C.cache_key({"url": "", "sha256": ""}, "HEAD", self.root)

    def test_every_folder_that_the_bootstrap_scripts_read_is_in_the_stamp(self):
        """A list by hand was wrong twice. The folders that bootstrap.sh and bootstrap/steps.sh name (inside rattle/, or beside it
        as ../NAME) must be inputs, so that a script that starts to read one more makes this fail."""
        import re
        repo = Path(__file__).resolve().parents[2]
        scripts = [repo / "rattle/bootstrap.sh", repo / "rattle/bootstrap/steps.sh"]
        if not all(s.is_file() for s in scripts):
            self.skipTest("this tree has no bootstrap scripts")
        text = "\n".join(line for s in scripts for line in s.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
        # `x86-model` is named through `${X86_MODEL:-../x86-model}`; build/ is what the script writes
        beside = set(re.findall(r"(?<![\w./])\.\./([A-Za-z][\w-]*)", text))
        inside = set(re.findall(r"(?<![\w./-])([a-z][\w-]*)/", text)) - {"build", "release"}
        self.assertIn("antt", beside)
        self.assertIn("x86-model", beside)
        for name in sorted(beside):
            self.assertTrue(C.is_input(f"{name}/src/probe.rs"), f"../{name} is read by the bootstrap scripts")
        # the folders of rattle/ (a copy of the scripts alone, as the planted bugs run in, has none: then the known ones)
        folders = {d.name for d in (repo / "rattle").iterdir() if d.is_dir()} if (repo / "rattle/compiler").is_dir() else \
            {"compiler", "library", "bazel", "bootstrap", "reference", "logic", "antt", "docs", "tests", "examples", "third_party", "tools"}
        for name in sorted(inside & folders):
            self.assertTrue(C.is_input(f"rattle/{name}/probe"), f"{name}/ is read by the bootstrap scripts")

    def test_the_stamp_and_the_plan_use_one_rule(self):
        import plan
        for path, built in (("antt/crates/antt-elab/src/lib.rs", True), ("rattle/logic/a.antt", True), ("antt/docs/a.md", False)):
            self.assertEqual(plan.build([path], "pull_request", {}, root=Path(__file__).resolve().parents[2], timings={}, pinned=True)["bazel"]["compiler"],
                             C.is_input(path), path)

    def test_a_link_under_an_input_points_to_an_input(self):
        """The blob of a symlink is only its target's path: a link to a file that the rule refuses would hide an edit of that file
        (many sources of the compiler are links into third_party). Every link under an input, chains too, must end in inputs."""
        import posixpath
        import subprocess
        repo = Path(__file__).resolve().parents[2]
        listing = subprocess.run(["git", "ls-tree", "-r", "-z", "HEAD", "--", "rattle", "antt", "x86-model"], cwd=repo, capture_output=True,
                                 text=True, encoding="utf-8", errors="replace")
        if listing.returncode or not listing.stdout:
            self.skipTest("this tree has no git history to walk")
        files, links = set(), []
        for entry in listing.stdout.split("\0"):
            meta, _, path = entry.partition("\t")
            if meta.startswith("120000"):
                links.append((path, meta.split()[2]))
            elif meta:
                files.add(path)
        targets = subprocess.run(["git", "cat-file", "--batch"], cwd=repo, input="".join(b + "\n" for _, b in links), capture_output=True,
                                 text=True, encoding="utf-8", errors="replace").stdout
        body = {}
        pos = 0
        for path, blob in links:
            header_end = targets.index("\n", pos)
            size = int(targets[pos:header_end].split()[2])
            body[path] = targets[header_end + 1:header_end + 1 + size]
            pos = header_end + 2 + size
        bad = self._links_outside(files, body)
        self.assertEqual(bad[:10], [], f"{len(bad)} link(s) under an input end in a file that is not an input")

    @staticmethod
    def _links_outside(files, body):
        """The links (path -> where the chain ends) that lie under an input and end in something that is not one."""
        import posixpath
        folders = {p.rsplit("/", 1)[0] for p in files | set(body)}
        bad = []
        for path in sorted(body):
            if not C.is_input(path):
                continue
            here, hops = path, 0
            while here in body and hops < 20:
                here = posixpath.normpath(posixpath.join(posixpath.dirname(here), body[here]))
                hops += 1
                is_folder = here not in files and here not in body and any(f == here or f.startswith(here + "/") for f in folders)
                if not C.is_input(here + "/x" if is_folder else here):
                    bad.append(f"{path} -> {here}")
                    break
        return bad

    def test_a_link_that_ends_outside_the_inputs_is_found(self):
        """The same walk, on a made-up tree: a link, a chain of two, a link to a folder, and a link that stays inside."""
        files = {"rattle/compiler/ok.rt", "antt/docs/x.md", "rattle/third_party/t/a.rt", "antt/fixtures/f/a.antt"}
        body = {"rattle/compiler/a.rt": "../../antt/docs/x.md",       # ends in a file that is left out
                "rattle/compiler/b.rt": "a.rt",                         # a chain that ends there too
                "rattle/compiler/c.rt": "../third_party/t/a.rt",         # ends in third_party, which is an input
                "rattle/compiler/d": "../../antt/fixtures/f",             # a folder that is left out
                "rattle/compiler/e.rt": "ok.rt"}
        found = self._links_outside(files, body)
        self.assertEqual([f.split(" -> ")[0] for f in found], ["rattle/compiler/a.rt", "rattle/compiler/b.rt", "rattle/compiler/d"])

    def test_no_source_of_a_linked_crate_includes_what_the_stamp_cannot_see(self):
        """Any include_str!, include_bytes!, include! or #[path] of a non-test source of a crate or kernel must name a file that
        is an input, and a form that cannot be read (a computed path) is red, so that somebody looks."""
        import posixpath
        import re
        repo = Path(__file__).resolve().parents[2]
        antt = repo / "antt"
        if not (antt / "crates").is_dir():
            self.skipTest("this tree has no antt")
        found = re.compile(r"(include_str!|include_bytes!|include!|#\[\s*path\s*=)")
        literal = re.compile(r'\s*\(?\s*"([^"\n]*)"\s*[\)\]]')
        mounted_for_tests = lambda f: self._only_for_tests(f)  # noqa: E731
        bad = []
        for root in ("crates", "kernels"):
            for f in sorted((antt / root).rglob("*.rs")):
                rel = f.relative_to(antt).as_posix()
                if {"tests", "examples", "benches"} & set(rel.split("/")[:3]) or mounted_for_tests(f):
                    continue
                text = rust_code(f.read_text(encoding="utf-8", errors="replace"))
                for m in found.finditer(text):
                    lit = literal.match(text, m.end())
                    if not lit:
                        bad.append(f"{rel}: a form that cannot be read: {text[m.start():m.start() + 70]!r}")
                        continue
                    bases = [posixpath.dirname(rel)]
                    if m.group(1).startswith("#") and not f.name == "mod.rs":
                        bases.append(posixpath.join(posixpath.dirname(rel), f.stem))
                    for base in bases:
                        target = posixpath.normpath(posixpath.join("antt", base, lit.group(1)))
                        if not C.is_input(target):
                            bad.append(f"{rel}: {lit.group(1)} (is not an input)")
                            break
        self.assertEqual(bad[:10], [], f"{len(bad)} include(s) that the stamp cannot see")

    def test_a_comment_is_not_an_include_and_a_string_does_not_hide_one(self):
        code = rust_code
        for comment in ("// depend on antt-text can include!() it.\nfn a() {}", "/// docs: include_str!(x)\nfn a() {}", "//! include!(x)\n",
                        "/* include!(a) */ fn a() {}", "/* outer /* include!(a) */ include!(b) */ fn a() {}",
                        "fn a() {} // #[path = \"x\"]"):
            self.assertNotRegex(code(comment), r"include|path", comment)
        # a `//` in a string, a raw string and a character literal opens no comment: the include after it is code
        for real in ('let u = "http://x"; include!("a.rs");', 'let u = r#"//"#; include!("a.rs");', "let q = '\"'; include!(\"a.rs\");",
                     "let q = '/'; let r = '/'; include!(\"a.rs\");", 'let u = "\\"//"; include!("a.rs");',
                     "fn f<'a>(x: &'a str) { include!(\"a.rs\"); }"):
            self.assertIn('include!("a.rs")', code(real), real)
        self.assertEqual(code("a // b\nc"), "a \nc")
        self.assertEqual(code("a /* b\nc */ d").count("\n"), 1)

    def _only_for_tests(self, f):
        """True when the module of this file, or of a folder above it inside src, is mounted only under #[cfg(test)]."""
        import re
        here = f
        while here.parent.name and "src" in here.parts:
            name = here.stem if here.is_file() else here.name
            for parent in (here.parent / "mod.rs", here.parent.parent / (here.parent.name + ".rs"), here.parent / "lib.rs", here.parent / "main.rs"):
                if parent.is_file() and re.search(r"#\[cfg\(test\)\][^;{}]*?\bmod\s+" + re.escape(name) + r"\s*;",
                                                parent.read_text(encoding="utf-8", errors="replace")):
                    return True
            if here.parent.name == "src":
                return False
            here = here.parent
        return False

    def test_a_path_is_an_input_only_by_the_rule(self):
        for path in ("rattle/compiler/x", "rattle/bootstrap.sh", "antt/crates/antt-elab/src/lib.rs", "antt/crates/antt-elab/src/tests/mod.rs",
                     "antt/Cargo.toml", "x86-model/a", "rattle/logic/a", "rattle/third_party/x/a.rt", "antt/third_party/sha2/src/a.rs"):
            self.assertTrue(C.is_input(path), path)
        for path in ("docs/a.md", "rattle/docs/a.md", "rattle/tests/a.rt", "antt/README.md", "antt/docs/x.md", "stack/http/a.rt", ".github/a.yml",
                     "antt/crates/antt-elab/tests/a.rs", "antt/fixtures/a", "tools/ci/a.py"):
            self.assertFalse(C.is_input(path), path)

    def test_a_tree_at_another_revision_is_read_from_git_not_from_the_files(self):
        before = self.key()
        self.write("rattle/compiler/a.rs", "uncommitted")
        self.assertEqual(self.key(), before)
        self.commit("changed")
        self.assertNotEqual(self.key(), before)
        self.assertEqual(C.cache_key(self.seed, "HEAD~1", self.root), before)


if __name__ == "__main__":
    unittest.main()
