#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of words.bzl, which Starlark and Python read alike: python3 -B rattle/bazel/test_words.py

The second half plants the bug that the first half must catch: the check taken out of a copy.
"""
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class Refused(Exception):
    pass


def load(text):
    def fail(message):
        raise Refused(message)

    scope = {"fail": fail}
    exec(compile(text, "words.bzl", "exec"), scope)
    return scope["named"]


def source():
    with open(os.path.join(HERE, "words.bzl"), encoding="utf-8") as f:
        return f.read()


class Named(unittest.TestCase):
    def setUp(self):
        self.named = load(source())

    def test_a_good_word_is_as_it_was(self):
        self.assertEqual(self.named("Lib.antt", "specs/Lib.antt"), "Lib.antt=specs/Lib.antt")
        self.assertEqual(self.named("Lemmas/Bits.antt", "bazel-out/k8/proofs/Bits.antt"), "Lemmas/Bits.antt=bazel-out/k8/proofs/Bits.antt")

    def test_a_name_with_an_equals_sign_is_refused_for_each_folder(self):
        for name in ["a=b.antt", "Lemmas/a=b.antt", "../specs/a=b.antt", "Sub/Lib=2.antt"]:
            with self.assertRaises(Refused, msg=name):
                self.named(name, "x/Lib.antt")

    def test_a_path_with_an_equals_sign_is_refused(self):
        for path in ["specs/a=b.antt", "specs/Lib.antt=b/specs/Lib.antt", "a=b/Lib.antt"]:
            with self.assertRaises(Refused, msg=path):
                self.named("Lib.antt", path)

    def test_every_file_of_a_package_with_an_equals_sign_is_refused(self):
        # The files of specs/, lemmas/ and proofs/ that a package could hold, as the rules name them and as the compiler is given them.
        files = [
            "specs/a=b.antt", "specs/=.antt", "specs/a==.antt", "specs/a=b/Lib.antt", "lemmas/a=/Lib.antt",
            "proofs/x/=/Lib.antt", "proofs/Impls/=x/Lib.antt", "proofs/Impls/a=b.antt", "specs/Lib.antt=b/specs/Lib.antt",
        ]
        for file in files:
            name = file.split("/", 1)[1]
            with self.assertRaises(Refused, msg=file):
                self.named(name, file)
            with self.assertRaises(Refused, msg=file):
                self.named("Lib.antt", file)

    def test_the_folder_form_is_refused(self):
        with self.assertRaises(Refused):
            self.named("Lib.antt=b/Lib.antt", "specs/Lib.antt=b/Lib.antt")

    def test_the_message_names_the_file(self):
        with self.assertRaises(Refused) as caught:
            self.named("a=b.antt", "specs/a=b.antt")
        self.assertIn("specs/a=b.antt", str(caught.exception))
        self.assertIn("Rename", str(caught.exception))


class Planted(unittest.TestCase):
    def test_without_the_check_a_word_is_let_through(self):
        text = source().replace('if "=" in name or "=" in path:', "if False:")
        self.assertNotEqual(text, source())
        named = load(text)
        self.assertEqual(named("a=b.antt", "specs/a=b.antt"), "a=b.antt=specs/a=b.antt")

    def test_a_check_of_the_name_only_lets_a_path_through(self):
        text = source().replace('if "=" in name or "=" in path:', 'if "=" in name:')
        self.assertNotEqual(text, source())
        named = load(text)
        self.assertEqual(named("Lib.antt", "specs/a=b.antt"), "Lib.antt=specs/a=b.antt")


if __name__ == "__main__":
    unittest.main()
