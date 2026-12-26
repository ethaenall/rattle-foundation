# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""`pack` puts every file of the folder into the archive, and says which of them Git ignores: a file with a password is
often one of those.

Run: python3 -m unittest discover -s tests -v
"""

import os
import shutil
import subprocess
import unittest
import zipfile
from unittest import mock

from test_build import Base, cargo_rattle, write

GIT = shutil.which("git")


class Ignored(Base):
    def setUp(self):
        super().setUp()
        # the other tests of this folder pretend to have Linux's package: here `git.exe` has to be found
        system = mock.patch.object(cargo_rattle, "IS_WINDOWS", os.name == "nt")
        system.start()
        self.addCleanup(system.stop)
        os.environ["PATH"] = os.path.dirname(GIT) if GIT else ""
        self.folder = self.project("parser")

    def git(self, *argv):
        subprocess.run([GIT, "-C", str(self.folder), *argv], check=True, capture_output=True)

    def pack(self):
        status, _, err = self.run_in(self.work, "pack", str(self.folder))
        self.assertEqual(status, 0, err)
        with zipfile.ZipFile(self.work / "parser-0.1.0.zip") as archive:
            return err, archive.namelist()

    @unittest.skipUnless(GIT, "needs Git")
    def test_the_note_names_the_files_that_git_ignores_and_only_them(self):
        self.git("init", "-q")
        write(self.folder / ".gitignore", "/target\n.env\n/notes/\n")
        write(self.folder / ".env", "TOKEN=1\n")
        write(self.folder / "notes/a.txt", "x")
        write(self.folder / "target/debug/x", "x")
        write(self.folder / "new.txt", "not known to Git, and not ignored")
        err, names = self.pack()
        self.assertIn('note: Git ignores 2 files of this archive: ".env", "notes/a.txt".', err)
        self.assertIn("parser-0.1.0/.env", names)  # the bytes of an archive depend on the folder alone, not on Git
        os.unlink(self.folder / ".env")
        shutil.rmtree(self.folder / "notes")
        self.assertNotIn("Git ignores", self.pack()[0])

    @unittest.skipUnless(GIT and os.name == "posix", "needs Git, and a shell")
    def test_no_program_that_the_folder_s_settings_name_is_started(self):
        self.git("init", "-q")
        write(self.tmp / "look.sh", "#!/bin/sh\ntouch %s\n" % (self.tmp / "started")).chmod(0o755)
        self.git("config", "core.fsmonitor", str(self.tmp / "look.sh"))
        write(self.folder / ".env", "TOKEN=1\n")
        write(self.folder / ".gitignore", ".env\n")
        # Some Git versions never consult the monitor here. Check how we ran Git too.
        with mock.patch.object(subprocess, "run", wraps=subprocess.run) as calls:
            self.assertIn('".env"', self.pack()[0])
        self.assertFalse((self.tmp / "started").exists())
        git, = [call for call in calls.call_args_list if "ls-files" in call.args[0]]
        options = git.args[0][:git.args[0].index("ls-files")]
        self.assertIn(("-c", "core.fsmonitor=false"), zip(options, options[1:]))

    def test_a_folder_that_git_does_not_trust_is_said_and_the_archive_is_still_made(self):
        refused = subprocess.CompletedProcess([], 128, b"", b"fatal: detected dubious ownership in repository at 'x'\n")
        with mock.patch.object(cargo_rattle.subprocess, "run", return_value=refused):
            err, names = self.pack()
        self.assertIn("note: Git does not trust the owner of this folder", err)
        self.assertIn("parser-0.1.0/Rattle.json", names)
    @unittest.skipUnless(GIT and os.name == "posix", "needs Git, and a shell")
    def test_git_fetches_nothing_that_is_missing_in_the_folder(self):
        self.git("init", "-q")
        write(self.folder / ".gitignore", ".env\n")
        write(self.folder / ".env", "TOKEN=1\n")
        self.git("add", ".gitignore")
        blob = subprocess.run([GIT, "-C", str(self.folder), "rev-parse", ":.gitignore"], check=True, capture_output=True,
                              text=True).stdout.strip()
        # a partial clone that has neither the file nor its text, and says where the text is
        self.git("update-index", "--skip-worktree", ".gitignore")
        (self.folder / ".gitignore").unlink()
        (self.folder / ".git/objects" / blob[:2] / blob[2:]).unlink()
        write(self.tmp / "ssh.sh", "#!/bin/sh\ntouch %s\nexit 1\n" % (self.tmp / "started")).chmod(0o755)
        for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                           ("remote.origin.promisor", "true"), ("remote.origin.url", "ssh://example.org/x"),
                           ("protocol.ssh.allow", "always"), ("core.sshCommand", str(self.tmp / "ssh.sh"))):
            self.git("config", key, value)
        # A Git that never asks for the missing blob still needs the same restriction.
        with mock.patch.object(subprocess, "run", wraps=subprocess.run) as calls:
            self.pack()
        self.assertFalse((self.tmp / "started").exists())
        git, = [call for call in calls.call_args_list if "ls-files" in call.args[0]]
        self.assertEqual(git.kwargs["env"].get("GIT_ALLOW_PROTOCOL"), "none")

    def test_without_git_or_outside_a_repository_nothing_is_said(self):
        write(self.folder / ".env", "TOKEN=1\n")
        self.assertNotIn("Git ignores", self.pack()[0])
        os.environ["PATH"] = str(self.tmp / "empty")
        self.assertNotIn("Git ignores", self.pack()[0])


if __name__ == "__main__":
    unittest.main()
