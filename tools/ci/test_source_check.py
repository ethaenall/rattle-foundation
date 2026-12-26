# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""source_check.py: which crates it translates, what it says, and that only a whole good run passes."""
import contextlib
import io
import os
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source_check as C  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
STAGE0 = "rattle/reference/stage0/stage0.sh"
LABELS = ["library/core", "compiler/base", "compiler/driver/files"]
LISTINGS = "compiler/backend/abi/tables/listings:table_listings"
HASH = "compiler/cli/source-hash:compiler_source"
ALL = [*LABELS, LISTINGS, HASH]
# stage0.sh's own two lines that decide what a refusal is.
KEPT = r"""cut -d' ' -f3- skipped | awk '/: its header is refused$/ || !/::_*[a-z][A-Za-z0-9_]*: /' > skipped.paths"""


def judged(status, output, folders=None, root=ROOT):
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        result = C.judge(status, output, folders or {}, root)
    return result, said.getvalue()


def chosen(*changed, root=ROOT):
    return C.affected(list(changed), ALL, root)


class Choice(unittest.TestCase):
    def test_a_changed_file_selects_its_crate(self):
        self.assertEqual(chosen("rattle/compiler/driver/files/src/lib.rt"), LABELS[2:])

    def test_a_deleted_module_selects_its_crate(self):
        # The checkout has no such file, as after the change that deletes it.
        self.assertEqual(chosen("rattle/compiler/driver/files/src/gone/disk.rt"), LABELS[2:])

    def test_the_listing_header_selects_the_generated_crate(self):
        for path in ("rattle/compiler/backend/abi/tables/listings/line.rt",
                     "rattle/compiler/backend/abi/tables/assembly/src/Print.antt"):
            self.assertEqual(chosen(path), [LISTINGS], path)

    def test_a_change_of_the_check_or_of_the_generator_selects_the_generated_crates(self):
        for path in ("rattle/bootstrap/steps.sh", "tools/ci/source_check.py", ".github/workflows/source-build.yml",
                     "rattle/bazel/hash_sources.sh", "rattle/compiler/proving/logic-hashes/quote.sh"):
            self.assertEqual(chosen(path), [LISTINGS, HASH], path)

    def test_a_change_elsewhere_selects_nothing(self):
        self.assertEqual(chosen("antt/crates/antt-elab/src/lib.rs", "rattle/reference/README.md",
                                "rattle/compiler/driver/files/specs/Allows.antt"), [])

    def test_a_change_of_the_front_end_selects_every_crate(self):
        for path in ("rattle/reference/src/Encoding/Constants.antt", "rattle/bootstrap/skipped",
                     "rattle/bootstrap/modules.sh", "rattle/compiler/syntax/specs/Ast.antt"):
            self.assertEqual(chosen(path), ALL, path)

    def test_a_change_of_what_the_front_end_mounts_selects_every_crate(self):
        for path in ("antt/lib/src/List.antt", "rattle/logic/semantics/language/src/Syntax.antt",
                     "rattle/bootstrap/backend/src/Source.antt", "rattle/compiler/base/specs/Text.antt",
                     "rattle/compiler/lemmas/src/Text.antt", "rattle/library/core/specs/Text/Char.antt"):
            self.assertEqual(chosen(path), ALL, path)

    def test_every_mount_and_link_of_the_front_end_is_covered(self):
        root = Path(os.path.realpath(ROOT))

        def named(path):
            # rattle/antt is a link to AnTT's folder.
            return re.sub(r"^rattle/antt/", "antt/", Path(os.path.realpath(path)).relative_to(root).as_posix())

        for project in ("rattle/reference", "rattle/reference/stage0"):
            mounts = json.loads((root / project / "antt-project.json").read_text(encoding="utf-8"))["mounts"]
            for folder in mounts.values():
                path = named(root / project / folder / "src" / "X.antt")
                self.assertRegex(path, C.EVERYWHERE)
        # A change of what a link of the reference points to counts under the link's name.
        links = [link for link in (root / "rattle" / "reference").rglob("*.antt") if link.is_symlink()]
        found = C.with_links([named(link) for link in links], root)
        for link in links:
            self.assertIn(link.relative_to(root).as_posix(), found)

    def test_a_link_stands_for_its_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "third_party").mkdir()
            (root / "rattle").mkdir()
            try:
                os.symlink("../third_party", root / "rattle" / "third_party")
            except OSError as error:
                self.skipTest(f"cannot make a link: {error}")
            # The first one goes through that link, as most links of the tree do.
            for link, target in (("rattle/compiler/driver/files/src/disk.rt", "rattle/third_party/a/disk.rt"),
                                 ("antt/lib/src/List.antt", "third_party/b/List.antt")):
                (root / link).parent.mkdir(parents=True)
                os.symlink(os.path.relpath(root / target, (root / link).parent), root / link)
            # Neither target exists, as after a change that deletes it.
            self.assertEqual(chosen("third_party/a/disk.rt", root=root), LABELS[2:])
            self.assertEqual(chosen("third_party/b/List.antt", root=root), ALL)

    def test_the_workflow_starts_for_what_selects_a_crate(self):
        text = (ROOT / ".github/workflows/source-build.yml").read_text(encoding="utf-8")
        filters = re.findall(r"^      - (\S+)$", text.split("    paths:\n")[1].split("  workflow_dispatch")[0], re.M)
        for path in ("antt/lib/src/List.antt", "rattle/bootstrap/steps.sh", "tools/ci/source_check.py"):
            self.assertTrue(any(path == f or f.endswith("/**") and path.startswith(f[:-2]) for f in filters), path)

    def test_the_generated_crates_are_crates_of_the_build(self):
        # By the whole label: a target that is renamed in its BUILD file would silently stop matching.
        steps = (ROOT / "rattle/bootstrap/steps.sh").read_text(encoding="utf-8")
        generator = steps.split("generate_sources() {")[1].split("\n}")[0]
        for label in C.GENERATED:
            package, target = label.split(":")
            # The build writes the crate, not only declares it.
            self.assertIn(f"build/{package}/src/lib.rt", generator, label)
            text = (ROOT / "rattle" / package / "BUILD.bazel").read_text(encoding="utf-8")
            self.assertIn(f'name = "{target}"', text, label)


class Verdict(unittest.TestCase):
    LINE = "error: skipped lacks files::disk::READ: a call in a static or a pattern's constant\n"

    def tree(self, tmp):
        src = Path(tmp) / "rattle" / "files" / "src"
        src.mkdir(parents=True)
        (src / "lib.rt").write_text("mod disk;\n", encoding="utf-8")
        (src / "disk.rt").write_text("use x;\n\nstatic READ: u8 = one();\n", encoding="utf-8")
        return {"files": src}

    def test_a_refusal_names_the_file_the_line_the_item_and_what_to_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            status, said = judged(1, self.LINE, self.tree(tmp), Path(tmp))
        self.assertEqual(status, 1)
        self.assertIn("rattle/files/src/disk.rt:3: static files::disk::READ", said)
        self.assertIn("Instead: the reference can't compute this value", said)
        self.assertNotIn("before it could judge", said)

    def test_a_refusal_is_red_even_if_the_script_ended_well(self):
        self.assertEqual(judged(0, self.LINE)[0], 1)

    def test_a_script_that_failed_in_another_way_is_red(self):
        status, said = judged(255, "out of memory\n")
        self.assertEqual(status, 1)
        self.assertIn("before it could judge", said)

    def test_a_good_run_passes(self):
        self.assertEqual(judged(0, "check: nothing was refused\n")[0], 0)


class Stage0(unittest.TestCase):
    """The parts of stage0.sh that this check stands on. The planted run in CI exercises them for real."""

    def text(self):
        return (ROOT / STAGE0).read_text(encoding="utf-8")

    def test_the_check_and_the_build_judge_refusals_by_the_same_line(self):
        self.assertEqual(self.text().count(KEPT), 1)
        self.assertLess(self.text().index(KEPT), self.text().index('if [ "$check" ]; then'))

    @unittest.skipIf(os.name == "nt", "runs lines of stage0.sh with bash")
    def test_a_crate_with_nothing_to_translate_stops_the_check(self):
        # The planted run has something to translate, so the script's own loop is run here on a list of batches.
        loop = re.search(r"^# A crate that is asked for and not translated.*?^done$", self.text(), re.M | re.S).group(0)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "batches").write_text("0 5 core\n5 9 compiler_base\n", encoding="utf-8")
            for asked, status in (("core compiler_base", 0), ("core files", 2), ("base", 2)):
                with self.subTest(asked=asked):
                    done = subprocess.run(["bash", "-euo", "pipefail", "-c", f'check=" {asked} "\n{loop}'], cwd=tmp,
                                          capture_output=True, text=True)
                    self.assertEqual(done.returncode, status, done.stderr)
                    if status:
                        self.assertIn(f"nothing to translate for the crate {asked.split()[-1]}", done.stderr)

    def test_the_check_fails_on_an_unlisted_refusal(self):
        found = re.search(r'refused=\$\(unlisted "\$SKIPPED" skipped\.paths\)\n  \[ -z "\$refused" \] \|\| '
                          r'\{ echo "\$refused" >&2; exit 1; \}', self.text())
        self.assertIsNotNone(found)


if __name__ == "__main__":
    unittest.main()
