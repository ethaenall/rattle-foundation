#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of crater.py: python3 -m unittest test_crater (no Docker, no network beyond localhost)."""
import hashlib
import http.server
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

import crater

HERE = Path(__file__).resolve().parent


def version(v, **extra):
    return dict({"t": "version", "vers": v, "url": "https://x/%s" % v, "sha256": "0" * 64, "size": 1}, **extra)


class IndexTests(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(crater.parse_version("0.10.2"), (0, 10, 2))
        for bad in ("1.2", "01.2.3", "1.2.3-rc1", "", None, 5):
            self.assertIsNone(crater.parse_version(bad))

    def test_newest_compares_numbers_not_text(self):
        self.assertEqual(crater.newest([version("0.9.0"), version("0.10.0")])["vers"], "0.10.0")

    def test_newest_skips_yanked_and_honors_unyank(self):
        recs = [version("0.1.0"), version("0.2.0"), {"t": "yank", "vers": "0.2.0", "reason": "x"}]
        self.assertEqual(crater.newest(recs)["vers"], "0.1.0")
        recs.append({"t": "unyank", "vers": "0.2.0"})
        self.assertEqual(crater.newest(recs)["vers"], "0.2.0")
        self.assertIsNone(crater.newest([version("1.0.0"), {"t": "yank", "vers": "1.0.0", "reason": "x"}]))

    def test_newest_ignores_unknown_records(self):
        self.assertEqual(crater.newest([{"t": "owners"}, {"t": "later", "vers": "9.9.9"}, version("0.1.0")])["vers"], "0.1.0")

    def test_package_file(self):
        self.assertEqual(len(crater.parse_package_file('{"t":"owners"}\n\n{"t":"yank"}\n')), 2)
        with self.assertRaises(ValueError):
            crater.parse_package_file("{not json}\n")
        with self.assertRaises(ValueError):
            crater.parse_package_file("[1]\n")

    def test_path(self):
        self.assertEqual(crater.package_path("flac_x"), "packages/fl/flac_x.json")


class Handler(http.server.BaseHTTPRequestHandler):
    files = {}
    seen = []

    def do_GET(self):
        Handler.seen.append((self.path, self.headers.get("User-Agent")))
        body = Handler.files.get(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d/idx/" % self.server.server_port
        Handler.seen = []
        good, other = b"archive of good", b"archive of other"
        pkg = lambda name, data, host="127.0.0.1": "\n".join([
            json.dumps({"t": "owners"}),
            json.dumps(version("0.1.0", url="http://%s:%d/idx/a/%s-0.1.0.zip" % (host, self.server.server_port, name),
                               sha256=hashlib.sha256(b"old").hexdigest(), size=3)),
            json.dumps(version("0.2.0", url="http://%s:%d/idx/a/%s-0.2.0.zip" % (host, self.server.server_port, name),
                               sha256=hashlib.sha256(data).hexdigest(), size=len(data)))]) + "\n"
        Handler.files = {
            "/idx/search.json": json.dumps([{"name": "good"}, {"name": "other"}, {"name": "Bad Name"}]).encode(),
            "/idx/hosts.txt": b"\n",
            "/idx/packages/go/good.json": pkg("good", good).encode(),
            "/idx/packages/ot/other.json": pkg("other", other, host="localhost").encode(),
            "/idx/a/good-0.2.0.zip": good,
            "/idx/a/other-0.2.0.zip": other,
        }
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_fetch(self):
        client = crater.Client(pause=0)
        manifest = {e["name"]: e for e in crater.fetch(self.base, self.out, client, log=lambda m: None)}
        self.assertEqual(sorted(manifest), ["good", "other"])  # a name that is not a name is left out
        self.assertEqual(manifest["good"]["vers"], "0.2.0")
        self.assertEqual((self.out / "archives" / "good-0.2.0.zip").read_bytes(), b"archive of good")
        # `localhost` is not the host of the index and is not in hosts.txt
        self.assertIn("host", manifest["other"]["error"])
        self.assertFalse((self.out / "archives" / "other-0.2.0.zip").exists())
        self.assertTrue(all(agent == crater.CLIENT for _, agent in Handler.seen))
        lines = (self.out / "manifest.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 2)

    def test_each_archive_once(self):
        crater.fetch(self.base, self.out, crater.Client(pause=0), log=lambda m: None)
        Handler.seen = []
        crater.fetch(self.base, self.out, crater.Client(pause=0), log=lambda m: None)
        self.assertFalse([p for p, _ in Handler.seen if p.endswith(".zip")])

    def test_requires_gets_the_compatible_older_version(self):
        port = self.server.server_port
        rec = lambda n, v, data, req=None: json.dumps(version(v, url="http://127.0.0.1:%d/idx/a/%s-%s.zip" % (port, n, v),
                                                              sha256=hashlib.sha256(data).hexdigest(), size=len(data), requires=req or {}))
        Handler.files["/idx/search.json"] = json.dumps([{"name": "app"}, {"name": "lib"}]).encode()
        Handler.files["/idx/packages/ap/app.json"] = (rec("app", "1.0.0", b"app", {"lib": "0.1.0", "gone": "1.0.0"}) + "\n").encode()
        Handler.files["/idx/packages/li/lib.json"] = (rec("lib", "0.1.0", b"lib1") + "\n" + rec("lib", "0.2.0", b"lib2") + "\n").encode()
        Handler.files["/idx/a/app-1.0.0.zip"], Handler.files["/idx/a/lib-0.1.0.zip"], Handler.files["/idx/a/lib-0.2.0.zip"] = b"app", b"lib1", b"lib2"
        manifest = {(e["name"], e["vers"]): e for e in crater.fetch(self.base, self.out, crater.Client(pause=0), log=lambda m: None)}
        self.assertEqual(sorted(manifest), [("app", "1.0.0"), ("lib", "0.1.0"), ("lib", "0.2.0")])
        self.assertEqual(manifest["app", "1.0.0"]["deps"], [{"name": "lib", "vers": "0.1.0"}])
        self.assertEqual(manifest["app", "1.0.0"]["unmet"], ["gone 1.0.0"])
        self.assertFalse(manifest["lib", "0.1.0"]["newest"])
        self.assertEqual([e["name"] for e in crater.select(list(manifest.values()))], ["app", "lib"])

    def test_a_requirement_that_is_not_a_name_is_unmet_and_nothing_is_asked_or_written_for_it(self):
        port = self.server.server_port
        rec = lambda n, v, data, req=None: json.dumps(version(v, url="http://127.0.0.1:%d/idx/a/%s-%s.zip" % (port, n, v),
                                                              sha256=hashlib.sha256(data).hexdigest(), size=len(data), requires=req or {}))
        Handler.files["/idx/search.json"] = json.dumps([{"name": "app"}]).encode()
        Handler.files["/idx/packages/ap/app.json"] = (rec("app", "1.0.0", b"app", {"../../escape": "1.0.0", "Bad_Name": "1.0.0"}) + "\n").encode()
        Handler.files["/idx/a/app-1.0.0.zip"] = b"app"
        Handler.seen = []
        manifest = {e["name"]: e for e in crater.fetch(self.base, self.out, crater.Client(pause=0), log=lambda m: None)}
        self.assertEqual(manifest["app"]["unmet"], ["../../escape 1.0.0", "Bad_Name 1.0.0"])
        self.assertEqual(manifest["app"]["deps"], [])
        self.assertEqual([p for p, _ in Handler.seen if "escape" in p or "Bad" in p or "%20" in p], [])
        self.assertEqual(sorted(p.name for p in self.out.rglob("*") if p.is_file()), ["app-1.0.0.zip", "app.json", "manifest.jsonl"])

    def test_an_odd_record_costs_one_package_and_not_the_run(self):
        port = self.server.server_port
        fields = dict(url="http://127.0.0.1:%d/idx/a/good-0.2.0.zip" % port, sha256=hashlib.sha256(b"x").hexdigest(), size=1, requires={})
        Handler.files["/idx/search.json"] = json.dumps([{"name": "good"}, {"name": "odd"}]).encode()
        for odd, said in (({"size": "12"}, "size"), ({"size": True}, "size"), ({"url": 7}, "url"), ({"sha256": None}, "sha256"),
                          ({"requires": ["lib"]}, "requires"), ({"requires": {"lib": 1}}, "requires")):
            with self.subTest(odd=odd), tempfile.TemporaryDirectory() as out:
                Handler.files["/idx/packages/od/odd.json"] = (json.dumps(version("0.2.0", **dict(fields, **odd))) + "\n").encode()
                try:
                    manifest = {e["name"]: e for e in crater.fetch(self.base, out, crater.Client(pause=0), log=lambda m: None)}
                except Exception as e:
                    self.fail("one odd record ended the whole fetch: %r" % e)
                self.assertIn("record: `%s`" % said, manifest["odd"]["error"])
                self.assertNotIn("error", manifest["good"])

    def test_missing_archive_is_recorded(self):
        del Handler.files["/idx/a/good-0.2.0.zip"]
        manifest = {e["name"]: e for e in crater.fetch(self.base, self.out, crater.Client(pause=0, tries=1), log=lambda m: None)}
        self.assertIn("archive", manifest["good"]["error"])

    def test_pause(self):
        client = crater.Client(pause=0.3)
        client.get(self.base + "hosts.txt")
        t = crater.time.monotonic()
        client.get(self.base + "hosts.txt")
        self.assertGreaterEqual(crater.time.monotonic() - t, 0.25)

    def test_limit(self):
        with self.assertRaises(ValueError):
            crater.Client(pause=0).get(self.base + "search.json", limit=5)


class ExtractTests(unittest.TestCase):
    def run_extract(self, names, link=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        z = Path(tmp.name, "a.zip")
        with zipfile.ZipFile(z, "w") as f:
            for n in names:
                f.writestr(n, "x")
            if link:
                info = zipfile.ZipInfo(link)
                info.external_attr = 0o120777 << 16
                f.writestr(info, "target")
        dst = Path(tmp.name, "out")
        dst.mkdir()
        done = subprocess.run([sys.executable, "-I", "-c", crater.EXTRACT, str(z), str(dst)], capture_output=True, text=True)
        return done, dst

    def test_plain(self):
        done, dst = self.run_extract(["p-1/Rattle.json", "p-1/src/lib.rt"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((dst / "p-1" / "src" / "lib.rt").is_file())

    def test_refused(self):
        for names, link in ((["../x"], None), (["/etc/x"], None), (["a/../../x"], None), (["ok"], "l")):
            done, dst = self.run_extract(names, link)
            self.assertNotEqual(done.returncode, 0, names)
            self.assertFalse(Path(dst.parent, "x").exists())


class OutputTests(unittest.TestCase):
    M = "@@abc@@"

    def text(self, **kw):
        m = self.M
        return "\n".join([
            "noise", m + " SHA " + "a" * 64,
            m + " STEP check 0 0.25", m + " LOG check", "Checking x", "note: of 16 functions, 0 are proved, 16 state a contract that nothing checked, 0 state none",
            m + " END",
            m + " STEP build %s 1.5" % kw.get("build_rc", 0), m + " LOG build", kw.get("build_log", "ok"), m + " END",
            m + " STEP prove %s 99" % kw.get("prove_rc", 0), m + " LOG prove", kw.get("prove_log", "Proved `x`"), m + " END",
            m + " PEAK 1048576 %s" % kw.get("oom", 0), ""])

    def judge(self, **kw):
        out = crater.parse_output(self.text(**kw), self.M)
        return crater.judge({"name": "x", "vers": "0.1.0"}, out, "a" * 64)

    def test_parse(self):
        out = crater.parse_output(self.text(), self.M)
        self.assertEqual(out["sha256"], "a" * 64)
        self.assertEqual(out["steps"]["build"]["seconds"], 1.5)
        self.assertEqual(out["peak_memory_bytes"], 1048576)
        self.assertIn("Checking x", out["steps"]["check"]["log"])

    def test_ok(self):
        row = self.judge()
        self.assertEqual((row["verdict"], row["summary"]), ("ok", "ok/ok/ok"))
        self.assertEqual(row["steps"]["check"]["functions"], [16, 0, 16])

    def test_refused_with_cause(self):
        row = self.judge(prove_rc=1, prove_log="Proving x\nerror[unproved-goal]: the goal at line 12 is open\n")
        self.assertEqual(row["verdict"], "refused")
        self.assertEqual(row["summary"], "ok/ok/refused")
        self.assertEqual(row["cause"], "prove: unproved-goal")

    def test_timeout_and_memory(self):
        self.assertEqual(self.judge(prove_rc=124)["verdict"], "timeout")
        self.assertEqual(self.judge(prove_rc=137, oom=1)["verdict"], "memory")

    def test_wrong_hash(self):
        out = crater.parse_output(self.text(), self.M)
        self.assertEqual(crater.judge({"name": "x", "vers": "0.1.0"}, out, "b" * 64)["verdict"], "sha256")

    def test_unpack(self):
        out = crater.parse_output("@@abc@@ SHA " + "a" * 64 + "\n@@abc@@ UNZIP failed\nbad name\n@@abc@@ PEAK 5 0\n", self.M)
        self.assertEqual(crater.judge({"name": "x", "vers": "1.0.0"}, out, "a" * 64)["verdict"], "unpack")

    def test_forged_marker_without_the_nonce_is_text(self):
        out = crater.parse_output("@@zzz@@ STEP check 0 1\n", self.M)
        self.assertEqual(out["steps"], {})

    def test_cause_forms(self):
        self.assertEqual(crater.cause("", "the name `foo` is not found at /tmp/w/x/src/lib.rt:12"), "the name `_` is not found at /_")
        self.assertEqual(crater.cause("moved-value", "anything"), "moved-value")
        self.assertEqual(crater.first_error("a\nerror: bad thing 3\nz")[1], "bad thing 3")
        self.assertEqual(crater.first_error("a\nlast line"), ("", "last line"))


class CompareTests(unittest.TestCase):
    def row(self, name, summary, cause="", verdict=None):
        return {"name": name, "summary": summary, "verdict": verdict or ("ok" if summary == "ok/ok/ok" else "refused"), "cause": cause,
                "steps": {"check": {"seconds": 1.0, "verdict": "ok"}}}

    def test_differences(self):
        a = [self.row("a", "ok/ok/ok"), self.row("b", "ok/ok/ok"), self.row("c", "refused/refused/refused", "x")]
        b = [self.row("a", "ok/ok/ok"), self.row("b", "ok/ok/refused", "prove: y"), self.row("d", "ok/ok/ok")]
        diff, only_a, only_b = crater.differences(a, b)
        self.assertEqual([d[0] for d in diff], ["b"])
        self.assertEqual((only_a, only_b), (["c"], ["d"]))

    def test_causes_sorted_by_count(self):
        rows = [self.row("a", "r", "x"), self.row("b", "r", "y"), self.row("c", "r", "y"), self.row("d", "ok/ok/ok")]
        self.assertEqual([(k, len(v)) for k, v in crater.causes(rows)], [("y", 2), ("x", 1)])

    def test_report_runs(self):
        a = [self.row("a", "ok/ok/ok")]
        text = crater.report(a, a, ("p2", "p3"))
        self.assertIn("| tried | 1 | 1 |", text)
        self.assertIn("Differences (0)", text)

    def test_the_words_of_a_package_make_no_markup_in_the_report(self):
        said = "`@someone <img src=x> [x](http://evil) | **b**\n# title"
        a, b = [self.row("a", "ok/ok/ok")], [self.row("a", "ok/ok/refused", said)]
        text = crater.report(a, b)
        self.assertIn("someone", text)
        for bad in ("@", "<", "[", "**", "# title", "\n#"):
            self.assertNotIn(bad, text)
        self.assertEqual([line.count("`") for line in text.splitlines() if "someone" in line], [2, 2])


class SelectTests(unittest.TestCase):
    manifest = [{"name": "n%02d" % i, "file": "f"} for i in range(30)] + [{"name": "broken", "error": "x"}]

    def test_sample_is_seeded_and_skips_errors(self):
        a = crater.select(self.manifest, sample=5, seed=3)
        self.assertEqual(a, crater.select(self.manifest, sample=5, seed=3))
        self.assertEqual(len(a), 5)
        self.assertNotIn("broken", [e["name"] for e in a])
        self.assertNotEqual(a, crater.select(self.manifest, sample=5, seed=4))

    def test_only(self):
        self.assertEqual([e["name"] for e in crater.select(self.manifest, only=["n03", "broken"])], ["n03"])


    def test_shards_are_every_package_exactly_once(self):
        parts = [[e["name"] for e in crater.select(self.manifest, shard=(i, 7))] for i in range(7)]
        every = sorted(n for part in parts for n in part)
        self.assertEqual(every, sorted(e["name"] for e in crater.select(self.manifest)))
        self.assertEqual(len(every), len(set(every)))
        self.assertLessEqual(max(map(len, parts)) - min(map(len, parts)), 1)

    def test_a_shard_is_written_i_over_n(self):
        self.assertEqual(crater.parse_shard("3/20"), (3, 20))
        for bad in ("20/20", "3", "a/b", "-1/4", "", None):
            with self.assertRaises(ValueError):
                crater.parse_shard(bad)


class DependencyTests(unittest.TestCase):
    def rec(self, v):
        return version(v)

    def test_satisfying_follows_the_rule_of_cargo_rattle(self):
        recs = [self.rec("0.1.0"), self.rec("0.1.5"), self.rec("0.2.0"), self.rec("1.0.0"), self.rec("1.4.0"), self.rec("2.0.0")]
        self.assertEqual(crater.satisfying(recs, "0.1.0")["vers"], "0.1.5")  # 0.2.0 is not compatible with 0.1.x
        self.assertEqual(crater.satisfying(recs, "1.2.0")["vers"], "1.4.0")
        self.assertIsNone(crater.satisfying(recs, "1.5.0"))
        self.assertIsNone(crater.satisfying(recs, "3.0.0"))
        self.assertIsNone(crater.satisfying([], "0.1.0"))

    def test_satisfying_skips_yanked(self):
        recs = [self.rec("0.1.0"), self.rec("0.1.5"), {"t": "yank", "vers": "0.1.5", "reason": "x"}]
        self.assertEqual(crater.satisfying(recs, "0.1.0")["vers"], "0.1.0")

    def test_dependencies_from_the_manifest(self):
        m = {("b", "0.1.0"): {"name": "b", "vers": "0.1.0", "file": "b-0.1.0.zip", "sha256": "a" * 64},
             ("c", "0.1.0"): {"name": "c", "vers": "0.1.0", "file": "c-0.1.0.zip", "sha256": "b" * 64, "error": "x"}}
        entry = {"name": "a", "deps": [{"name": "b", "vers": "0.1.0"}, {"name": "c", "vers": "0.1.0"}, {"name": "d", "vers": "1.0.0"}]}
        deps = crater.dependencies(entry, m)
        self.assertEqual([d["name"] for d in deps], ["b"])
        self.assertEqual(deps[0]["url"], "file:///a/b-0.1.0.zip")
        self.assertEqual(crater.dependencies({"name": "a"}, {}), [])


class VolumeTests(unittest.TestCase):
    def test_the_package_goes_in_through_a_pipe_and_no_host_path_is_mounted(self):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "top").mkdir()
            Path(t, "top", "f").write_text("x", encoding="utf-8")
            calls = []

            def fake(cmd, **kw):
                calls.append((cmd, kw))
                if "stdin" in kw:
                    self.assertEqual(kw["stdin"].read(1024)[:3], b"top")  # the first name of the tar stream
                return subprocess.CompletedProcess(cmd, 0)
            real = subprocess.run
            subprocess.run = fake
            try:
                crater.load_volume(["docker"], "img", "vol", t, "top")
            finally:
                subprocess.run = real
        self.assertEqual(calls[0][0], ["docker", "volume", "create", "vol"])
        self.assertEqual(calls[1][0][calls[1][0].index("-v") + 1], "vol:/p")
        self.assertNotIn(t, " ".join(calls[1][0]))


class DockerTests(unittest.TestCase):
    def test_a_part_with_no_package_starts_no_container_and_leaves_an_empty_file(self):
        with tempfile.TemporaryDirectory() as t:
            manifest, out = Path(t, "manifest.jsonl"), Path(t, "rows.jsonl")
            manifest.write_text(json.dumps({"name": "a", "vers": "1.0.0", "sha256": "0" * 64, "file": "a-1.0.0.zip", "newest": True}) + "\n")
            try:
                status = crater.main(["run", "--manifest", str(manifest), "--archives", t, "--package-volume", "v", "--out", str(out),
                                      "--shard", "3/20", "--docker", "no-such-docker"])
            except OSError as e:
                self.fail("it started docker: %s" % e)
            self.assertEqual((status, crater.load_jsonl(out)), (0, []))

    def test_ssh_refused(self):
        for text in ("ssh host docker", "/usr/bin/ssh x"):
            with self.assertRaises(SystemExit):
                crater.split_docker(text)
        self.assertEqual(crater.split_docker("docker -H ssh://h"), ["docker", "-H", "ssh://h"])

    def test_container_is_closed(self):
        flags = " ".join(crater.SAFE)
        for needle in ("--network none", "--cap-drop ALL", "no-new-privileges"):
            self.assertIn(needle, flags)


if __name__ == "__main__":
    unittest.main()
