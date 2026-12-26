# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle toolchain install VERSION`, `update` and `list --available`.

A web server on this computer plays both places that the real command reads: the site, with
releases.json, and GitHub, with one folder of files per tag and a SHA256SUMS in it. The
"archives" are a few bytes: a stand-in `rattle` and `std/std.rti`. No test reaches the network,
and ~/.rattle is a folder of the test.

Run: python3 -m unittest discover -s tests -v
"""

import hashlib
import http.server
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from test_cargo_rattle import SCRIPT, _cwd, cargo_rattle, interface_package, run_cargo_rattle

LINUX = ("linux", "x86_64")
WINDOWS = ("windows", "x86_64")
FILES = (("rattle", b"#!/bin/sh\necho one\n", 0o755), ("std/std.rti", b"std", 0o644))
WINDOWS_FILES = (("rattle.exe", b"MZ stand-in", 0o755), ("std/std.rti", b"std", 0o644))


def tar_xz(entries):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:xz") as archive:
        for entry in entries:
            if isinstance(entry, tarfile.TarInfo):
                archive.addfile(entry)
                continue
            name, data, bits = entry
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), bits
            archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


def zip_of(entries, links=()):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data, bits in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100000 | bits) << 16
            archive.writestr(info, data)
        for name, target in links:
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, target)
    return out.getvalue()


def special(name, kind, target):
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, target
    return info


class Server:
    """Serves `files`, a dict from path to bytes. `cut` maps a path to the number of bytes to send
    before the connection is closed although more were announced; `delay` holds back the body of
    a path for that many seconds."""

    def __init__(self):
        self.files, self.cut, self.delay, self.log = {}, {}, {}, []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.log.append(self.path)
                data = outer.files.get(self.path)
                if data is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                time.sleep(outer.delay.get(self.path, 0))
                try:
                    self.wfile.write(data[:outer.cut.get(self.path, len(data))])
                    self.wfile.flush()
                except OSError:
                    pass
                self.close_connection = True

            def log_message(self, *args):
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()

    def downloads(self):
        return [p for p in self.log if "/dl/" in p and not p.endswith("SHA256SUMS")]


class Case(unittest.TestCase):
    def setUp(self):
        self.enterContext(interface_package())
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.home = self.base / "home" / ".rattle"
        self.work = self.base / "work"
        self.work.mkdir()
        self.server = Server()
        self.addCleanup(self.server.close)
        self.system = LINUX
        for patch in (mock.patch.object(cargo_rattle, "_toolchains_home", lambda: self.home),
                      mock.patch.object(cargo_rattle, "_release_system", lambda: self.system),
                      mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("RATTLE_COMPILER", None)
        os.environ["RATTLE_SITE"] = self.server.url
        os.environ["RATTLE_DOWNLOAD_BASE"] = self.server.url + "/dl"
        self.releases = []

    # What the server holds.
    def publish(self, version, archive=None, *, system=LINUX, tamper=None, lie_sums=None,
                lie_bytes=None, extra=None, needs=("python>=3.11",), preview=True, more=()):
        """Add a release with one archive for `system`. `tamper` is what is served instead of
        the archive; `lie_sums` what SHA256SUMS says; `lie_bytes` the size that the list gives."""
        windows = system[0] == "windows"
        file = "rattle-%s-%s.%s" % (system[1], system[0], "zip" if windows else "tar.xz")
        if archive is None:
            archive = zip_of(WINDOWS_FILES) if windows else tar_xz(FILES)
        sha = hashlib.sha256(archive).hexdigest()
        entry = {"product": "rattle", "os": system[0], "arch": system[1], "file": file,
                 "bytes": lie_bytes or len(archive), "unpacked_bytes": 100, "sha256": sha,
                 "sha512": hashlib.sha512(archive).hexdigest(), "needs": list(needs)}
        entry.update(extra or {})
        tag = "v" + version
        release = {"version": version, "tag": tag, "date": "2026-12-23", "preview": preview,
                   "artifacts": [entry] + list(more)}
        self.releases = [r for r in self.releases if r["version"] != version] + [release]
        self.server.files["/releases.json"] = json.dumps(
            {"schema": 1, "releases": self.releases}).encode()
        self.server.files["/dl/%s/%s" % (tag, file)] = tamper if tamper is not None else archive
        self.server.files["/dl/%s/SHA256SUMS" % tag] = (
            "%s *%s\n" % (lie_sums or sha, file)).encode()
        return file

    def as_windows(self):
        """The release for Windows, as this computer where the compiler is `rattle.exe`."""
        self.system = WINDOWS
        self.enterContext(interface_package(windows=True))

    def run_in(self, *argv, code=0, cwd=None):
        with _cwd(cwd or self.work):
            got, out, err = run_cargo_rattle(*argv)
        self.assertEqual(got, code, out + err)
        return out + err if code == 0 else err

    def tc(self, *argv, **how):
        return self.run_in("toolchain", *argv, **how)

    def folder(self, name="0.1.0-preview.2"):
        return self.home / "toolchains" / name

    def left_over(self):
        folder = self.home / "toolchains"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def refused_and_clean(self, *argv, words):
        self.assertIn(words, self.tc(*argv, code=1))
        self.assertEqual(self.left_over(), [])


class Install(Case):
    def test_a_version_is_installed_with_or_without_the_v(self):
        self.publish("0.1.0-preview.2")
        out = self.tc("install", "v0.1.0-preview.2")
        self.assertIn("installed the toolchain 0.1.0-preview.2", out)
        self.assertIn("is the default now", out)
        self.assertEqual((self.folder() / "std/std.rti").read_bytes(), b"std")
        record = json.loads((self.folder() / ".rattle-toolchain.json").read_text())
        self.assertEqual((record["version"], record["tag"]),
                         ("0.1.0-preview.2", "v0.1.0-preview.2"))
        self.assertEqual(len(record["sha256"]), 64)
        self.assertEqual(self.tc("list").strip(), "0.1.0-preview.2 (default)")
        self.assertEqual(self.left_over(), ["0.1.0-preview.2"])
        self.tc("uninstall", "0.1.0-preview.2")
        self.assertIn("installed the toolchain", self.tc("install", "0.1.0-preview.2"))

    def test_uninstall_leaves_nothing_of_ours_and_nothing_of_anybody_elses_goes(self):
        self.publish("0.1.0-preview.2")
        self.tc("install", "0.1.0-preview.2")
        self.tc("uninstall", "0.1.0-preview.2")
        self.assertFalse(self.home.exists())
        self.tc("install", "0.1.0-preview.2")
        (self.home / "versions").mkdir()  # the install script's
        self.tc("uninstall", "0.1.0-preview.2")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["versions"])

    def test_a_toolchain_that_is_there_is_not_downloaded_again_and_needs_no_network(self):
        self.publish("0.1.0-preview.2")
        self.tc("install", "0.1.0-preview.2")
        self.server.log.clear()
        os.environ["RATTLE_SITE"] = "http://127.0.0.1:9"  # nothing listens here
        self.assertIn("is installed (unchanged)", self.tc("install", "0.1.0-preview.2"))
        self.assertEqual(self.server.log, [])

    def test_force_downloads_again_and_replaces(self):
        self.publish("0.1.0-preview.2")
        self.tc("install", "0.1.0-preview.2")
        (self.folder() / "extra").write_text("x")
        self.tc("install", "0.1.0-preview.2", "--force")
        self.assertFalse((self.folder() / "extra").exists())
        self.assertEqual(self.left_over(), ["0.1.0-preview.2"])

    def test_latest_is_the_newest_version_and_update_moves_the_default_to_it(self):
        self.publish("0.1.0-preview.2")
        self.publish("0.1.0-preview.10")
        self.publish("0.1.0-preview.9")
        self.tc("install", "0.1.0-preview.2")
        out = self.tc("update")
        self.assertIn("installed the toolchain 0.1.0-preview.10", out)
        self.assertIn("0.1.0-preview.10 is the default now", out)
        self.assertIn("0.1.0-preview.2 is kept", out)
        self.assertEqual(self.tc("list").splitlines(),
                         ["0.1.0-preview.10 (default)", "0.1.0-preview.2"])
        self.assertIn("newest published version", self.tc("update"))
        self.publish("0.1.0")  # a release is newer than its previews
        self.assertIn("installed the toolchain 0.1.0\n", self.tc("install", "latest"))

    def test_the_list_says_what_exists_and_what_is_installed(self):
        self.publish("0.1.0-preview.1")
        self.publish("0.1.0-preview.2",
                     more=[{"product": "rattle", "os": "macos", "arch": "aarch64"}])
        self.tc("install", "0.1.0-preview.1")
        self.assertEqual(self.tc("list", "--available").splitlines()[:2], [
            "0.1.0-preview.2  2026-12-23  preview  latest",
            "0.1.0-preview.1  2026-12-23  preview  installed"])
        self.system = ("macos", "aarch64")
        self.assertIn("no download for macos aarch64", self.tc("list", "--available"))

    def test_the_windows_zip_is_unpacked(self):
        self.as_windows()
        self.publish("0.1.0-preview.2", system=WINDOWS)
        self.tc("install", "0.1.0-preview.2")
        self.assertEqual((self.folder() / "rattle.exe").read_bytes(), b"MZ stand-in")
        self.assertTrue((self.folder() / "std/std.rti").is_file())

    def test_a_link_to_a_file_of_the_archive_becomes_a_copy_like_the_real_package_needs(self):
        # preview 2 holds std/NAME.rts -> NAME.rto, seven times; the link comes before its target.
        entries = [special("std/std.rts", tarfile.SYMTYPE, "std.rto"), *FILES,
                   ("std/std.rto", b"object", 0o644)]
        self.publish("0.1.0-preview.2", tar_xz(entries))
        self.tc("install", "0.1.0-preview.2")
        copy = self.folder() / "std/std.rts"
        self.assertEqual(copy.read_bytes(), b"object")
        self.assertFalse(copy.is_symlink())

    def test_copies_of_links_count_against_the_limit_on_what_is_unpacked(self):
        big = b"x" * 1000
        links = [special("std/l%d" % n, tarfile.SYMTYPE, "big") for n in range(5)]
        entries = [*FILES, ("std/big", big, 0o644), *links]
        self.publish("0.1.0-preview.2", tar_xz(entries))
        with mock.patch.object(cargo_rattle, "MOST_TOOLCHAIN_UNPACKED", 3000):
            err = self.tc("install", "0.1.0-preview.2", code=1)
        self.assertIn("more than", err)
        self.assertEqual(self.left_over(), [])
        with mock.patch.object(cargo_rattle, "MOST_TOOLCHAIN_UNPACKED", 6100):  # 6 times 1000, and a bit
            self.tc("install", "0.1.0-preview.2")

    def test_a_folder_in_the_archive_is_stripped_like_the_install_scripts_do(self):
        top = tar_xz([("rattle-x86_64-linux/" + n, d, m) for n, d, m in FILES])
        self.publish("0.1.0-preview.2", top)
        self.tc("install", "0.1.0-preview.2")
        self.assertTrue((self.folder() / "std/std.rti").is_file())


class Refused(Case):
    def test_a_wrong_checksum_unpacks_nothing(self):
        archive = tar_xz(FILES)
        bad = bytearray(archive)
        bad[len(bad) // 2] ^= 1  # the same size, one bit
        self.publish("0.1.0-preview.2", archive, tamper=bytes(bad))
        self.refused_and_clean("install", "0.1.0-preview.2", words="sha256")

    def test_a_wrong_size_unpacks_nothing(self):
        archive = tar_xz(FILES)
        self.publish("0.1.0-preview.2", archive, tamper=archive + b"0")
        self.refused_and_clean("install", "0.1.0-preview.2", words="more than")
        self.publish("0.1.0-preview.2", archive, tamper=archive[:-1])
        self.refused_and_clean("install", "0.1.0-preview.2", words="bytes, not the")

    def test_the_site_and_the_release_have_to_agree(self):
        self.publish("0.1.0-preview.2", lie_sums="0" * 64)
        self.refused_and_clean("install", "0.1.0-preview.2", words="differs between the site")
        self.assertEqual(self.server.downloads(), [])

    def test_a_download_that_stops_leaves_nothing_and_a_new_run_succeeds(self):
        file = self.publish("0.1.0-preview.2")
        path = "/dl/v0.1.0-preview.2/" + file
        self.server.cut[path] = 30
        self.refused_and_clean("install", "0.1.0-preview.2", words="stopped after")
        self.server.cut.clear()
        self.assertIn("installed the toolchain", self.tc("install", "0.1.0-preview.2"))
        self.assertEqual(self.left_over(), ["0.1.0-preview.2"])

    def test_a_checksums_file_that_is_missing_or_does_not_list_the_file(self):
        self.publish("0.1.0-preview.2")
        del self.server.files["/dl/v0.1.0-preview.2/SHA256SUMS"]
        self.refused_and_clean("install", "0.1.0-preview.2", words="checksums of the release")
        self.server.files["/dl/v0.1.0-preview.2/SHA256SUMS"] = b"%s *other.zip\n" % (b"0" * 64)
        self.refused_and_clean("install", "0.1.0-preview.2", words="does not list")

    def test_an_archive_that_leaves_its_folder_or_holds_a_link_is_refused(self):
        for what, archive in (
                ("dotdot", tar_xz([("../evil", b"x", 0o644)] + list(FILES))),
                ("inside", tar_xz([("a/../../evil", b"x", 0o644)] + list(FILES))),
                ("absolute", tar_xz([("/tmp/evil", b"x", 0o644)] + list(FILES))),
                ("symlink out", tar_xz(list(FILES) + [special("std/out", tarfile.SYMTYPE, "/etc")])),
                ("symlink up", tar_xz(list(FILES) + [special("std/out", tarfile.SYMTYPE, "../../x")])),
                ("symlink to nothing", tar_xz(list(FILES) + [special("std/o", tarfile.SYMTYPE, "gone")])),
                ("symlink to a folder", tar_xz(list(FILES) + [special("o", tarfile.SYMTYPE, "std")])),
                ("symlink chain", tar_xz(list(FILES) + [special("a", tarfile.SYMTYPE, "b"),
                                                       special("b", tarfile.SYMTYPE, "rattle")])),
                ("hardlink", tar_xz(list(FILES) + [special("std/h", tarfile.LNKTYPE, "rattle")])),
                ("no compiler", tar_xz([("readme", b"x", 0o644)]))):
            with self.subTest(what):
                self.publish("0.1.0-preview.2", archive)
                self.assertIn("nothing was installed",
                              self.tc("install", "0.1.0-preview.2", code=1))
                self.assertEqual(self.left_over(), [])
        self.assertFalse((self.base / "evil").exists() or (self.home / "evil").exists())

    def test_a_zip_that_leaves_its_folder_or_holds_a_link_is_refused(self):
        self.as_windows()
        for what, archive in (
                ("dotdot", zip_of([("../evil", b"x", 0)] + list(WINDOWS_FILES))),
                ("backslash", zip_of([("..\\evil", b"x", 0)] + list(WINDOWS_FILES))),
                ("drive", zip_of([("C:/evil", b"x", 0)] + list(WINDOWS_FILES))),
                ("link", zip_of(WINDOWS_FILES, links=[("std/out", "../..")]))):
            with self.subTest(what):
                self.publish("0.1.0-preview.2", archive, system=WINDOWS)
                self.assertIn("nothing was installed",
                              self.tc("install", "0.1.0-preview.2", code=1))
                self.assertEqual(self.left_over(), [])

    def test_an_unknown_version_names_the_published_ones(self):
        self.publish("0.1.0-preview.2")
        err = self.tc("install", "9.9.9", code=1)
        self.assertIn("not a published version", err)
        self.assertIn("0.1.0-preview.2", err)
        self.assertIn("list --available", err)
        self.assertEqual(self.server.downloads(), [])
        self.assertIn("not a published version", self.tc("install", "stable", code=1))

    def test_no_network(self):
        os.environ["RATTLE_SITE"] = "http://127.0.0.1:9"
        err = self.tc("install", "0.1.0-preview.2", code=1)
        self.assertIn("list of published releases cannot be read", err)
        self.assertIn("Are you online?", err)
        os.environ["RATTLE_SITE"] = self.server.url
        self.assertIn("allows no download", self.tc("install", "latest", "--offline", code=1))
        self.assertEqual(self.server.log, [])
        self.assertEqual(self.left_over(), [])

    def test_a_list_nested_too_deep_is_refused_plainly(self):
        self.server.files["/releases.json"] = b"[" * 200_000 + b"]" * 200_000
        err = self.tc("install", "latest", code=1)
        self.assertIn("not a usable list", err)
        self.assertNotIn("Traceback", err)

    def test_what_the_list_says_is_not_printed_as_it_comes(self):
        evil = "\x1b[31m2026-12-23"
        self.publish("0.1.0-preview.2", more=[
            {"product": "rattle", "os": "\x1b]0;x\x07", "arch": "x86_64"}])
        listed = json.loads(self.server.files["/releases.json"])
        listed["releases"][0]["date"] = evil
        self.server.files["/releases.json"] = json.dumps(listed).encode()
        out = self.tc("list", "--available")
        self.assertNotIn("\x1b", out)
        self.assertIn("0.1.0-preview.2  -", out)
        self.system = ("macos", "aarch64")
        err = self.tc("install", "0.1.0-preview.2", code=1)
        self.assertNotIn("\x1b", err)
        self.assertIn("It has: linux x86_64 (", err)

    def test_a_server_that_answers_with_an_error_or_nonsense(self):
        self.assertIn("answered 404", self.tc("install", "latest", code=1))
        bad = (b"not json", b"{}", b'{"schema": 2, "releases": []}', b"[1]",
               b'{"schema": 1, "releases": [{"version": "../x", "tag": "v../x", "artifacts": []}]}',
               b'{"schema": 1, "releases": [{"version": "1.0.0", "tag": "v2", "artifacts": []}]}')
        for text in bad:
            with self.subTest(text=text):
                self.server.files["/releases.json"] = text
                self.assertIn("not a usable list", self.tc("install", "latest", code=1))
        self.assertEqual(self.left_over(), [])

    def test_a_bad_entry_for_this_system_is_refused_before_a_download(self):
        for extra in ({"file": "../x.tar.xz"}, {"file": "rattle-x86_64-linux.sh"},
                      {"sha256": "abc"}, {"bytes": -1}, {"bytes": "9"},
                      {"unpacked_bytes": 10**15}, {"needs": "avx2"}):
            with self.subTest(extra=extra):
                self.publish("0.1.0-preview.2", extra=extra)
                self.assertIn("bad entry", self.tc("install", "0.1.0-preview.2", code=1))
        self.assertEqual(self.server.downloads(), [])

    def test_there_is_no_download_for_a_mac_or_for_arm64(self):
        self.publish("0.1.0-preview.2")
        self.system = ("macos", "aarch64")
        err = self.tc("install", "0.1.0-preview.2", code=1)
        self.assertIn("no download for macos aarch64", err)
        self.assertIn("It has: linux x86_64", err)
        self.assertIn("releases/tag/v0.1.0-preview.2", err)
        self.assertIn("AnTT", err)
        self.assertIn("issues/192", err)
        self.system = ("linux", "aarch64")
        err = self.tc("install", "0.1.0-preview.2", code=1)
        self.assertIn("no download for linux aarch64", err)
        self.assertNotIn("issues/192", err)
        self.assertEqual(self.left_over(), [])

    def test_not_enough_disk_is_said_before_the_download(self):
        self.publish("0.1.0-preview.2", extra={"unpacked_bytes": 3_500_000_000})
        usage = mock.Mock(free=1_000_000_000)
        with mock.patch.object(cargo_rattle.shutil, "disk_usage", return_value=usage):
            err = self.tc("install", "0.1.0-preview.2", code=1)
        self.assertIn("not enough free disk", err)
        self.assertIn("3.5 GB are needed", err)
        self.assertEqual(self.server.downloads(), [])
        self.assertEqual(self.left_over(), [])

    def test_what_the_computer_lacks_is_said_before_the_download(self):
        self.publish("0.1.0-preview.2", needs=["python>=99.1"])
        self.assertIn("needs Python 99.1 or newer", self.tc("install", "0.1.0-preview.2", code=1))
        self.assertEqual(self.server.downloads(), [])

    def test_an_address_that_does_not_parse_is_refused_plainly(self):
        for url in ("https://[", "http://[::1", "https://[x]:99999999/y"):
            with self.subTest(url=url):
                self.assertFalse(cargo_rattle._toolchain_url_ok(url))
                err = self.tc("install", "one", url, "--sha256", "0" * 64, code=1)
                self.assertIn("address has to start with https://", err)
                self.assertNotIn("Traceback", err)
        self.assertEqual(self.left_over(), [])

    def test_only_this_computer_may_be_reached_without_https(self):
        for url, ok in (("https://github.com/x", True), ("http://127.0.0.1:5/x", True),
                        ("http://localhost/x", True), ("http://github.com/x", False),
                        ("ftp://127.0.0.1/x", False), ("file:///etc/passwd", False)):
            self.assertEqual(cargo_rattle._toolchain_url_ok(url), ok, url)


class Pin(Case):
    def pin(self, text):
        (self.work / "rattle-toolchain.toml").write_text(text)

    def test_a_pinned_version_that_is_missing_says_the_command(self):
        self.pin('[toolchain]\nchannel = "0.1.0-preview.2"\n')
        err = self.tc("show", code=1)
        self.assertIn("`cargo rattle toolchain install 0.1.0-preview.2`", err)

    def test_install_with_no_name_installs_the_pinned_version(self):
        self.publish("0.1.0-preview.2")
        self.pin('[toolchain]\nchannel = "0.1.0-preview.2"\n')
        self.assertIn("installed the toolchain", self.tc("install"))
        self.assertEqual(self.tc("show").split()[0], "0.1.0-preview.2")
        self.assertIn("(unchanged)", self.tc("install"))

    def test_a_pin_with_a_sha256_has_to_match_the_release(self):
        self.publish("0.1.0-preview.2")
        self.pin('[toolchain]\nchannel = "0.1.0-preview.2"\nsha256 = "%s"\n' % ("1" * 64))
        self.assertIn("wants the toolchain", self.tc("install", code=1))
        self.assertEqual(self.left_over(), [])
        listed = json.loads(self.server.files["/releases.json"])
        sha = listed["releases"][0]["artifacts"][0]["sha256"]
        self.pin('[toolchain]\nchannel = "0.1.0-preview.2"\nsha256 = "%s"\n' % sha)
        self.assertIn("installed the toolchain", self.tc("install"))
        self.assertEqual(self.tc("show").split()[0], "0.1.0-preview.2")


class NotTheRelease(Case):
    """A toolchain of the name is there, but not from the release: that is not "unchanged"."""

    def a_toolchain_from_an_archive(self, version="0.1.0-preview.2", entries=FILES):
        path = self.base / "mine.tar.xz"
        path.write_bytes(tar_xz(entries))
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        self.tc("install", version, str(path), "--sha256", sha)
        return sha

    def test_a_pin_that_the_installed_toolchain_does_not_match_is_an_error(self):
        self.publish("0.1.0-preview.2")
        self.tc("install", "0.1.0-preview.2")
        other = tar_xz(list(FILES) + [("b", b"B", 0o644)])  # the release is published again
        self.publish("0.1.0-preview.2", other)
        sha = hashlib.sha256(other).hexdigest()
        (self.work / "rattle-toolchain.toml").write_text(
            '[toolchain]\nchannel = "0.1.0-preview.2"\nsha256 = "%s"\n' % sha)
        err = self.tc("install", code=1)
        self.assertIn("installed already", err)
        self.assertIn("--force replaces it", err)
        self.assertIn("installed the toolchain", self.tc("install", "--force"))
        self.assertEqual(self.tc("show").split()[0], "0.1.0-preview.2")

    def test_a_pin_and_an_archive_with_another_sha256_is_an_error_too(self):
        self.publish("0.1.0-preview.2")
        self.a_toolchain_from_an_archive(entries=list(FILES) + [("x", b"x", 0o644)])
        sha = json.loads(self.server.files["/releases.json"])["releases"][0]["artifacts"][0]["sha256"]
        (self.work / "rattle-toolchain.toml").write_text(
            '[toolchain]\nchannel = "0.1.0-preview.2"\nsha256 = "%s"\n' % sha)
        self.assertIn("--force replaces it", self.tc("install", code=1))
        self.assertEqual(self.server.downloads(), [])

    def test_install_and_update_do_not_call_an_archive_the_release(self):
        self.publish("0.1.0-preview.2")
        self.a_toolchain_from_an_archive()
        for argv in (("install", "0.1.0-preview.2"), ("install", "latest"), ("update",)):
            with self.subTest(argv=argv):
                err = self.tc(*argv, code=1)
                self.assertIn("from an archive and not from the published release", err)
                self.assertIn("--force replaces it", err)
        self.assertEqual(self.server.downloads(), [])
        self.assertIn("installed the toolchain", self.tc("install", "0.1.0-preview.2", "--force"))
        self.assertIn("(unchanged)", self.tc("install", "0.1.0-preview.2"))

    def test_install_does_not_call_a_linked_folder_the_release(self):
        self.publish("0.1.0-preview.2")
        built = self.base / "built"
        (built / "std").mkdir(parents=True)
        for file, data, bits in FILES:
            (built / file).write_bytes(data)
            os.chmod(built / file, bits)
        try:
            self.tc("link", "0.1.0-preview.2", str(built))
        except AssertionError:
            self.skipTest("this account may not make symbolic links")
        self.assertIn("a linked folder", self.tc("install", "0.1.0-preview.2", code=1))


class Together(Case):
    def test_two_installs_at_the_same_time_leave_one_whole_toolchain(self):
        file = self.publish("0.1.0-preview.2")
        self.server.delay["/dl/v0.1.0-preview.2/" + file] = 1.0
        env = dict(os.environ, HOME=str(self.home.parent), USERPROFILE=str(self.home.parent))
        code = ("import importlib.machinery, importlib.util, sys\n"
                "loader = importlib.machinery.SourceFileLoader('cr', sys.argv[1])\n"
                "spec = importlib.util.spec_from_loader('cr', loader)\n"
                "m = importlib.util.module_from_spec(spec); loader.exec_module(m)\n"
                "m.IS_WINDOWS = m.IS_MAC = False\n"
                "m._release_system = lambda: ('linux', 'x86_64')\n"
                "sys.argv = ['cargo-rattle', 'toolchain', 'install', '0.1.0-preview.2']\n"
                "m.main()\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPT)], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(2)]
        results = []
        for p in procs:
            out, err = p.communicate(timeout=120)
            results.append((p.returncode, out, err))
        for status, out, err in results:
            self.assertEqual(status, 0, out + err)
        self.assertEqual(len(self.server.downloads()), 2)  # both started before either finished
        self.assertEqual(self.left_over(), ["0.1.0-preview.2"])
        self.assertTrue((self.folder() / "std/std.rti").is_file())
        self.assertTrue((self.folder() / "rattle").is_file())
        said = "".join(out for _, out, _ in results)
        self.assertEqual(said.count("installed the toolchain")
                         + said.count("by another run"), 2, said)


if __name__ == "__main__":
    unittest.main()
