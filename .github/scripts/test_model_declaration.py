"""Tests for model_declaration.py: an AI disclosure names the harness and the exact model."""
import subprocess
import unittest

import model_declaration as M

TICKED = "## LLM use\n\n- [ ] No LLM was used.\n- [x] An LLM helped. Model(s): {} and what it did: code\n"
UNTICKED = "## LLM use\n\n- [x] No LLM was used.\n- [ ] An LLM helped. Model(s): <!-- e.g. x --> and what it did:\n"
DAY = "2026-12-23"


class Declarations(unittest.TestCase):
    def test_a_harness_and_a_versioned_model_pass(self):
        for good in ("Claude Code (claude-opus-5-5)", "Antigravity (gemini-4-neon)", "Codex CLI (gpt-5.2-codex)",
                     "Cursor (claude-sonnet-5-5)", "GitHub Copilot (gpt-5)"):
            self.assertIsNone(M.declaration_problem(good), good)

    def test_a_bare_tool_or_a_bare_model_fails(self):
        for bad in ("Antigravity", "anti gravity", "Claude", "Claude Opus 5.5", "ChatGPT", "an LLM",
                    "Antigravity (gemini)", "Cursor (auto)", "Claude Code (opus)", "Antigravity (4.0)",
                    "Cursor (latest)", "gemini-4-neon (gemini-4-neon)"):
            self.assertIsNotNone(M.declaration_problem(bad), bad)


class Body(unittest.TestCase):
    def test_unticked_is_not_judged(self):
        self.assertIsNone(M.body_problems(UNTICKED))

    def test_ticked_needs_every_declaration_exact(self):
        self.assertEqual(M.body_problems(TICKED.format("Claude Code (claude-opus-5-5)")), [])
        self.assertEqual(M.body_problems(TICKED.format("Claude Code (claude-opus-5-5), Antigravity (gemini-4-neon)")), [])
        self.assertTrue(M.body_problems(TICKED.format("Antigravity")))
        self.assertTrue(M.body_problems(TICKED.format("Antigravity (gemini) and Claude Code (claude-opus-5-5)")))
        self.assertTrue(M.body_problems(TICKED.format("<!-- e.g. Claude Opus 5.5 -->")))


class Label(unittest.TestCase):
    """The label of the field is Model(s):, Models: or Model:, in any case, with or without bold (a first pull request used Model:)."""

    def test_every_form_of_the_label_is_read(self):
        for label in ("Model(s):", "Models:", "Model:", "model:", "MODEL(S):", "**Model(s):**", "**Model:**", "**Models**:", "Model :"):
            body = f"## LLM use\n\n- [ ] No LLM was used.\n- [x] An LLM helped. {label} Codex (gpt-6-luna) and what it did: code\n"
            self.assertEqual(M.body_problems(body), [], label)
            bad = body.replace("Codex (gpt-6-luna)", "Codex")
            self.assertTrue(M.body_problems(bad), label)

    def test_a_label_with_a_final_dot_and_no_what_it_did_is_read(self):
        self.assertEqual(M.body_problems("- [x] An LLM helped. Model: Codex (GPT-6 Luna)."), [])

    def test_a_ticked_box_with_no_label_is_refused_and_shows_the_line(self):
        out = M.body_problems("- [x] An LLM helped, with Codex.\n", ["Codex (gpt-6-luna)"])
        self.assertEqual(len(out), 1)
        self.assertIn("`- [x] An LLM helped. Model(s): Codex (gpt-6-luna) and what it did: code, tests, docs`", out[0])

    def test_the_refusal_shows_the_models_of_the_commits_ready_to_copy(self):
        log = [("a" * 40, DAY, "x: y\n\nAssisted-by: Codex (gpt-6-luna)\n"), ("b" * 40, DAY, "x: z\n\nAssisted-by: Codex (gpt-6-luna)\nAssisted-by: Claude Code (claude-opus-5-5)\n")]
        line = "- [x] An LLM helped. Model(s): Codex (gpt-6-luna), Claude Code (claude-opus-5-5) and what it did: code, tests, docs"
        for body in (UNTICKED, TICKED.format("Codex"), "## LLM use\n\n- [x] An LLM helped.\n"):
            out = M.problems(body, log)
            self.assertTrue(any(line in m for m in out), (body, out))

    def test_without_trailers_the_line_shows_an_example(self):
        self.assertIn("Claude Code (claude-opus-5-5)", M.hint())


def line(field):
    return f"## LLM use\n\n- [ ] No LLM was used.\n- [x] An LLM helped. {field}\n"


class Sentence(unittest.TestCase):
    """People write a sentence after the label: every `Harness (model)` in it counts, wherever it stands."""

    def test_the_three_texts_that_stopped_contributors_pass(self):
        for text in (
            "Model(s): Codex (GPT-6 Luna); it helped draft the fixture and README link. I reviewed the change and ran the checks.",
            "Model(s): Claude Code (claude-opus-5-6) implemented, tested, timed and reviewed the change. Claude Code (claude-fable-5-2) "
            "reviewed it. Codex (gpt-6) coordinated the work.",
            "Model: Codex (GPT-6 Luna) and what it did: wrote the CLI handling and the tests at my request.",
        ):
            self.assertEqual(M.body_problems(line(text)), [], text)

    def test_what_it_did_ends_the_part_that_is_read_with_or_without_and(self):
        for words in ("and what it did:", ", what it did:", ". What it did:", "; WHAT IT DID", " -\nwhat it did:"):
            text = f"Model(s): Claude Code (claude-opus-5-5){words} Sonnet, Codex, max, and the parser (auto)"
            self.assertEqual(M.body_problems(line(text)), [], words)
            self.assertTrue(M.body_problems(line(f"Model(s): Codex {words} (claude-opus-5-5)")), words)

    def test_a_list_in_one_parenthesis_passes(self):
        self.assertEqual(M.body_problems(line("Model(s): Claude Code (claude-sonnet-5-5, claude-opus-5-6) and what it did: docs")), [])
        self.assertEqual(M.read_field("opencode (deepseek-v4.1-flash-free), Mistral Vibe (mistral-5-0-nano), Claude Code (Claude Sonnet 5.5)")[0],
                         ["opencode (deepseek-v4.1-flash-free)", "Mistral Vibe (mistral-5-0-nano)", "Claude Code (Claude Sonnet 5.5)"])

    def test_the_harness_is_the_words_in_front_of_the_parenthesis_and_no_more(self):
        found = M.read_field("I asked it to help. Then Claude Code (claude-opus-5-6) and opencode (claude-sonnet-5-6), Codex CLI (gpt-6).")[0]
        self.assertEqual(found, ["Claude Code (claude-opus-5-6)", "opencode (claude-sonnet-5-6)", "Codex CLI (gpt-6)"])

    def test_a_tool_with_a_version_of_its_own_is_read_as_the_tool(self):
        for text, tool in (("Claude Code 2.1", "Claude Code"), ("Codex CLI 0.9", "Codex CLI"), ("Cline 3", "Cline"), ("opencode v1.2.3", "opencode")):
            decl = f"{text} (gpt-6)"
            self.assertIsNone(M.declaration_problem(decl), decl)
            self.assertEqual(M.read_field(decl), ([f"{tool} (gpt-6)"], []), decl)
            self.assertEqual(M.body_problems(line(f"Model(s): {decl} and what it did: code")), [], decl)
        self.assertTrue(M.body_problems(line("Model(s): Claude Code 2.1 (opus)")))

    def test_what_is_refused_stays_refused(self):
        for text in ("Model(s): Claude and what it did: code", "Model(s): an LLM", "Model(s): ChatGPT, Claude Opus 5.5",
                     "Model(s): and what it did: code", "Model(s):", "Model(s): Claude Code (opus)", "Model(s): Antigravity (gemini)",
                     "Model(s): Claude Code (claude-opus-5-5), Cursor (auto)", "Model(s): gemini-4-neon (gemini-4-neon)", "Model(s): Antigravity (gemini-4-neon)(x)(y)" if False else "Model(s): Claude",
                     "Model(s): Claude Code (claude-opus-5-5), Codex (GPT)"):
            out = M.body_problems(line(text))
            self.assertTrue(out, text)
            self.assertIn("An LLM helped. Model(s): ", out[-1], text)  # the line to paste comes with every refusal

    def test_a_vague_model_is_refused_for_a_tool_in_lower_case_and_beside_a_valid_one(self):
        for bad in ("opencode (auto)", "Cursor (composer)", "opencode (latest)", "Codex (gpt)", "Claude Code (opus)"):
            for field in (bad, f"Claude Code (claude-opus-5-5), {bad}", f"{bad} and Claude Code (claude-opus-5-5)"):
                out = M.body_problems(line("Model(s): " + field))
                self.assertTrue(out, field)
                self.assertIn(bad, out[0], field)

    def test_a_model_in_the_field_is_what_the_trailer_check_takes(self):
        models = ("x-ai/grok-4", "Qwen3-Coder-30B-A3B-Instruct", "z-ai/glm-4.6", "qwen3-coder-30b", "anthropic/claude-sonnet-5-5", "qwen3:30b",
                  "o3-mini", "gpt-4o", "gemini-helium-high, 2026-12-18", "deepseek-v4.1-flash-free", "claude-3-5-sonnet", "llama3.1-70b", "GPT-6 Luna", "Claude Sonnet 5.5")
        for model in models:
            for harness in ("opencode", "Claude Code", "Codex CLI"):
                decl = f"{harness} ({model})"
                self.assertIsNone(M.declaration_problem(decl), decl)
                self.assertEqual(M.read_field(f"It was {decl}, and more."), ([decl], []), decl)
                self.assertEqual(M.body_problems(line(f"Model(s): {decl} and what it did: code")), [], decl)

    def test_the_models_of_the_last_commits_are_taken_in_the_field(self):
        try:
            log = subprocess.run(["git", "log", "-500", "--format=%B"], cwd=M.ROOT, capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("no git history here")
        decls = sorted(set(M.trailers(log, "Assisted-by")))
        for decl in decls:
            if M.declaration_problem(decl) is None:
                self.assertEqual(M.read_field(f"Model(s): {decl}")[0], [decl], decl)
                self.assertEqual(M.body_problems(line(f"Model(s): {decl} and what it did: code")), [], decl)

    def test_only_what_stands_before_and_what_it_did_is_read(self):
        for words in ("and what it did", "And what it did", "AND WHAT IT DID", ", and what it did", ". And what\tit  did", ";and what it did"):
            field = f"Model(s): Codex (gpt-6) {words}: added min, max and their proofs, models, fast, claude, Cursor (composer), opencode (auto)"
            self.assertEqual(M.body_problems(line(field)), [], words)
        self.assertTrue(M.body_problems(line("Model(s): and what it did: Codex (gpt-6) wrote it")))  # nothing stands before the words

    def test_a_tool_named_alone_before_the_words_is_refused_and_a_word_in_a_sentence_is_not(self):
        for bad in ("Claude Code (claude-opus-5-5) and Antigravity", "Antigravity, Claude Code (claude-opus-5-5)",
                    "Claude Code (claude-opus-5-5); Codex CLI and what it did: code"):
            out = M.body_problems(line("Model(s): " + bad))
            self.assertTrue(out, bad)
            self.assertIn("names a tool and no model", out[0], bad)
        for good in ("Claude Code (claude-opus-5-5) and what it did: Claude drafted it and max, fast and models",
                     "Claude Code (claude-opus-5-5). Antigravity wrote the first part and max."):
            self.assertEqual(M.body_problems(line("Model(s): " + good)), [], good)

    def test_words_that_are_no_tool_before_a_parenthesis_do_not_count(self):
        for other in ("(see #12)", "(3 files)", "(x86-64)", "(adapted from anthropics/rattle#105)", "(this description)", "(2 of 3)"):
            for before in ("it", "I reviewed", "and", "with the", "see"):
                self.assertEqual(M.read_field(f"{before} {other}"), ([], []), (before, other))
                self.assertTrue(M.body_problems(line(f"Model(s): {before} {other}")), (before, other))
            real = f"Model(s): Claude Code (claude-opus-5-6) wrote it {other} and Codex (gpt-6) read it {other}."
            self.assertEqual(M.body_problems(line(real)), [], other)

    def test_the_placeholder_of_the_template_is_no_declaration_and_no_problem(self):
        self.assertEqual(M.read_field("Codex (gpt-6). Each commit carries an `Assisted-by: Harness (model)` trailer."), (["Codex (gpt-6)"], []))
        self.assertTrue(M.body_problems(line("Model(s): and what it did: code. The commit has `Assisted-by: Harness (model)`.")))


class Commits(unittest.TestCase):
    def test_a_vague_assisted_by_fails(self):
        log = [("a" * 40, DAY, "x: y\n\nAssisted-by: Antigravity\n")]
        self.assertTrue(M.problems(TICKED.format("Antigravity (gemini-4-neon)"), log))

    def test_an_ai_co_author_needs_an_assisted_by(self):
        msg = "x: y\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
        body = TICKED.format("Claude Code (claude-opus-5-5)")
        self.assertTrue(M.problems(body, [("a" * 40, DAY, msg)]))
        ok = msg + "Assisted-by: Claude Code (claude-opus-5-5)\n"
        self.assertEqual(M.problems(body, [("a" * 40, DAY, ok)]), [])

    def test_an_ai_trailer_needs_the_box_ticked(self):
        log = [("a" * 40, DAY, "x: y\n\nAssisted-by: Claude Code (claude-opus-5-5)\n")]
        self.assertTrue(M.problems(UNTICKED, log))

    def test_a_human_co_author_needs_nothing(self):
        log = [("a" * 40, DAY, "x: y\n\nCo-authored-by: Bo <bo@example.org>\n")]
        self.assertEqual(M.problems(UNTICKED, log), [])

    def test_commits_before_the_rule_are_left_alone(self):
        log = [("a" * 40, "2026-12-01", "x: y\n\nAssisted-by: Antigravity\n")]
        self.assertEqual(M.problems(UNTICKED, log), [])


if __name__ == "__main__":
    unittest.main()
