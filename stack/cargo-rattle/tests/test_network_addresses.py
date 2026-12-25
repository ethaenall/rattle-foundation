# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""The two ways to another computer that are not in a manifest's path: Windows' second spelling of a device
path, and the folder of an index that a project's own `.rattle/config.toml` names.

Run: python3 -m unittest discover -s tests -v
"""

import json
import nturl2path
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import _cwd, cargo_rattle, run_cargo_rattle


class NetworkAddresses(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name).resolve()
        self.home, self.dir = top / "home", top / "work" / "program"
        self.home.mkdir()
        self.dir.mkdir(parents=True)
        for patch in (mock.patch.object(cargo_rattle, "_home", lambda: self.home),
                      mock.patch.object(cargo_rattle, "IndexSource", self.source)):
            patch.start()
            self.addCleanup(patch.stop)
        self.asked = []

    def source(self, where):
        self.asked.append(where)
        raise SystemExit(0)

    def test_the_second_spelling_of_a_device_path_is_another_computer(self):
        for text in ("\\??\\UNC\\host\\share", "/??/UNC/host/share", "\\??/UNC/host/share"):
            self.assertTrue(cargo_rattle.is_other_computer(text), text)
        for text in ("/home/a", "C:\\x", "a/??/b", "/a", "?"):
            self.assertFalse(cargo_rattle.is_other_computer(text), text)

    def test_a_file_address_is_judged_by_the_path_that_windows_makes_of_it(self):
        with mock.patch.object(cargo_rattle.urllib.request, "url2pathname", nturl2path.url2pathname):
            for text in ("file:///%3F%3F/UNC/host/share/a.zip", "file:///%5C%3F%3F%5CUNC%5Chost%5Cshare%5Ca.zip"):
                with self.subTest(text):
                    with self.assertRaises(SystemExit) as caught:
                        cargo_rattle.file_url_path(text)
                    self.assertIn("another computer", str(caught.exception))
            self.assertEqual(cargo_rattle.file_url_path("file:///C:/dir/a.zip"), "C:\\dir\\a.zip")

    def config(self, folder, index):
        (folder / ".rattle").mkdir(exist_ok=True)
        (folder / ".rattle/config.toml").write_text(
            '[registry]\ndefault = "it"\n[registries.it]\nindex = %s\n' % json.dumps(index))

    def test_a_project_cannot_name_an_index_on_another_computer(self):
        for index in ("//host/share", "\\\\host\\share", "/\\host/share", "\\\\host\\a://b", "\\??\\UNC\\host\\share"):
            for folder in (self.dir, self.dir.parent):
                self.config(folder, index)
                with self.subTest(index), _cwd(self.dir):
                    code, _, err = run_cargo_rattle("search", "x")
                self.assertEqual(self.asked, [])
                self.assertEqual(code, 1)
                self.assertIn("another computer", err)
                (folder / ".rattle/config.toml").unlink()

    def test_the_settings_of_the_home_folder_and_a_plain_folder_are_the_users(self):
        for folder, index in ((self.home, "//host/share"), (self.dir, "index"), (self.dir, "https://example.org/i/")):
            self.config(folder, index)
            with _cwd(self.dir):
                self.assertEqual(run_cargo_rattle("search", "x")[0], 0)
            (folder / ".rattle/config.toml").unlink()
        self.assertEqual(len(self.asked), 3)


if __name__ == "__main__":
    unittest.main()
