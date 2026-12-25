"""Tests for no_secrets.py: what counts as a key, and what a PR cannot slip past it.

Every fake key here is glued together at run time, so this file itself holds no
key shape for GitHub's push protection or for the gate to find.
"""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import no_secrets as N

J = "".join
FAKE = {
    "GitHub token": J(["gh", "p_", "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"]),
    "AWS access key": J(["AK", "IA", "Q3EGRIUWQ7XKZ5ML"]),
    "Anthropic key": J(["sk-", "ant-", "api03-", "Zq8xK2pLm9Rt4Vw7Yb1Nc6"]),
    "private key": J(["-----BEGIN ", "OPENSSH PRIVATE", " KEY-----"]),
    "Slack token": J(["xo", "xb-", "1234567890-abcdefghij"]),
    "Google API key": J(["AI", "za", "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q"]),
    "Discord token": J(["MTA4", "NzY1NDMyMTA5ODc2NTQz", ".", "GaBcDe", ".", "x1Y2z3A4b5C6d7E8f9G0h1I2j3K4l"]),
}
CF = J(["Xk9", "fQ2mZ7rT4vL8pW1nB6yC3hJ5sD0gA9eU2iO7k"])


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Lines(unittest.TestCase):
    def test_each_provider_shape_is_found(self):
        for rule, key in FAKE.items():
            self.assertIn(rule, N.line_finds(f'token = "{key}"'), rule)

    def test_a_cloudflare_token_assigned_in_a_script_is_found(self):
        for line in (f"CLOUDFLARE_API_TOKEN={CF}", f'export CF_API_TOKEN="{CF}"',
                     f"  api_key: {CF}", f'"accountId": "{CF}"'.replace("accountId", "account_id")):
            self.assertEqual(N.line_finds(line), ["secret assigned a literal"], line)

    def test_values_from_the_environment_are_fine(self):
        for line in ("CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}",
                     'token = os.environ["CLOUDFLARE_API_TOKEN"]', "API_TOKEN=$CLOUDFLARE_API_TOKEN",
                     "let secret = read_secret_from_the_environment();",
                     'password = "your_password_here_please_change1"'):
            self.assertEqual(N.line_finds(line), [], line)

    def test_a_key_after_an_escape_or_an_underscore_is_found(self):
        for rule in ("AWS access key", "Discord token", "GitHub token"):
            self.assertIn(rule, N.line_finds('"a\\n' + FAKE[rule] + '"'), rule)
            self.assertIn(rule, N.line_finds("X_" + FAKE[rule]), rule)
            for before in ("\\x20", "\\u0022", "\\033", "\\b", "%3D", "x\0"):
                self.assertIn(rule, N.line_finds('"a' + before + FAKE[rule] + '\0x"'), before)

    def test_a_key_after_a_color_or_the_escape_of_a_mail_is_found(self):
        shapes = {**FAKE, "OpenAI key": J(["sk", "-", CF, CF[:9]])}
        for rule in ("AWS access key", "Discord token", "GitHub token", "OpenAI key"):
            for before in ("\x1b[32m", "\\x1b[0m", "\\033[1;32m", "=3D", "\\33", "\\7", "\\x9", "\\U00000020", "`n", "%u0020", "\\s", "%s", "\\u{1b}[32m", "\\x1b[38:5:1m", "\\N{ESC}[1m", "^[[32m", "%1B[32m", "`e[0m", "%-5s"):
                self.assertIn(rule, N.line_finds("a" + before + shapes[rule]), before)

    def test_a_key_beside_a_letter_of_another_script_in_utf16_is_found(self):
        for rule in ("AWS access key", "Discord token", "GitHub token"):
            for code in ("utf-16-le", "utf-16-be"):
                for around in ("\u6625%s\u6625", "\u0141%s\u0141", "\u4100%s\u4100"):
                    line = (around % FAKE[rule]).encode(code).decode("utf-8", "replace")
                    self.assertIn(rule, N.line_finds(line), (code, around))

    def test_a_path_or_a_width_is_no_key(self):
        for line in ("C:\\ask-the-community-about-this-problem-before-you-open-an-issue",
                     "width: 100%desk-with-a-long-kebab-case-name-that-goes-on-and-on-x",
                     "`ask-the-2-users-about-a-long-thing-that-goes-on-and-on-xx`", "C:\\dsk-backup-2026-12-23-of-the-whole-machine-of-us"):
            self.assertEqual(N.line_finds(line), [], line)

    def test_a_long_line_takes_a_moment(self):
        for line in ("a" * 200_000, "a\0" * 100_000, "password" * 20_000):
            started = time.process_time()
            N.line_finds(line)
            self.assertLess(time.process_time() - started, 10, line[:8])

    def test_dotted_names_are_not_discord_tokens(self):
        self.assertEqual(N.line_finds("mathlib.Algebra.Lie.NonUnitalNonAssocAlgebra.LieHom.to_non_unital_alg_hom-to_fun"), [])

    def test_the_marker_silences_only_the_assignment_rule(self):
        self.assertEqual(N.line_finds(f'let secret = "server-only-discount-7f3a91"; // not-a-secret'), [])
        self.assertEqual(N.line_finds(f'key = "{FAKE["GitHub token"]}"  # not-a-secret'), ["GitHub token"])


class Files(unittest.TestCase):
    def test_key_and_environment_files_are_refused(self):
        for path in (".env", "app/.env.production", "deploy/.dev.vars", "id_ed25519", "certs/site.pem",
                     "x/.oci/config", ".wrangler/config/default.toml", "infra/prod.tfvars", "credentials.json"):
            self.assertIsNotNone(N.file_find(path), path)

    def test_ordinary_files_and_examples_are_fine(self):
        for path in (".env.example", "id_ed25519.pub", "stack/keyring/src/lib.rs", "docs/keys.md", "wrangler.toml"):
            self.assertIsNone(N.file_find(path), path)


class History(unittest.TestCase):
    """The gate reads every commit of a change, and only what it adds."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        git(self.dir, "init", "-q", "-b", "main")
        git(self.dir, "config", "user.email", "t@example.invalid")
        git(self.dir, "config", "user.name", "t")
        self.commit("a.txt", "hello\n")
        self.base = git(self.dir, "rev-parse", "HEAD").strip()

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, path, text):
        p = self.dir / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-qm", path)

    def run_gate(self, *args):
        return subprocess.run([sys.executable, "-B", str(Path(N.__file__)), *args], cwd=self.dir,
                              capture_output=True, text=True)

    def test_a_key_added_then_deleted_is_still_refused(self):
        self.commit("deploy.sh", f"CLOUDFLARE_API_TOKEN={CF}\n")
        self.commit("deploy.sh", "CLOUDFLARE_API_TOKEN=$CF\n")
        r = self.run_gate(self.base, "HEAD")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("deploy.sh:1  secret assigned a literal", r.stdout)
        self.assertNotIn(CF, r.stdout + r.stderr, "the gate printed the key it found")

    def test_removing_an_old_key_is_allowed(self):
        self.commit("old.sh", f"CLOUDFLARE_API_TOKEN={CF}\n")
        base = git(self.dir, "rev-parse", "HEAD").strip()
        self.commit("old.sh", "echo gone\n")
        self.assertEqual(self.run_gate(base, "HEAD").returncode, 0)

    def test_an_added_key_file_is_refused_and_a_clean_change_passes(self):
        self.commit("src/lib.rs", "pub fn f() {}\n")
        self.assertEqual(self.run_gate(self.base, "HEAD").returncode, 0)
        self.commit(".env", "DEBUG=1\n")
        r = self.run_gate(self.base, "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertIn(".env  environment file", r.stdout)

    def test_a_file_whose_name_git_quotes_is_still_read(self):
        self.commit("d\u00e9ploiement.sh", f"CLOUDFLARE_API_TOKEN={CF}\n")
        r = self.run_gate(self.base, "HEAD")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('ploiement.sh:1  secret assigned a literal', r.stdout)

    def test_a_key_file_under_a_name_git_quotes_or_ends_with_a_tab_is_refused(self):
        for path in ("cl\u00e9.pem", "my key.pem"):
            base = git(self.dir, "rev-parse", "HEAD").strip()
            self.commit(path, "x\n")
            r = self.run_gate(base, "HEAD")
            self.assertEqual(r.returncode, 1, path + r.stdout + r.stderr)
            self.assertIn("key file", r.stdout)
    def test_no_name_or_text_of_a_file_hides_a_key(self):
        key = FAKE["AWS access key"] + "\n"
        for path, text in (("na\tme", key), ("n\u00e4me \"x\"", key), ("f", "++ x\n" + key), ("f", "x\rdiff --git a b\r" + key),
                           ("f", "\0\n" + key), ("a b/a b", key)):
            with self.subTest(path=path, text=text):
                base = git(self.dir, "rev-parse", "HEAD").strip()
                self.commit(path, text)
                r = self.run_gate(base, "HEAD")
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("AWS access key", r.stdout)
                git(self.dir, "reset", "-q", "--hard", base)

    def test_an_attribute_hides_no_key(self):
        self.commit(".gitattributes", "k.txt -diff\n")
        self.commit("k.txt", FAKE["AWS access key"] + "\n")
        self.assertEqual(self.run_gate(self.base, "HEAD").returncode, 1)

    def test_an_empty_key_file_is_refused(self):
        self.commit("a\tb.pem", "")
        self.assertEqual(self.run_gate(self.base, "HEAD").returncode, 1)

    def test_a_key_that_only_a_merge_commit_adds_is_refused(self):
        git(self.dir, "checkout", "-q", "-b", "pr")
        self.commit("b.txt", "b\n")
        git(self.dir, "checkout", "-q", "main")
        self.commit("c.txt", FAKE["AWS access key"] + "\n")  # main's own, which the change doesn't add
        git(self.dir, "checkout", "-q", "pr")
        git(self.dir, "merge", "-q", "--no-commit", "main")
        git(self.dir, "commit", "-qm", "merge")
        self.assertEqual(self.run_gate("main", "HEAD").returncode, 0)
        git(self.dir, "reset", "-q", "--hard", "HEAD~1")
        git(self.dir, "merge", "-q", "--no-commit", "main")
        self.commit("d.txt", FAKE["AWS access key"] + "\n")
        r = self.run_gate("main", "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertIn("d.txt:1  AWS access key", r.stdout)

    def test_a_key_that_only_a_merge_of_three_adds_is_refused(self):
        for name in ("one", "two"):
            git(self.dir, "checkout", "-q", "-b", name, self.base)
            self.commit(name + ".txt", name + "\n")
        git(self.dir, "checkout", "-q", "main")
        self.commit("c.txt", FAKE["AWS access key"] + "\n")
        key_in_main = git(self.dir, "rev-parse", "HEAD").strip()
        git(self.dir, "checkout", "-q", "-b", "pr", self.base)
        self.commit("p.txt", "p\n")
        git(self.dir, "merge", "-q", "--no-commit", "one", "two", "main")
        tree = git(self.dir, "write-tree").strip()
        parents = [x for name in ("HEAD", "one", "two", "main") for x in ("-p", name)]
        clean = git(self.dir, "commit-tree", tree, *parents, "-m", "merge").strip()
        self.assertEqual(self.run_gate(key_in_main, clean).returncode, 0)
        (self.dir / "d.txt").write_text(FAKE["AWS access key"] + "\n")
        git(self.dir, "add", "d.txt")
        tree = git(self.dir, "write-tree").strip()
        r = self.run_gate(key_in_main, git(self.dir, "commit-tree", tree, *parents, "-m", "merge").strip())
        self.assertEqual(r.returncode, 1)
        self.assertIn("d.txt:1  AWS access key", r.stdout)

    def test_a_key_in_a_message_a_name_or_wide_letters_is_refused(self):
        key = FAKE["AWS access key"]
        for path, text, message in (("a.txt", "a\n", "try " + key), ("d/" + key, key + "\n", "x"), ("b.txt", "MY_" + key + "\n", "x")):
            with self.subTest(path=path, message=message):
                self.commit(path, text)
                git(self.dir, "commit", "--amend", "-qm", "subject\n\n" + message)
                r = self.run_gate(self.base, "HEAD")
                self.assertEqual(r.returncode, 1)
                self.assertIn("AWS access key", r.stdout)
                self.assertNotIn(key, r.stdout)  # what is printed ends in a public log
                git(self.dir, "reset", "-q", "--hard", self.base)
        self.commit("a.txt", "a\n")
        plain = subprocess.run(["git", "cat-file", "commit", "HEAD"], cwd=self.dir, check=True, capture_output=True).stdout
        for old, new in ((b"author t", b"author " + key.encode()), (b"\n\n", b"\nnote " + key.encode() + b"\n\n"),
                         (b"\n\n", b"\n\nx\0\n" + key.encode() + b"\n")):
            with self.subTest(new=new):
                made = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--literally", "--stdin"], cwd=self.dir, check=True,
                                      capture_output=True, input=plain.replace(old, new, 1)).stdout.decode().strip()
                r = self.run_gate(self.base, made)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertNotIn(key, r.stdout)
        git(self.dir, "reset", "-q", "--hard", self.base)
        for coding in ("utf-16-le", "utf-16-be"):
            with self.subTest(coding):
                (self.dir / "w.txt").write_bytes(("\ufeffx\n" + key + "\n").encode(coding))
                git(self.dir, "add", "-A")
                git(self.dir, "commit", "-qm", "wide")
                self.assertEqual(self.run_gate(self.base, "HEAD").returncode, 1)
                git(self.dir, "reset", "-q", "--hard", self.base)

    def test_staged_mode_reads_the_index(self):
        (self.dir / "k.txt").write_text(FAKE["AWS access key"] + "\n")
        git(self.dir, "add", "k.txt")
        r = self.run_gate("--staged")
        self.assertEqual(r.returncode, 1)
        self.assertIn("k.txt:1  AWS access key", r.stdout)


if __name__ == "__main__":
    unittest.main()
