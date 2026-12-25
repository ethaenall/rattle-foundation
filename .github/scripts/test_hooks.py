# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The local git hooks run no code of a branch that somebody else wrote, neither on checkout nor on commit."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipIf(os.name == "nt", "the hooks are bash scripts")
class HookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.ran = self.dir / "ran"
        up = self.dir / "up"
        shutil.copytree(ROOT / "tools/hooks", up / "tools/hooks")
        (up / "tools/no-core-in-checkout.sh").write_text("#!/bin/bash\nexit 0\n")
        (up / "tools/no-core-in-checkout.sh").chmod(0o755)
        self.git(up, "init", "-q", "-b", "main")
        self.commit(up, "base")
        self.git(up, "checkout", "-q", "-b", "theirs")
        marker = "#!/bin/bash\necho x >> '%s'\n" % self.ran
        for file in ("tools/hooks/post-checkout", "tools/hooks/pre-commit", "tools/no-core-in-checkout.sh"):
            (up / file).write_text(marker)
            (up / file).chmod(0o755)
        self.commit(up, "theirs")
        self.git(up, "checkout", "-q", "main")
        self.clone = self.dir / "clone"
        self.git(self.dir, "clone", "-q", str(up), str(self.clone))

    def git(self, cwd, *args, **env):
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd,
                              capture_output=True, text=True, env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, **env})
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout + done.stderr

    def commit(self, cwd, text):
        self.git(cwd, "add", "-A")
        return self.git(cwd, "commit", "-q", "--allow-empty", "-m", text)

    def install(self):
        return subprocess.run(["bash", "tools/hooks/install.sh"], cwd=self.clone, capture_output=True, text=True)

    def test_a_branch_of_somebody_else_runs_nothing(self):
        self.git(self.clone, "config", "core.hooksPath", "tools/hooks")  # what the docs once said
        self.assertEqual(self.install().returncode, 0)
        self.git(self.clone, "checkout", "-q", "origin/theirs")
        said = self.commit(self.clone, "a commit on their branch")
        self.assertFalse(self.ran.exists())
        self.assertIn("NOT RUN", said)

    def test_every_spelling_of_the_old_setting_is_taken_back(self):
        everywhere = self.dir / "gitconfig"
        for where, value in (("--local", "tools/hooks/"), ("--local", "./tools/hooks"),
                             ("--local", str(self.clone / "tools/hooks")), ("--global", "tools/hooks")):
            with self.subTest(where=where, value=value):
                everywhere.write_text("")
                env = {"GIT_CONFIG_GLOBAL": str(everywhere)}
                self.git(self.clone, "config", where, "core.hooksPath", value, **env)
                done = subprocess.run(["bash", "tools/hooks/install.sh"], cwd=self.clone, capture_output=True, text=True,
                                      env={**os.environ, **env})
                self.assertEqual(done.returncode, 0, done.stderr)
                self.git(self.clone, "checkout", "-q", "origin/theirs", **env)
                self.git(self.clone, "checkout", "-q", "main", **env)
                self.assertFalse(self.ran.exists())

    def test_a_setting_that_stays_is_said_and_not_called_gone(self):
        other = self.dir / "other"
        other.write_text("[core]\n\thooksPath = tools/hooks\n")
        self.git(self.clone, "config", "extensions.worktreeConfig", "true")
        for args in (("--worktree", "core.hooksPath", "tools/hooks"), ("--local", "include.path", str(other))):
            with self.subTest(args):
                self.git(self.clone, "config", *args)
                done = self.install()
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("STILL", done.stderr)
                self.assertNotIn("no longer", done.stdout)
                self.git(self.clone, "config", args[0], "--unset-all", args[1])

    def test_a_folder_of_another_worktree_is_a_tree_too(self):
        self.git(self.clone, "config", "core.hooksPath", str(self.clone / "tools/hooks"))
        side = self.dir / "side"
        self.git(self.clone, "worktree", "add", "-q", str(side), "origin/main")
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--allow-empty",
                               "-m", "x"], cwd=side, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("install.sh", done.stderr)
        done = subprocess.run(["bash", "tools/hooks/install.sh"], cwd=side, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.git(self.clone, "checkout", "-q", "origin/theirs")
        self.assertFalse(self.ran.exists())

    def test_a_setting_of_another_worktree_is_said(self):
        self.git(self.clone, "config", "core.hooksPath", "tools/hooks")
        self.git(self.clone, "config", "extensions.worktreeConfig", "true")
        side = self.dir / "side"
        self.git(self.clone, "worktree", "add", "-q", str(side), "origin/main")
        self.git(side, "config", "--worktree", "core.hooksPath", "tools/hooks")
        done = self.install()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(str(side), done.stderr)

    def test_a_hook_that_is_a_link_into_the_tree_is_said(self):
        for name in ("post-checkout", "pre-commit"):
            with self.subTest(name):
                hook = self.clone / ".git/hooks" / name
                hook.symlink_to("../../tools/hooks/" + name)
                done = self.install()
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("is a link into", done.stderr)
                if name == "pre-commit":
                    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit",
                                           "--allow-empty", "-m", "x"], cwd=self.clone, capture_output=True, text=True)
                    self.assertNotEqual(done.returncode, 0)
                    self.assertIn("install.sh", done.stderr)
                hook.unlink()

    def test_a_folder_of_your_own_in_the_tree_is_said_and_stays(self):
        (self.clone / ".mine").mkdir()
        self.git(self.clone, "config", "core.hooksPath", ".mine")
        done = self.install()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(".mine", done.stderr)
        self.assertEqual(self.git(self.clone, "config", "core.hooksPath").strip(), ".mine")

    def test_a_link_that_a_branch_can_replace_is_said(self):
        # The setting names a link to the right folder, or a hook goes through one to a file outside.
        up = self.dir / "up"
        (up / "tools/h").symlink_to("../.git/hooks")
        (up / "tools/t").symlink_to(shutil.which("true"))
        self.commit(up, "links")
        self.git(self.clone, "pull", "-q", "origin", "main")
        self.git(self.clone, "config", "core.hooksPath", "tools/h")
        done = self.install()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("a branch that you look at can fill", done.stderr)
        self.git(self.clone, "config", "--unset", "core.hooksPath")
        self.assertEqual(self.install().returncode, 0)
        hook = self.clone / ".git/hooks/post-checkout"
        hook.symlink_to("../../tools/t")
        done = self.install()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("is a link into the checked-out tree", done.stderr)
        hook.unlink()
        hook.symlink_to(shutil.which("true"))
        self.assertEqual(self.install().returncode, 0)

    def test_a_setting_of_another_worktree_that_names_no_folder_yet_is_said(self):
        self.git(self.clone, "config", "extensions.worktreeConfig", "true")
        side = self.dir / "side"
        self.git(self.clone, "worktree", "add", "-q", str(side), "origin/main")
        self.git(side, "config", "--worktree", "core.hooksPath", ".mine")
        done = self.install()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("STILL", done.stderr)
        self.git(side, "config", "--worktree", "core.hooksPath", str(self.dir))
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("do not run there", done.stderr)

    def test_a_folder_of_your_own_with_the_same_name_keeps_its_setting(self):
        (self.clone / "mine/tools/hooks").mkdir(parents=True)
        self.git(self.clone, "config", "core.hooksPath", "mine/tools/hooks")
        self.assertEqual(self.install().returncode, 1)
        self.assertIn("mine/tools/hooks", self.git(self.clone, "config", "core.hooksPath"))

    def test_a_setting_for_a_folder_that_is_not_there_stays(self):
        # Also if a worktree was removed by hand, so that its tools/hooks is no more there than the setting's folder.
        self.git(self.clone, "worktree", "add", "-q", str(self.dir / "side"), "origin/main")
        shutil.rmtree(self.dir / "side")
        self.git(self.clone, "config", "core.hooksPath", ".mine")
        self.assertEqual(self.install().returncode, 1)
        self.assertEqual(self.git(self.clone, "config", "core.hooksPath"), ".mine\n")

    def test_the_old_setting_is_taken_back_where_git_has_its_folder_elsewhere(self):
        shutil.rmtree(self.clone)
        self.git(self.dir, "clone", "-q", "--separate-git-dir", str(self.dir / "elsewhere"), str(self.dir / "up"), str(self.clone))
        self.git(self.clone, "config", "core.hooksPath", "tools/hooks")
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.dir / "elsewhere/hooks/pre-commit").exists())

    def test_the_right_folder_named_through_a_link_is_said(self):
        up = self.dir / "up"
        (up / "tools/h").symlink_to("../.git/hooks")
        self.commit(up, "a link")
        self.git(self.clone, "pull", "-q", "origin", "main")
        (self.dir / "l").symlink_to(self.clone / "tools/h")
        for value, code in ((str(self.dir / "l"), 1), (f"{self.clone}//tools/h", 1), (f"{self.clone}/.git/../tools/h", 1),
                            (".git/hooks", 0), (f"{self.clone}/.git/hooks/", 0),
                            # Slashes and dots that change nothing are no way around.
                            (".git//hooks", 0), (".git/./hooks/.", 0), ("./.git/hooks", 0), (f"{self.clone}//.git/hooks", 0), (f"{self.dir}//clone/.git/hooks//", 0)):
            self.git(self.clone, "config", "core.hooksPath", value)
            done = self.install()
            self.assertEqual(done.returncode, code, value + done.stderr)
        # The same for a worktree with a setting of its own.
        self.git(self.clone, "config", "--unset", "core.hooksPath")
        self.git(self.clone, "config", "extensions.worktreeConfig", "true")
        side = self.dir / "side"
        self.git(self.clone, "worktree", "add", "-q", str(side), "origin/main")
        for value, says in ((f"{self.dir}//clone/tools/h", "STILL"), (str(self.dir / "l"), "roundabout"),
                            (f"{self.clone}/.git//hooks", None), (f"{self.clone}/./.git/hooks", None)):
            self.git(side, "config", "--worktree", "core.hooksPath", value)
            done = self.install()
            self.assertEqual(done.returncode, 1 if says else 0, value + done.stderr)
            self.assertIn(says or "", done.stderr)

    def test_a_link_in_place_of_the_folder_is_not_written_through(self):
        hooks = self.clone / ".git/hooks"
        shutil.rmtree(hooks)
        hooks.symlink_to("../tools/hooks")
        done = self.install()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is a link", done.stderr)

    def test_a_clone_with_the_old_setting_is_told_at_the_next_commit(self):
        self.git(self.clone, "config", "core.hooksPath", "tools/hooks")
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--allow-empty",
                               "-m", "x"], cwd=self.clone, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("install.sh", done.stderr)

    def test_a_toolchain_file_of_a_branch_stops_the_guards(self):
        self.assertEqual(self.install().returncode, 0)
        for file in ("rust-toolchain", "rust-toolchain.toml", "antt/rust-toolchain", "antt/rust-toolchain.toml",
                     "antt/.Cargo/config.toml"):
            with self.subTest(file):
                self.git(self.clone, "checkout", "-q", "-B", "one", "origin/main")
                (self.clone / file).parent.mkdir(parents=True, exist_ok=True)
                (self.clone / file).write_text("[toolchain]\npath = '/nowhere'\n")
                self.git(self.clone, "add", "-A")
                self.assertIn("NOT RUN", self.commit(self.clone, "a toolchain"))
        for hook in ("pre-commit", "pre-push"):
            self.assertIn("{,antt/}rust-toolchain{,.toml}", (ROOT / "tools/hooks" / hook).read_text())

    def test_the_guards_run_on_a_branch_of_ours_and_when_told_to(self):
        self.assertEqual(self.install().returncode, 0)
        self.git(self.clone, "checkout", "-q", "-b", "ours")
        (self.clone / "x.txt").write_text("x\n")
        self.assertNotIn("NOT RUN", self.commit(self.clone, "ours"))
        (self.clone / "tools/no-core-in-checkout.sh").write_text("#!/bin/bash\necho x >> '%s'\n" % self.ran)
        self.git(self.clone, "add", "-A")
        self.git(self.clone, "commit", "-q", "-m", "changed", RATTLE_HOOKS_TRUST="1")
        self.assertTrue(self.ran.exists())

    def test_install_refuses_on_a_branch_whose_hooks_differ_from_main(self):
        self.git(self.clone, "checkout", "-q", "origin/theirs")
        done = self.install()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("origin/main", done.stderr)
        self.assertFalse((self.clone / ".git/hooks/pre-commit").exists())

    def test_a_hook_that_is_not_ours_stays(self):
        hook = self.clone / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\n")
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(hook.read_text(), "#!/bin/sh\n")

    def test_no_document_tells_people_to_point_git_at_the_folder(self):
        for file in ("tools/README.md", "docs/project/DOCUMENTATION.yaml", "docs/project/SECURITY-BASELINE.md",
                     "tools/hooks/pre-commit", "tools/hooks/pre-push"):
            self.assertNotIn("core.hooksPath tools/hooks", (ROOT / file).read_text(encoding="utf-8"), file)


if __name__ == "__main__":
    unittest.main()
