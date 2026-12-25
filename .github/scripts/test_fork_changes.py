"""Tests for fork_changes.py, on a throwaway Git repository."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import fork_changes as F


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class OnARepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        git(self.dir, "init", "-q", "-b", "main")
        git(self.dir, "config", "user.email", "t@example.invalid")
        git(self.dir, "config", "user.name", "t")
        git(self.dir, "config", "diff.renames", "true")
        for name in ("a.txt", "b.txt", "old.txt", "link"):
            (self.dir / name).write_text(name + "\n" * 20)
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-qm", "upstream")
        git(self.dir, "tag", "upstream")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self):
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-qm", "fork")
        return F.changed_files("upstream", cwd=self.dir)

    def test_edit_delete_rename_and_typechange_are_all_seen(self):
        (self.dir / "a.txt").write_text("changed\n")
        (self.dir / "b.txt").unlink()
        git(self.dir, "mv", "old.txt", "new.txt")
        (self.dir / "link").unlink()
        (self.dir / "link").symlink_to("a.txt")
        (self.dir / "added.txt").write_text("fork's own\n")
        changed = self.commit()
        # The rename is listed under the upstream name alone, even with
        # diff.renames on; the added file and the new name need no row.
        self.assertEqual(changed, {"a.txt": "M", "b.txt": "D", "old.txt": "D", "link": "T"})

    def test_untouched_fork_has_nothing(self):
        (self.dir / "added.txt").write_text("x\n")
        self.assertEqual(self.commit(), {})

    def clone(self, depth):
        """A clone of that depth, with upstream fetched the way tools/check.py does it."""
        (self.dir / "a.txt").write_text("changed\n")
        (self.dir / F.LIST).write_text('files:\n  - {"path": "a.txt", "change": "edited", "why": "w"}\n')
        scripts = self.dir / ".github" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy(F.__file__, scripts)
        self.commit()
        clone = self.dir / "clone"
        git(self.dir, "clone", "-q", "--depth", str(depth), self.dir.as_uri(), str(clone))
        git(clone, "fetch", "-q", "--no-tags", "origin", "+refs/tags/upstream:refs/check/upstream")
        shallow = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=clone, check=True, capture_output=True, text=True)
        self.assertEqual(shallow.stdout.strip(), "true")
        return clone

    def run_in(self, clone):
        done = subprocess.run([sys.executable, "-B", ".github/scripts/fork_changes.py", "refs/check/upstream"],
                              cwd=clone, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return done.returncode, done.stdout

    def test_a_shallow_clone_is_told_the_cause_and_the_cure(self):
        clone = self.clone(depth=1)
        code, out = self.run_in(clone)
        self.assertEqual((code, len(out.splitlines())), (1, 1), out)
        self.assertIn("this clone is shallow", out)
        self.assertIn("`git fetch --unshallow`", out)
        git(clone, "fetch", "-q", "--unshallow")
        self.assertEqual(self.run_in(clone), (0, "fork-changes: 1 upstream files changed, 1 rows\n"))

    def test_a_shallow_clone_that_reaches_upstream_is_checked(self):
        # Upstream needs a parent here, or a clone that reaches upstream would be a full one.
        git(self.dir, "commit", "-q", "--allow-empty", "-m", "upstream again")
        git(self.dir, "tag", "-f", "upstream")
        self.assertEqual(self.run_in(self.clone(depth=2)), (0, "fork-changes: 1 upstream files changed, 1 rows\n"))


class Problems(unittest.TestCase):
    changed = {"a": "M", "gone": "D", "moved": "D"}
    good = {"a": ("edited", "why"), "gone": ("deleted", "why"), "moved": ("renamed to `b`", "why")}

    def test_a_matching_list_passes(self):
        self.assertEqual(F.problems(self.changed, self.good), [])

    def test_missing_row(self):
        listed = dict(self.good)
        del listed["a"]
        self.assertEqual(F.problems(self.changed, listed), ["a differs from upstream but has no row"])

    def test_stale_row(self):
        listed = dict(self.good, extra=("edited", "why"))
        self.assertEqual(len(F.problems(self.changed, listed)), 1)
        self.assertIn("extra has a row", F.problems(self.changed, listed)[0])

    def test_empty_reason(self):
        listed = dict(self.good, a=("edited", ""))
        self.assertEqual(F.problems(self.changed, listed), ["a has no reason in its why"])

    def test_change_cell_must_match_the_diff(self):
        self.assertEqual(len(F.problems(self.changed, dict(self.good, gone=("edited", "w")))), 1)
        self.assertEqual(len(F.problems(self.changed, dict(self.good, a=("deleted", "w")))), 1)

    def test_rows_reads_the_real_table(self):
        listed = F.rows((F.ROOT / F.LIST).read_text())
        self.assertIn("NOTICE", listed)
        self.assertTrue(all(why for _, why in listed.values()))


if __name__ == "__main__":
    unittest.main()
