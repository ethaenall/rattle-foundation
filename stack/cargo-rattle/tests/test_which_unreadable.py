# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A folder on PATH that cannot be searched (a normal user with `/root/bin` left in PATH) is passed over, and
does not end a command with a traceback.

Run: python3 -m unittest discover -s tests -v
"""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import cargo_rattle


class Unreadable(unittest.TestCase):
    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "a folder without a mode is closed to a normal user on a POSIX system only")
    def test_a_folder_that_cannot_be_searched_is_passed_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            closed, open_ = Path(tmp) / "closed", Path(tmp) / "open"
            closed.mkdir()
            open_.mkdir()
            (open_ / "cc").write_text("#!/bin/sh\n")
            os.chmod(closed, 0)
            try:
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([str(closed / "bin"), str(open_)])}):
                    self.assertEqual(cargo_rattle.which_on_path("cc"), open_ / "cc")
                    self.assertIsNone(cargo_rattle.which_on_path("nothing-like-this"))
            finally:
                os.chmod(closed, stat.S_IRWXU)


if __name__ == "__main__":
    unittest.main()
