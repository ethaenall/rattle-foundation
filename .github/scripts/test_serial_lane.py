"""antt/devloop.sh: a lane that is run one at a time (DEVLOOP_SERIAL=1) fails when a step in its middle fails."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "antt" / "devloop.sh"

# Three lanes: all steps pass, one fails before its last command, one fails with its own number at the end.
LANES = """
passes() { echo first; true; echo last; }
fails_midway() { echo first; false; echo last; }
fails_at_the_end() { echo first; return 7; }
"""


def bash_has_associative_arrays():
    bash = shutil.which("bash")
    if not bash:
        return False
    said = subprocess.run([bash, "--version"], capture_output=True, text=True).stdout
    found = re.search(r"version (\d+)\.", said)
    return bool(found) and int(found[1]) >= 4


def function(name):
    """The text of one function of devloop.sh, as it stands there."""
    found = re.search(r"^%s\(\) \{\n.*?^\}\n" % name, SCRIPT.read_text(encoding="utf-8"), re.M | re.S)
    assert found, "devloop.sh has no function %s" % name
    return found[0]


@unittest.skipUnless(bash_has_associative_arrays(), "devloop.sh needs bash 4")
class SerialLane(unittest.TestCase):
    def run_lane(self, step, serial):
        with tempfile.TemporaryDirectory() as folder:
            script = "\n".join([
                "set -euo pipefail", "declare -A LANE_PID=()", "declare -A LANE_STATUS=()",
                function("lane"), function("join"), LANES,
                "lane one %s" % step, "echo started", "join one", "echo went on"])
            env = dict(os.environ, ISOLATED=folder, DEVLOOP_SERIAL="1" if serial else "")
            return subprocess.run([shutil.which("bash"), "-c", script], env=env, capture_output=True, text=True, timeout=60)

    def test_a_lane_whose_steps_pass_lets_the_run_go_on(self):
        for serial in (True, False):
            with self.subTest(serial=serial):
                done = self.run_lane("passes", serial)
                self.assertEqual((done.returncode, done.stdout), (0, "started\nfirst\nlast\nwent on\n"), done.stderr)

    def test_a_step_that_fails_in_the_middle_of_a_lane_fails_the_lane(self):
        for serial in (True, False):
            with self.subTest(serial=serial):
                done = self.run_lane("fails_midway", serial)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("the step above failed (lane one, status 1)", done.stdout)
                self.assertNotIn("last", done.stdout)
                self.assertNotIn("went on", done.stdout)

    def test_the_status_of_the_failing_step_is_kept(self):
        for serial in (True, False):
            with self.subTest(serial=serial):
                self.assertEqual(self.run_lane("fails_at_the_end", serial).returncode, 7)


if __name__ == "__main__":
    unittest.main()
