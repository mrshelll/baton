"""The CLI: exit codes are the protocol with the model."""
import json
import os
import socket
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone

from tests.helpers import REPO_ROOT, BaseCase, clean_env

OK, OVER_BUDGET, INVALID, ENVIRONMENT = 0, 1, 2, 3


class Base(BaseCase):
    def draft(self, text):
        local = self.project / ".baton" / "local"
        local.mkdir(parents=True, exist_ok=True)
        (local / "draft.md").write_text(text, encoding="utf-8")

    def handoff(self):
        return (self.project / ".baton" / "HANDOFF.md").read_text(encoding="utf-8")


class TestContext(Base):
    def test_is_short_and_useful(self):
        self.init_git()
        p = self.cli("context")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertLessEqual(len(p.stdout.strip().split("\n")), 25,
                             "the context cannot eat the budget it protects")
        self.assertIn("branch", p.stdout)

    def test_says_where_a_rejected_draft_is_saved(self):
        draft = self.project / ".baton" / "local" / "draft.md"
        self.assertIn(f"draft: saved to {draft} only if it is rejected",
                      self.cli("context").stdout)

    def test_the_missing_gitignore_line_is_not_the_model_s_business(self):
        # It is for the person: the receipt says it, and here it would only
        # invite one more command.
        self.init_git()
        self.assertNotIn("gitignore", self.cli("context").stdout)

    def test_works_without_git(self):
        self.assertEqual(self.cli("context").returncode, OK)


class TestContextInjected(Base):
    """`context --inject` runs while the skill loads, where any other exit code
    than 0 aborts the whole skill."""

    def project_in(self, name):
        document = self.project / name / ".baton" / "HANDOFF.md"
        document.parent.mkdir(parents=True)
        document.write_text("---\nbaton: 1\nmode: memory\n---\n## State\nx\n", encoding="utf-8")

    def configure(self, text):
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "baton.json").write_text(text, encoding="utf-8")

    def test_it_says_what_context_says(self):
        self.init_git()
        plain, injected = self.cli("context"), self.cli("context", "--inject")
        self.assertEqual((injected.returncode, injected.stderr), (OK, ""))
        self.assertEqual(injected.stdout, plain.stdout)

    def test_inject_never_fails(self):
        self.project_in("radar")
        self.project_in("facturación")
        self.assertEqual(self.cli("context").returncode, ENVIRONMENT)
        p = self.cli("context", "--inject")
        self.assertEqual((p.returncode, p.stderr), (OK, ""))
        for expected in ("Ask the USER in ONE line", "  radar  (radar)", "  facturación  "):
            self.assertEqual(p.stdout.count(expected), 1, p.stdout)

    def test_a_corrupt_config_does_not_fail_it(self):
        self.configure("{not json")
        p = self.cli("context", "--inject")
        self.assertEqual((p.returncode, p.stderr), (OK, ""))
        self.assertIn("valid sections:", p.stdout)

    def run_in_process(self, stdout, snapshot=None):
        """In process, printing to `stdout`; `snapshot` stands in for git's."""
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location(
            "baton_cli_inject", REPO_ROOT / "scripts" / "baton.py")
        cli = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cli   # its dataclass looks itself up there
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(cli)
        with mock.patch.object(cli.gitinfo, "snapshot", snapshot or cli.gitinfo.snapshot), \
                mock.patch.dict(os.environ, clean_env(), clear=True), \
                mock.patch.object(sys, "stdout", stdout):
            return cli.main(["context", "--inject", "--cwd", str(self.project)])

    def test_a_crash_is_one_line(self):
        import io
        from unittest import mock
        out = io.StringIO()
        code = self.run_in_process(out, snapshot=mock.Mock(side_effect=RuntimeError("two\nlines")))
        self.assertEqual(code, OK)
        self.assertEqual(len(out.getvalue().splitlines()), 1, out.getvalue())
        self.assertIn("RuntimeError: two lines", out.getvalue())

    def test_a_terminal_that_cannot_encode_it_does_not_fail_it(self):
        import io
        out = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        self.configure('{"language": "es"}')
        self.assertEqual(self.run_in_process(out), OK)
        out.flush()
        self.assertIn(b"valid sections: Estado", out.buffer.getvalue())


class TestWrite(Base):
    def test_happy_path(self):
        self.init_git()
        self.draft("## State\nMigration to PaymentIntents half done.\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr + p.stdout)
        doc = self.handoff()
        self.assertIn("mode: memory", doc)
        self.assertIn("PaymentIntents", doc)
        self.assertIn("## Context", doc)

    def test_what_is_written_reads_back(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import document
        self.init_git()
        self.draft("## State\nx\n## Next step\ndo Y in a.py:1\n")
        self.cli("write", "--mode", "continue")
        self.assertEqual(document.read_mode(self.handoff()), "continue")

    def test_no_draft_is_a_structure_error(self):
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, INVALID)
        self.assertIn("--draft -", p.stderr)

    def test_a_draft_without_state_is_a_structure_error(self):
        self.draft("## Traps\nwatch out for X\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, INVALID)
        self.assertIn("State", p.stderr)

    def test_a_filler_section_is_left_out(self):
        self.draft("## State\nx\n## Blockers\nnone\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertNotIn("Blockers", self.handoff())

    def test_continue_without_a_file_is_written_as_memory(self):
        for tail in ("", "## Next step\nask Miguel\n"):
            with self.subTest(tail=tail):
                self.draft("## State\nx\n" + tail)
                p = self.cli("write", "--mode", "continue")
                self.assertEqual(p.returncode, OK, p.stderr)
                self.assertIn("mode: memory", self.handoff())
                receipt = p.stdout.splitlines()
                self.assertEqual(len(receipt), 3, p.stdout)
                self.assertIn("mode memory", receipt[1])
                self.assertIn("continue → memory", receipt[2])
                self.assertIn("Next step", receipt[2])

    def test_a_mode_that_stands_is_not_mentioned(self):
        for mode in ("continue", "memory"):
            with self.subTest(mode=mode):
                self.draft("## State\nx\n## Next step\ndo Y in a.py:1\n")
                p = self.cli("write", "--mode", mode)
                self.assertIn(f"mode: {mode}", self.handoff())
                self.assertEqual(len(p.stdout.splitlines()), 2, p.stdout)

    def test_the_downgrade_reaches_the_register_and_the_trimmed_handoff(self):
        # The register remembers the mode the session holds: with the requested
        # one, a resume would deliver this handoff again.
        sys.path.insert(0, str(REPO_ROOT))
        from lib import document, storage
        fat = "## State\n" + "a fairly long filler line\n" * 200
        env = dict(clean_env(), BATON_SESSION_ID="s1")
        for _ in range(3):
            self.draft(fat)
            p = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "write",
                 "--mode", "continue", "--cwd", str(self.project)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("trimmed by baton", self.handoff())
        self.assertEqual(document.read_mode(self.handoff()), "memory")
        self.assertTrue(storage.delivered_in(
            storage.Paths(self.project), document.fingerprint(self.handoff()), "s1", "memory"))

    def test_a_trimmed_continue_is_written_as_memory_and_says_why(self):
        # The minimum keeps State alone: `continue` with no next step would send
        # the next session to work on nothing.
        sys.path.insert(0, str(REPO_ROOT))
        from lib import document, storage
        fat = "## State\n" + "a fairly long filler line\n" * 200
        env = dict(clean_env(), BATON_SESSION_ID="s1")
        for mode, tail, dropped in (
                ("continue", "## Next step\ndo Y in a.py:1\n", "Left out: Next step"),
                ("continue", "## Next step\nask Miguel\n", "Left out: Next step"),
                ("memory", "## Traps\nX\n## Decisions and why\na — b\n",
                 "Left out: Decisions and why, Traps"),
                ("memory", "", None)):
            with self.subTest(mode=mode, tail=tail):
                for _ in range(3):
                    self.draft(fat + tail)
                    p = subprocess.run(
                        [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "write",
                         "--mode", mode, "--cwd", str(self.project)],
                        stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env,
                        timeout=60)
                self.assertEqual(p.returncode, OK, p.stderr)
                doc = self.handoff()
                self.assertIn("trimmed by baton", doc)
                self.assertEqual(document.read_mode(doc), "memory")
                self.assertTrue(storage.delivered_in(
                    storage.Paths(self.project), document.fingerprint(doc), "s1", "memory"))
                receipt = p.stdout.splitlines()
                self.assertIn("mode memory", receipt[1])
                self.assertEqual(len(receipt), 3, p.stdout)
                self.assertRegex(receipt[2], r'only "State" was kept \(\d+ of 200 lines\)')
                kept = int(receipt[2].split("(")[1].split()[0])
                self.assertEqual(doc.count("a fairly long filler line"), kept)
                if dropped:
                    self.assertTrue(receipt[2].endswith(dropped), receipt[2])
                else:
                    self.assertNotIn("Left out", receipt[2])

    def test_a_trim_that_leaves_nothing_says_so(self):
        # Whole lines only: one that does not fit takes all of State with it.
        for _ in range(3):
            self.draft("## State\n" + "word " * 2000 + "\n")
            p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("(0 of 1 lines)", p.stdout)

    def test_a_trim_is_told_in_the_project_s_language(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "baton.json").write_text('{"language": "es"}', encoding="utf-8")
        for _ in range(3):
            self.draft("## Estado\n" + "x\n" * 300 + "## Trampas\nX\n")
            p = self.cli("write", "--mode", "memory")
        self.assertRegex(p.stdout, r"solo queda «Estado» \(\d+ de 300 líneas\)\. Fuera: Trampas\n")

    def test_the_downgrade_survives_a_terminal_without_the_arrow(self):
        self.draft("## State\nx\n")
        p = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "write",
             "--mode", "continue", "--cwd", str(self.project)],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
            env=dict(clean_env(), PYTHONIOENCODING="cp1252"))
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertNotIn(b"Traceback", p.stderr)

    def test_a_closed_stdout_does_not_fail_a_written_handoff(self):
        # `>&-`: Python starts with no sys.stdout at all.
        self.draft("## State\nx\n")
        p = subprocess.run(
            ["sh", "-c", 'exec "$@" >&-', "sh", sys.executable,
             str(REPO_ROOT / "scripts" / "baton.py"), "write", "--mode", "continue",
             "--cwd", str(self.project)],
            stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=60,
            env=clean_env())
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("mode: memory", self.handoff())

    def test_going_over_budget_is_exit_one(self):
        self.draft("## State\n" + "filler line\n" * 200)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OVER_BUDGET, p.stderr)
        self.assertIn("Attempt 1 of 3", p.stderr)

    def test_on_failure_nothing_is_written_and_the_previous_survives(self):
        self.init_git()
        self.draft("## State\ngood\n")
        self.cli("write", "--mode", "memory")
        before = self.handoff()
        self.draft("## State\n" + "x\n" * 300)
        self.cli("write", "--mode", "memory")
        self.assertEqual(self.handoff(), before, "the previous handoff must survive")

    def test_on_the_third_attempt_it_writes_a_minimum_and_says_so(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import budget
        self.init_git()
        fat = "## State\n" + "a fairly long filler line\n" * 200
        for _ in (1, 2):
            self.draft(fat)
            self.assertEqual(self.cli("write", "--mode", "memory").returncode, OVER_BUDGET)
        self.draft(fat)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        doc = self.handoff()
        self.assertIn("trimmed by baton", doc)
        self.assertTrue(budget.evaluate(doc).fits, budget.measure(doc))

    def test_a_rewritten_draft_is_the_next_attempt(self):
        # What a model really does: it trims and tries again, never the same text.
        self.init_git()
        for n, lines in ((1, 300), (2, 250)):
            self.draft("## State\n" + "a fairly long filler line\n" * lines)
            self.assertIn(f"Attempt {n} of 3", self.cli("write", "--mode", "memory").stderr)
        self.draft("## State\n" + "a fairly long filler line\n" * 200)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("trimmed by baton", self.handoff())

    def test_a_new_handoff_does_not_inherit_the_attempts_of_an_abandoned_one(self):
        # `context` is how a handoff begins. Counting on from the last one would
        # trim this draft on its first failure.
        self.init_git()
        fat = "## State\n" + "a fairly long filler line\n" * 200
        for _ in (1, 2):
            self.draft(fat)
            self.cli("write", "--mode", "memory")
        self.cli("context")
        self.draft(fat)
        self.assertIn("Attempt 1 of 3", self.cli("write", "--mode", "memory").stderr)

    def test_a_success_resets_the_attempt_counter(self):
        self.init_git()
        self.draft("## State\n" + "x\n" * 300)
        self.cli("write", "--mode", "memory")
        self.draft("## State\nbrief\n")
        self.assertEqual(self.cli("write", "--mode", "memory").returncode, OK)
        self.draft("## State\n" + "x\n" * 300)
        self.assertIn("Attempt 1 of 3", self.cli("write", "--mode", "memory").stderr,
                      "the counter did not reset after a success")

    def test_an_invalid_mode_is_rejected_with_an_explanation(self):
        self.draft("## State\nx\n")
        p = self.cli("write", "--mode", "whatever")
        self.assertEqual(p.returncode, INVALID)
        self.assertIn("continue", p.stderr)

    def test_writing_enables_the_project(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import storage
        self.assertFalse(storage.is_enabled(self.project))
        self.draft("## State\nx\n")
        self.cli("write", "--mode", "memory")
        self.assertTrue(storage.is_enabled(self.project))

    def test_spanish_config_writes_spanish_sections(self):
        import json
        claude = self.project / ".claude"; claude.mkdir(exist_ok=True)
        (claude / "baton.json").write_text(json.dumps({"language": "es"}), encoding="utf-8")
        self.draft("## Estado\nvamos por aqui\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        doc = self.handoff()
        self.assertIn("## Estado", doc)
        self.assertIn("## Contexto", doc)
        self.assertIn("mode: memory", doc, "the mode enum stays English in every language")


class TestTheGitignoreLine(Base):
    """The receipt says it until git leaves `.baton/local/` out."""

    def init_git(self):
        super().init_git()
        self.git("config", "core.excludesFile", os.devnull)  # not whoever runs this

    def receipt(self, *args):
        p = self.cli("write", "--mode", "memory", "--draft", "-", *args, stdin="## State\nx\n")
        self.assertEqual(p.returncode, OK, p.stderr)
        return p.stdout.splitlines()

    def ignore(self, line, where=""):
        (self.project / where / ".gitignore").write_text(line + "\n", encoding="utf-8")

    def test_it_is_the_last_line_while_it_is_missing(self):
        self.init_git()
        for _ in range(2):
            receipt = self.receipt()
            self.assertEqual(len(receipt), 3, receipt)
            self.assertIn("`.baton/local/`", receipt[-1])
            self.assertIn(str(self.project / ".gitignore"), receipt[-1])

    def test_any_rule_that_covers_it_silences_it(self):
        self.init_git()
        for line in (".baton/local/", "/.baton/local", ".baton/", "**/.baton/local/"):
            with self.subTest(line=line):
                self.ignore(line)
                self.assertEqual(len(self.receipt()), 2)

    def test_a_rule_for_some_of_the_files_does_not(self):
        self.init_git()
        for line in ("*.jsonl", ".baton/local/*.jsonl", "*.md", "*.json"):
            with self.subTest(line=line):
                self.ignore(line)
                self.assertIn("`.baton/local/`", self.receipt()[-1])

    def test_a_sub_project_goes_by_the_rules_that_reach_it(self):
        self.init_git()
        (self.project / "sub").mkdir()
        self.ignore(".baton/local/")   # anchored: it says nothing of sub/.baton
        self.assertIn(str(self.project / "sub" / ".gitignore"),
                      self.receipt("--project", "sub")[-1])
        self.ignore("**/.baton/local/")
        self.assertEqual(len(self.receipt("--project", "sub")), 2)

    def test_without_a_repo_there_is_nothing_to_say(self):
        self.assertEqual(len(self.receipt()), 2)

    def test_it_speaks_the_project_s_language(self):
        self.init_git()
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "baton.json").write_text('{"language": "es"}', encoding="utf-8")
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin="## Estado\nx\n")
        self.assertIn("añade `.baton/local/` a", p.stdout)


class TestWriteFromStdin(Base):
    """`--draft -`: the body travels in the same command that writes it."""

    def setUp(self):
        super().setUp()
        self.draft_path = self.project / ".baton" / "local" / "draft.md"

    def test_the_body_comes_through_stdin_untouched(self):
        body = "## State\nañadí `a.py:1` y $HOME sigue literal\n"
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("añadí `a.py:1` y $HOME sigue literal", self.handoff())

    def test_a_rejected_stdin_body_is_kept_as_the_draft(self):
        body = "## Traps\nwatch out for X\n"
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
        self.assertEqual(p.returncode, INVALID)
        self.assertEqual(self.draft_path.read_text(encoding="utf-8"), body)
        self.assertIn(str(self.draft_path), p.stderr)

    def test_an_empty_stdin_is_a_structure_error(self):
        for body in ("", " \n\n"):
            with self.subTest(body=body):
                p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
                self.assertEqual(p.returncode, INVALID)
                self.assertFalse((self.project / ".baton").exists())

    def test_a_body_over_budget_is_kept_too(self):
        body = "## State\n" + "filler line\n" * 200
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
        self.assertEqual(p.returncode, OVER_BUDGET, p.stderr)
        self.assertIn("Attempt 1 of 3", p.stderr)
        self.assertEqual(self.draft_path.read_text(encoding="utf-8"), body)
        self.assertIn(str(self.draft_path), p.stderr)

    def hold_the_lock(self):
        local = self.draft_path.parent
        local.mkdir(parents=True, exist_ok=True)
        lock = local / ".lock"
        lock.write_text("99999", encoding="utf-8")  # fresh: another writer
        return lock

    def test_a_busy_lock_keeps_the_body_and_the_plain_command_writes_it(self):
        lock = self.hold_the_lock()
        body = "## State\nañadí `a.py:1`\n"
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
        self.assertEqual(p.returncode, ENVIRONMENT, p.stderr)
        self.assertEqual(self.draft_path.read_text(encoding="utf-8"), body)
        lock.unlink()
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("añadí `a.py:1`", self.handoff())

    def test_a_storage_error_keeps_the_body_too(self):
        # A folder where the document goes: the replace fails, `local/` does not.
        (self.project / ".baton" / "HANDOFF.md").mkdir(parents=True)
        body = "## State\nx\n"
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
        self.assertEqual(p.returncode, ENVIRONMENT, p.stderr)
        self.assertEqual(self.draft_path.read_text(encoding="utf-8"), body)
        self.assertIn(str(self.draft_path), p.stderr)

    def test_a_busy_lock_says_nothing_of_a_draft_that_came_from_a_file(self):
        self.hold_the_lock()
        self.draft("## State\nx\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, ENVIRONMENT, p.stderr)
        self.assertNotIn("draft.md", p.stderr)

    def test_each_exit_gives_its_own_instruction_and_no_other(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import output
        lock = self.hold_the_lock()
        fits = "## State\nx\n"
        for language in ("en", "es"):
            claude = self.project / ".claude"
            claude.mkdir(exist_ok=True)
            (claude / "baton.json").write_text(f'{{"language": "{language}"}}', encoding="utf-8")
            strings = output.load_strings(language)
            texts = {key: strings["cli"][key].format(path=self.draft_path)
                     for key in ("draft_copy", "draft_kept", "draft_safe")}
            state = strings["sections"]["state"]
            for body, code, own in (
                    (f"## {state}\n" + "x\n" * 300, OVER_BUDGET, "draft_copy"),
                    ("loose\n" + fits, INVALID, "draft_kept"),
                    (f"## {state}\nx\n", ENVIRONMENT, "draft_safe")):
                with self.subTest(language=language, code=code):
                    p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
                    self.assertEqual(p.returncode, code, p.stderr)
                    self.assertEqual([k for k, t in texts.items() if t in p.stderr], [own])
        self.assertTrue(lock.exists())

    def test_how_to_trim_names_no_tool(self):
        # The same text answers a draft in a file and one sent through stdin.
        sys.path.insert(0, str(REPO_ROOT))
        from lib import output
        for language in ("en", "es"):
            text = output.load_strings(language)["budget"]["how_to_trim"]
            for tool in ("Write", "Edit"):
                self.assertNotIn(tool, text)

    def test_the_kept_draft_is_fixed_in_place_and_written_without_the_flag(self):
        self.cli("write", "--mode", "memory", "--draft", "-", stdin="## Traps\nX\n")
        self.draft("## State\nfixed\n## Traps\nX\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("fixed", self.handoff())
        self.assertFalse(self.draft_path.exists())

    def test_a_rejection_for_size_after_a_fixed_draft_takes_a_new_body(self):
        # Exit 2, the draft fixed in place, exit 1: "the same command" would be the
        # one that reads the file, and write the old body whatever came with it.
        self.cli("write", "--mode", "memory", "--draft", "-", stdin="## Traps\nold\n")
        self.draft("## State\n" + "an old line\n" * 200)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, OVER_BUDGET, p.stderr)
        self.assertIn("--draft -", p.stderr)
        self.assertNotIn("draft.md", p.stderr)
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin="## State\nthe new body\n")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("the new body", self.handoff())
        self.assertNotIn("old", self.handoff())
        self.assertFalse(self.draft_path.exists())

    def test_every_rejection_for_size_asks_for_the_whole_body(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import output
        for language in ("en", "es"):
            strings = output.load_strings(language)
            for text in (strings["budget"]["how_to_trim"], strings["cli"]["draft_copy"]):
                with self.subTest(language=language, text=text):
                    self.assertIn("--draft -", text)

    def test_a_refusal_that_saved_nothing_points_at_no_older_draft(self):
        older = "## State\nan older, rejected one\n"
        self.draft(older)
        for mode, body in (("whatever", "## State\nx\n"), ("memory", " \n")):
            with self.subTest(mode=mode):
                p = self.cli("write", "--mode", mode, "--draft", "-", stdin=body)
                self.assertEqual(p.returncode, INVALID)
                self.assertNotIn("draft.md", p.stderr)
                self.assertIn("--draft -", p.stderr, "it says how to send the body again")
                self.assertEqual(self.draft_path.read_text(encoding="utf-8"), older)

    def test_a_saved_draft_still_wrong_is_named_again(self):
        self.draft("## Traps\nX\n")
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, INVALID)
        self.assertIn(str(self.draft_path), p.stderr)

    def test_a_success_leaves_no_stale_draft(self):
        self.draft("## State\nan older, rejected one\n")
        p = self.cli("write", "--mode", "memory", "--draft", "-", stdin="## State\nnew\n")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertNotIn("older", self.handoff())
        self.assertFalse(self.draft_path.exists())

    def test_an_invalid_mode_keeps_no_draft(self):
        p = self.cli("write", "--mode", "whatever", "--draft", "-", stdin="## State\nx\n")
        self.assertEqual(p.returncode, INVALID)
        self.assertIn("continue", p.stderr)
        self.assertFalse((self.project / ".baton").exists())

    def test_a_draft_that_cannot_be_kept_does_not_hide_the_rejection(self):
        (self.project / ".baton").write_text("a file where the folder goes\n", encoding="utf-8")
        for body, code, said in (("## Traps\nX\n", INVALID, "State"),
                                 ("## State\n" + "x\n" * 300, OVER_BUDGET, "Attempt 1 of 3")):
            with self.subTest(code=code):
                p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertIn(said, p.stderr)
                self.assertNotIn("draft.md", p.stderr, "it promised a draft that is not there")

    def test_the_body_is_utf8_whatever_the_locale_says(self):
        p = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "write",
             "--mode", "memory", "--draft", "-", "--cwd", str(self.project)],
            input="## State\r\nañadí ".encode("utf-8") + b"\xff x\r\n",
            capture_output=True, timeout=60,
            env=dict(clean_env(), PYTHONIOENCODING="latin-1"))
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("## State\nañadí \ufffd x\n".encode("utf-8"),
                      (self.project / ".baton" / "HANDOFF.md").read_bytes())

    def test_a_closed_stdin_is_an_empty_body(self):
        p = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "write",
             "--mode", "memory", "--draft", "-", "--cwd", str(self.project)],
            capture_output=True, text=True, timeout=60, env=clean_env(),
            preexec_fn=lambda: os.close(0))
        self.assertEqual(p.returncode, INVALID, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_a_draft_given_by_path_stays_where_it_is(self):
        mine = self.project / "my draft.md"
        mine.write_text("## Traps\nX\n", encoding="utf-8")
        p = self.cli("write", "--mode", "memory", "--draft", str(mine))
        self.assertEqual(p.returncode, INVALID)
        self.assertFalse(self.draft_path.exists())
        self.assertNotIn(str(self.draft_path), p.stderr)


class TestABodyWithoutTheFlag(Base):
    """`write` with no `--draft` and a body on stdin anyway: whoever sent it
    means that one, not the draft an earlier rejection left."""

    OLD, NEW = "## State\nthe old one\n", "## State\nthe new one\n"

    def setUp(self):
        super().setUp()
        self.draft_path = self.project / ".baton" / "local" / "draft.md"

    def write(self, *args, **run):
        run.setdefault("stdin", subprocess.DEVNULL)
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "write", "--mode", "memory",
             "--cwd", str(self.project), *args],
            capture_output=True, text=True, env=clean_env(), timeout=20, **run)

    def send(self, body, how, *args):
        """`body` waiting on stdin before the command starts: `<<` is a file in
        some shells and a pipe in others."""
        if how == "heredoc":
            return subprocess.run(
                ["sh", "-c", f"\"$@\" <<'BATON_DRAFT'\n{body}BATON_DRAFT\n", "sh", sys.executable,
                 str(REPO_ROOT / "scripts" / "baton.py"), "write", "--mode", "memory",
                 "--cwd", str(self.project), *args],
                capture_output=True, text=True, env=clean_env(), timeout=20)
        if how == "file":
            path = self.project / "sent.md"
            path.write_text(body, encoding="utf-8")
            with path.open("rb") as f:
                return self.write(*args, stdin=f)
        r, w = os.pipe()
        try:
            os.write(w, body.encode("utf-8"))
            os.close(w)
            return self.write(*args, stdin=r)
        finally:
            os.close(r)

    def assert_written(self, p, body):
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertTrue(self.handoff().endswith(body), self.handoff())

    def test_it_is_written_and_not_the_older_draft(self):
        for how in ("heredoc", "file", "pipe"):
            with self.subTest(how=how):
                self.draft(self.OLD)
                self.assert_written(self.send(self.NEW, how), self.NEW)
                self.assertFalse(self.draft_path.exists())

    def test_another_body_after_a_busy_lock(self):
        self.draft_path.parent.mkdir(parents=True)
        lock = self.draft_path.parent / ".lock"
        for how in ("heredoc", "file", "pipe"):
            with self.subTest(how=how):
                lock.write_text("99999", encoding="utf-8")
                self.assertEqual(self.send(self.OLD, how, "--draft", "-").returncode, ENVIRONMENT)
                self.assertEqual(self.draft_path.read_text(encoding="utf-8"), self.OLD)
                lock.unlink()
                self.assert_written(self.send(self.NEW, how), self.NEW)

    def test_a_short_body_after_two_rejections_for_size(self):
        # Read from the draft it would be the third failure: the fat one, trimmed,
        # over a good handoff.
        fat = "## State\n" + "a fairly long filler line\n" * 200
        for how in ("heredoc", "file", "pipe"):
            with self.subTest(how=how):
                for _ in range(2):
                    self.assertEqual(self.send(fat, how, "--draft", "-").returncode, OVER_BUDGET)
                p = self.send(self.NEW, how)
                self.assert_written(p, self.NEW)
                self.assertEqual(len(p.stdout.splitlines()), 2, p.stdout)

    def test_a_refusal_treats_it_like_one_sent_with_the_flag(self):
        self.draft(self.OLD)
        p = self.send("## Traps\nX\n", "file")
        self.assertEqual(p.returncode, INVALID)
        self.assertEqual(self.draft_path.read_text(encoding="utf-8"), "## Traps\nX\n")
        self.assertIn(str(self.draft_path), p.stderr)
        p = self.send(self.NEW, "file", "--mode", "whatever")
        self.assertEqual(p.returncode, INVALID)
        self.assertIn("this body was not saved", p.stderr)

    def test_without_a_body_the_draft_is_written(self):
        used = self.project / "read already.md"
        used.write_text(self.NEW, encoding="utf-8")
        with used.open("rb") as at_the_end:
            at_the_end.seek(0, os.SEEK_END)
            for name, run in (("no stdin", lambda: self.write()),
                              ("closed", lambda: self.write(
                                  stdin=None, preexec_fn=lambda: os.close(0))),
                              ("at its end", lambda: self.write(stdin=at_the_end)),
                              ("empty pipe", lambda: self.send("", "pipe")),
                              ("blank pipe", lambda: self.send(" \n\n", "pipe")),
                              ("blank file", lambda: self.send("\n", "file"))):
                with self.subTest(stdin=name):
                    self.draft(self.OLD)
                    self.assert_written(run(), self.OLD)

    def test_an_open_stdin_that_never_writes_is_not_waited_for(self):
        pipe, pair = os.pipe(), socket.socketpair()
        self.addCleanup(lambda: [os.close(fd) for fd in pipe] + [s.close() for s in pair])
        for name, stdin in (("pipe", pipe[0]), ("socket", pair[0])):
            with self.subTest(stdin=name):
                self.draft(self.OLD)
                self.assert_written(self.write(stdin=stdin), self.OLD)

    def test_a_draft_given_by_path_never_looks_at_stdin(self):
        mine = self.project / "my draft.md"
        mine.write_text(self.OLD, encoding="utf-8")
        for how in ("heredoc", "file", "pipe"):
            with self.subTest(how=how):
                self.assert_written(self.send(self.NEW, how, "--draft", str(mine)), self.OLD)
        self.assertEqual(self.send(self.NEW, "file", "--draft", str(mine) + ".gone").returncode,
                         INVALID)


class TestTheDurationOfAWrite(Base):
    """`context` starts the clock and the `write` that succeeds stops it."""

    BODY = "## State\nwhere we are\n"

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(REPO_ROOT))
        from lib import storage
        self.storage = storage
        self.paths = storage.Paths(self.project)

    def write(self, body=BODY, code=OK, *args):
        p = self.cli("write", "--mode", "memory", "--draft", "-", *args, stdin=body)
        self.assertEqual(p.returncode, code, p.stderr)

    def started(self, **ago):
        self.paths.ensure_local()
        self.paths.started.write_text(json.dumps({"ts": (
            datetime.now(timezone.utc) - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")}),
            encoding="utf-8")

    def writes(self, paths=None):
        log = (paths or self.paths).log
        if not log.exists():
            return []
        entries = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        return [e for e in entries if e["event"] == "write"]

    def test_a_write_logs_its_duration(self):
        self.write()
        self.cli("context")
        self.assertTrue(self.paths.started.exists())
        self.write()
        entry = self.writes()[-1]
        self.assertIs(type(entry["seconds"]), int)
        self.assertGreaterEqual(entry["seconds"], 0)
        text = self.handoff()
        self.assertEqual(entry["result"], f"written: memory, {len(text.splitlines())} lines, "
                                          f"{len(text)} characters")
        self.assertFalse(self.paths.started.exists(), "used up")

    def test_context_creates_nothing_in_a_new_project(self):
        self.assertEqual(self.cli("context").returncode, OK)
        self.assertFalse((self.project / ".baton").exists())
        self.write()
        self.assertNotIn("seconds", self.writes()[-1], "nobody saw it begin")

    def test_an_old_start_gives_no_duration(self):
        for ago in ({"minutes": 31}, {"minutes": -5}):
            with self.subTest(ago=ago):
                self.started(**ago)
                self.write()
                self.assertNotIn("seconds", self.writes()[-1])
                self.assertFalse(self.paths.started.exists())

    def test_a_corrupt_start_gives_no_duration(self):
        for junk in (b"", b"{", b"[]", b'{"ts": 7}', b"\xff\xfe"):
            with self.subTest(junk=junk):
                self.paths.ensure_local()
                self.paths.started.write_bytes(junk)
                self.write()
                self.assertNotIn("seconds", self.writes()[-1])

    def test_a_rejected_write_does_not_stop_the_clock(self):
        self.write()
        self.started(minutes=2)
        self.write("## Traps\nno state here\n", INVALID)
        self.write("## State\n" + "filler line\n" * 200, OVER_BUDGET)
        self.assertEqual(len(self.writes()), 1, "a rejection is not a write")
        self.write()
        self.assertGreaterEqual(self.writes()[-1]["seconds"], 120)

    def test_a_second_context_starts_the_clock_again(self):
        self.write()
        self.started(minutes=10)
        self.cli("context")
        self.write()
        self.assertLess(self.writes()[-1]["seconds"], 60)

    def test_the_clock_and_the_log_are_the_target_project_s(self):
        sub = self.storage.Paths(self.project / "sub")
        sub.root.mkdir()
        self.write(self.BODY, OK, "--project", "sub")
        self.cli("context", "--project", "sub")
        self.assertTrue(sub.started.exists())
        self.write(self.BODY, OK, "--project", "sub")
        self.assertIn("seconds", self.writes(sub)[-1])
        self.assertFalse(self.paths.log.exists())

    def test_a_log_that_cannot_be_written_does_not_fail_the_write(self):
        self.paths.log.mkdir(parents=True)
        self.paths.started.mkdir()
        self.assertEqual(self.cli("context").returncode, OK)
        self.write()
        self.assertEqual(self.cli("context").returncode, OK)
        self.assertIn("where we are", self.handoff())


class TestShow(Base):
    def test_no_handoff_is_stated_without_failing(self):
        p = self.cli("show")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("no handoff yet", p.stdout)

    def test_summarises_mode_size_and_freshness(self):
        d = self.project / ".baton"
        d.mkdir(parents=True)
        (d / "HANDOFF.md").write_text(
            "---\nbaton: 1\nmode: continue\ndate: 2020-01-01T00:00:00Z\n"
            "branch: main\ncommit: abc1234\n---\n\n## State\nx\n", encoding="utf-8")
        p = self.cli("show")
        self.assertIn("continue mode", p.stdout)
        self.assertIn("lines", p.stdout)
        self.assertIn("Freshness", p.stdout)


class TestDoctor(Base):
    def test_a_project_not_enabled_is_explained_and_exits_zero(self):
        p = self.cli("doctor")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("does not use baton yet", p.stdout)
        self.assertIn("NOT a failure", p.stdout)

    def test_checks_hooks_python_git_and_language(self):
        p = self.cli("doctor")
        for expected in ("hooks.json valid", "python3", "git", "language"):
            self.assertIn(expected, p.stdout)

    def test_an_enabled_project_with_no_trace_blames_the_restart(self):
        d = self.project / ".baton"; d.mkdir(parents=True)
        (d / "HANDOFF.md").write_text("---\nbaton: 1\n---\n", encoding="utf-8")
        p = self.cli("doctor")
        self.assertIn("NO trace at all", p.stdout)
        self.assertIn("without restarting Claude Code", p.stdout)

    def test_a_recent_trace_blames_nobody(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import storage
        d = self.project / ".baton"; d.mkdir(parents=True)
        (d / "HANDOFF.md").write_text("---\nbaton: 1\n---\n", encoding="utf-8")
        storage.log_event(storage.Paths(self.project), event="session-start", result="ok")
        p = self.cli("doctor")
        self.assertIn("Last hook run:", p.stdout)
        self.assertNotIn("NO trace at all", p.stdout)

    def test_doctor_does_not_take_a_write_for_a_hook(self):
        for _ in range(2):
            self.assertEqual(self.cli("write", "--mode", "memory", "--draft", "-",
                                      stdin="## State\nx\n").returncode, OK)
        self.assertIn("NO trace at all", self.cli("doctor").stdout)

    def test_a_write_does_not_make_an_old_hook_run_recent(self):
        self.assertEqual(self.cli("write", "--mode", "memory", "--draft", "-",
                                  stdin="## State\nx\n").returncode, OK)
        log = self.project / ".baton" / "local" / "log.jsonl"
        log.write_text('{"ts": "2026-09-03T10:00:00Z", "event": "stop", "result": "silent"}\n'
                       + log.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertIn("has not fired since 2026-09-03T10:00:00Z", self.cli("doctor").stdout)


class TestDoctorContextWindow(Base):
    """"Why did it not warn me at 80%?" has to have an answer one command away."""

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(REPO_ROOT))
        from lib import storage
        self.storage = storage
        d = self.project / ".baton"; d.mkdir(parents=True)
        (d / "HANDOFF.md").write_text("---\nbaton: 1\n---\n", encoding="utf-8")

    def remember(self, last):
        self.storage.save_window(self.storage.Paths(self.project), {"last": last})

    def test_it_shows_the_last_reading_and_where_the_size_came_from(self):
        self.remember({"percent": 23, "tokens": 231_000, "budget": 1_000_000,
                       "model": "claude-opus-5-5[1m]", "source": "model"})
        p = self.cli("doctor")
        self.assertEqual(p.returncode, OK, p.stderr)
        for expected in ("23%", "231,000", "1,000,000", "claude-opus-5-5[1m]", "model"):
            self.assertIn(expected, p.stdout)

    def test_before_the_first_turn_it_says_so(self):
        p = self.cli("doctor")
        self.assertIn("not measured yet", p.stdout)

    def test_a_garbage_reading_is_not_measured_yet(self):
        self.remember({"percent": "lots", "tokens": None, "budget": "x"})
        p = self.cli("doctor")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("not measured yet", p.stdout)

    def test_switched_off_it_says_so(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "baton.json").write_text(
            '{"context_window": {"enabled": false}}', encoding="utf-8")
        p = self.cli("doctor")
        self.assertIn("switched off", p.stdout)


class TestPanel(Base):
    """`panel --json`: everything the mod draws, parsed here and only here.

    The mod calls it every turn, so it never asks and never fails loudly: any
    situation it can describe comes back as JSON with exit code 0."""

    BODY = ("## Estado\nMigración a medias.\n\n"
            "## Decisiones y su porqué\n- usar X -- porque Y\n\n"
            "## Bloqueos\n1. ¿seguimos con A o con B?\n2. falta la clave de **staging**\n\n"
            "## Siguiente paso\nterminar pay.ts:40\n\n"
            "## Trampas\n- no tocar el seed\n")

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(REPO_ROOT))
        import json
        from lib import document, storage
        self.json, self.document, self.storage = json, document, storage

    def spanish(self, where=None):
        claude = (where or self.project) / ".claude"
        claude.mkdir(parents=True, exist_ok=True)
        (claude / "baton.json").write_text('{"language": "es"}', encoding="utf-8")

    def write(self, body=None, mode="memory"):
        self.draft(body or self.BODY)
        p = self.cli("write", "--mode", mode)
        self.assertEqual(p.returncode, OK, p.stderr)
        return self.handoff()

    def panel(self, *args, session="s1"):
        extra = ("--session", session) if session is not None else ()
        p = self.cli("panel", "--json", *extra, *args)
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertEqual(p.stderr, "", "the mod calls this every turn: nothing on stderr")
        return self.json.loads(p.stdout)

    def note_compaction(self, session, text):
        paths = self.storage.Paths(self.project)
        self.storage.note_compact_request(paths, session)
        context = "Contexto" if "\n## Contexto\n" in text else "Context"
        self.storage.mark_compact_written(
            paths, session, self.document.fingerprint(text, context))

    def sub(self, rel):
        d = self.project / rel
        local = d / ".baton"
        local.mkdir(parents=True)
        (local / "HANDOFF.md").write_text(
            "---\nbaton: 1\nmode: continue\ndate: 2026-09-03T10:00:00-05:00\n"
            "branch: main\ncommit: abc1234\n---\n\n## State\nx\n", encoding="utf-8")

    # -- states ----------------------------------------------------------------
    def test_normal_carries_the_whole_handoff_in_panel_order(self):
        self.init_git()
        self.spanish()
        self.write()
        out = self.panel()
        self.assertEqual(out["version"], 1)
        self.assertEqual(out["language"], "es")
        self.assertEqual(out["state"], "normal")
        self.assertIsNone(out["error"])
        self.assertIsNone(out["threshold"])
        self.assertEqual(out["project"]["path"], str(self.project))
        self.assertEqual(out["project"]["name"], self.project.name)
        h = out["handoff"]
        self.assertEqual(h["mode"], "memory")
        self.assertEqual(h["written_by"], "manual")
        self.assertFalse(h["stale"])
        self.assertTrue(h["date"])
        self.assertEqual(h["age"], "recién")
        self.assertEqual(h["lines"], len(self.handoff().rstrip("\n").split("\n")))
        self.assertEqual([s["slug"] for s in h["sections"]],
                         ["blockers", "next", "state", "decisions", "traps"])
        self.assertEqual([s["urgent"] for s in h["sections"]],
                         [True, False, False, False, False])
        blockers = h["sections"][0]
        self.assertEqual(blockers["label"], "Bloqueos")
        self.assertEqual(blockers["items"],
                         ["1. ¿seguimos con A o con B?", "2. falta la clave de staging"])
        self.assertEqual(h["sections"][1]["items"], ["• terminar pay.ts:40"])
        self.assertNotIn("Contexto", [s["label"] for s in h["sections"]],
                         "the git section is baton's, not the work")

    def test_items_are_not_trimmed(self):
        self.init_git()
        long_line = "palabra " * 60
        self.spanish()
        self.write("## Estado\n" + long_line + "\n")
        items = self.panel()["handoff"]["sections"][0]["items"]
        self.assertEqual(items, ["• " + long_line.strip()], "the mod trims, not Python")

    def test_ready_after_this_sessions_compaction_wrote_the_current_handoff(self):
        self.init_git()
        self.spanish()
        text = self.write()
        self.note_compaction("s1", text)
        out = self.panel()
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["handoff"]["written_by"], "compaction")

    def test_another_sessions_compaction_is_not_ready_but_still_wrote_it(self):
        self.init_git()
        self.spanish()
        text = self.write()
        self.note_compaction("other-session", text)
        out = self.panel(session="s1")
        self.assertNotEqual(out["state"], "ready")
        self.assertEqual(out["handoff"]["written_by"], "compaction")

    def test_a_handoff_rewritten_by_hand_after_the_compaction_is_not_ready(self):
        self.init_git()
        self.spanish()
        self.note_compaction("s1", self.write())
        self.write("## Estado\notra cosa\n")
        out = self.panel()
        self.assertEqual(out["state"], "normal")
        self.assertEqual(out["handoff"]["written_by"], "manual")

    def test_without_a_session_nothing_is_ready_and_no_threshold_shows(self):
        self.init_git()
        text = self.write("## State\nx\n")
        self.note_compaction("", text)
        out = self.panel(session=None)
        self.assertEqual(out["state"], "normal")
        self.assertIsNone(out["threshold"])

    def test_threshold_when_this_session_crossed_one(self):
        self.init_git()
        self.write("## State\nx\n")
        self.storage.save_window(self.storage.Paths(self.project), {
            "session": "s1", "fired": [65, 80], "last": {"percent": 82}})
        out = self.panel()
        self.assertEqual(out["state"], "threshold")
        self.assertEqual(out["threshold"], {"percent": 82, "tier": 80})

    def test_another_sessions_threshold_does_not_count(self):
        self.init_git()
        self.write("## State\nx\n")
        self.storage.save_window(self.storage.Paths(self.project), {
            "session": "old", "fired": [65], "last": {"percent": 70}})
        out = self.panel()
        self.assertEqual(out["state"], "normal")
        self.assertIsNone(out["threshold"])

    def test_none_without_a_handoff(self):
        out = self.panel()
        self.assertEqual(out["state"], "none")
        self.assertIsNone(out["handoff"])
        self.assertEqual(out["project"]["path"], str(self.project))
        self.assertEqual(out["others"], [])
        self.assertEqual(out["language"], "en")

    @unittest.skipIf(getattr(__import__("os"), "geteuid", lambda: 1)() == 0,
                     "root reads anything")
    def test_an_unreadable_handoff_is_an_error_state_with_exit_zero(self):
        import os
        self.init_git()
        self.write("## State\nx\n")
        doc = self.project / ".baton" / "HANDOFF.md"
        os.chmod(doc, 0)
        self.addCleanup(os.chmod, doc, 0o644)
        out = self.panel()
        self.assertEqual(out["state"], "error")
        self.assertIsNone(out["handoff"])
        self.assertIn(str(doc), out["error"])

    def test_stale_when_the_code_moved_since(self):
        self.init_git()
        self.write("## State\nx\n")
        self.git("checkout", "-q", "-b", "other")
        self.assertTrue(self.panel()["handoff"]["stale"])

    # -- where -----------------------------------------------------------------
    def test_an_ambiguous_root_shows_no_project_and_lists_the_others(self):
        self.init_git()
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        out = self.panel()
        self.assertIsNone(out["project"])
        self.assertEqual(out["state"], "none")
        self.assertIsNone(out["handoff"])
        self.assertEqual([o["name"] for o in out["others"]], ["instrumentos", "radar"])
        self.assertEqual(out["others"][0]["mode"], "continue")
        self.assertTrue(out["others"][0]["age"].endswith("ago"))

    def test_a_root_with_its_own_handoff_shows_it_like_the_receipt(self):
        """Ruling 11: the panel is the receipt, and the receipt shows the root's
        handoff even when the root also holds projects."""
        self.init_git()
        self.write("## State\nroot work\n")
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        out = self.panel()
        self.assertEqual(out["project"], {"name": self.project.name, "path": str(self.project)})
        self.assertEqual(out["state"], "normal")
        self.assertEqual(out["handoff"]["sections"][0]["items"], ["• root work"])
        self.assertEqual([o["name"] for o in out["others"]], ["instrumentos", "radar"])

    def test_others_carry_their_path_and_it_opens_the_right_one(self):
        """Ruling 12: two folders with the same name are told apart by `rel`."""
        self.init_git()
        self.sub("a/radar")
        self.sub("b/radar")
        (self.project / "b" / "radar" / ".baton" / "HANDOFF.md").write_text(
            "---\nbaton: 1\nmode: memory\ndate: 2026-09-03T10:00:00-05:00\n"
            "branch: main\ncommit: abc1234\n---\n\n## State\nthe b one\n", encoding="utf-8")
        out = self.panel()
        self.assertEqual([(o["name"], o["rel"]) for o in out["others"]],
                         [("radar", "a/radar"), ("radar", "b/radar")])
        opened = self.panel("--project", "b/radar")
        self.assertEqual(opened["project"]["path"], str(self.project / "b" / "radar"))
        self.assertEqual(opened["handoff"]["sections"][0]["items"], ["• the b one"])
        self.assertEqual([o["rel"] for o in opened["others"]], ["a/radar"])

    def test_a_named_project_is_shown_and_the_rest_are_others(self):
        self.init_git()
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        out = self.panel("--project", "radar")
        self.assertEqual(out["project"]["name"], "radar")
        self.assertEqual(out["state"], "normal")
        self.assertEqual([o["name"] for o in out["others"]], ["instrumentos"])

    def test_an_unknown_project_name_is_no_project_not_a_failure(self):
        self.init_git()
        self.sub("proyectos/radar")
        out = self.panel("--project", "nope")
        self.assertIsNone(out["project"])
        self.assertEqual(out["state"], "none")

    # -- untrusted input and failures -----------------------------------------
    def test_an_unknown_language_reports_the_english_it_fell_back_to(self):
        claude = self.project / ".claude"; claude.mkdir()
        (claude / "baton.json").write_text('{"language": "klingon"}', encoding="utf-8")
        out = self.panel()
        self.assertEqual(out["language"], "en")
        self.assertEqual(out["strings"]["action_write"], "Write handoff")

    def test_terminal_escapes_in_the_document_do_not_reach_the_mod(self):
        d = self.project / ".baton"; d.mkdir(parents=True)
        (d / "HANDOFF.md").write_text(
            "---\nbaton: 1\nmode: memory\ndate: 2026-01-01\x1b[2J\nbranch: main\n"
            "commit: abc1234\n---\n\n## State\nx\x1b]0;pwned\x07y\n", encoding="utf-8")
        out = self.panel()
        self.assertEqual(out["handoff"]["date"], "2026-01-01[2J")
        self.assertEqual(out["handoff"]["sections"][0]["items"], ["• x]0;pwnedy"])

    def test_an_unexpected_failure_is_still_json_and_exit_zero(self):
        import contextlib
        import importlib.util
        import io
        spec = importlib.util.spec_from_file_location(
            "baton_cli_under_test", REPO_ROOT / "scripts" / "baton.py")
        cli = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cli   # @dataclass looks its module up there
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(cli)

        def broken(args):
            raise RuntimeError("boom")
        cli._panel = broken
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(["panel", "--json", "--cwd", str(self.project)])
        self.assertEqual(code, OK)
        out = self.json.loads(buf.getvalue())
        self.assertEqual(out["state"], "error")
        self.assertIsNone(out["project"])
        self.assertIn("RuntimeError: boom", out["error"])
        self.assertIn("action_write", out["strings"])

    def test_a_stdout_that_cannot_encode_unicode_still_gets_json(self):
        """A cp1252 pipe or PYTHONIOENCODING=ascii must not cost the JSON."""
        import os
        import subprocess
        self.spanish()
        self.write()
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        p = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), "panel", "--json",
             "--session", "s1", "--cwd", str(self.project)],
            capture_output=True, env=env, timeout=60)
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertEqual(p.stderr, b"")
        out = self.json.loads(p.stdout.decode("ascii"))
        self.assertIn("✓", out["strings"]["status_ready"])
        self.assertIn("⚠", out["strings"]["band_error"])
        self.assertEqual(out["handoff"]["sections"][0]["label"], "Bloqueos")

    def test_a_folder_name_with_terminal_escapes_is_drawn_clean_and_still_opens(self):
        """Ruling 13: `rel` is the handle, raw; `where` is what the mod draws."""
        self.init_git()
        evil = "proyectos/\x1b]0;x\x07radar"
        self.sub(evil)
        self.sub("proyectos/otro")
        out = self.panel()
        mine = next(o for o in out["others"] if o["rel"] == evil)
        self.assertNotIn("\x1b", mine["where"])
        self.assertNotIn("\x07", mine["where"])
        self.assertEqual(mine["where"], "proyectos/]0;xradar")
        self.assertNotIn("\x1b", mine["name"])
        opened = self.panel("--project", mine["rel"])
        self.assertEqual(opened["project"]["path"], str(self.project / evil))

    def test_the_fallback_error_is_cleaned_too(self):
        import contextlib
        import importlib.util
        import io
        spec = importlib.util.spec_from_file_location(
            "baton_cli_escape", REPO_ROOT / "scripts" / "baton.py")
        cli = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cli
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(cli)

        def broken(args):
            raise RuntimeError("boom\x1b[2J")
        cli._panel = broken
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["panel", "--json", "--cwd", str(self.project)])
        out = self.json.loads(buf.getvalue())
        self.assertIn("RuntimeError: boom[2J", out["error"])
        self.assertNotIn("\x1b", out["error"])

    # -- precedence and where the pieces come from ------------------------------
    def window(self, session="s1", fired=(65,), percent=70, announced=None):
        state = {"session": session, "fired": list(fired), "last": {"percent": percent}}
        if announced is not None:
            state["announced"] = {str(max(fired)): self.ago(announced)}
        self.storage.save_window(self.storage.Paths(self.project), state)

    @staticmethod
    def ago(minutes):
        from datetime import datetime, timedelta, timezone
        return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")

    def backdate_compaction(self, minutes):
        """The compaction happened `minutes` ago: what a real session sees when
        it crosses a threshold later on."""
        paths = self.storage.Paths(self.project)
        data = self.json.loads(paths.compact_request.read_text(encoding="utf-8"))
        for note in data.get("sessions", {"_": data}).values():
            note["requested_at"] = note["written_at"] = self.ago(minutes)
        paths.compact_request.write_text(self.json.dumps(data), encoding="utf-8")

    def write_dated(self, minutes, body="## State\nx\n"):
        """A handoff dated `minutes` ago, the way a past `write` left it."""
        when = self.ago(minutes)
        doc = self.project / ".baton" / "HANDOFF.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text(f"---\nbaton: 1\nmode: memory\ndate: {when}\n---\n\n{body}",
                       encoding="utf-8")

    def test_a_threshold_announced_after_the_compaction_wins_over_ready(self):
        self.init_git()
        self.note_compaction("s1", self.write("## State\nx\n"))
        self.backdate_compaction(20)
        self.window(announced=1)
        out = self.panel()
        self.assertEqual(out["state"], "threshold")
        self.assertEqual(out["threshold"], {"percent": 70, "tier": 65})

    def test_a_compaction_after_the_threshold_is_ready(self):
        self.init_git()
        self.window(announced=20)
        self.note_compaction("s1", self.write("## State\nx\n"))
        out = self.panel()
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["threshold"], {"percent": 70, "tier": 65})

    def test_a_handoff_written_after_the_threshold_is_normal(self):
        # The band asked for it and the person wrote it: it stops asking.
        self.init_git()
        self.window(announced=20)
        self.write("## State\nx\n")
        out = self.panel()
        self.assertEqual(out["state"], "normal")
        self.assertEqual(out["threshold"], {"percent": 70, "tier": 65},
                         "the crossing is still reported; the state says what is newer")

    def test_a_threshold_announced_after_the_handoff_wins(self):
        self.init_git()
        self.write_dated(30)
        self.window(announced=5)
        self.assertEqual(self.panel()["state"], "threshold")

    def test_the_latest_tier_announced_is_what_counts(self):
        self.init_git()
        self.write_dated(30)
        self.storage.save_window(self.storage.Paths(self.project), {
            "session": "s1", "fired": [65, 85], "last": {"percent": 88},
            "announced": {"65": self.ago(60), "85": self.ago(5)}})
        self.assertEqual(self.panel()["state"], "threshold")

    def test_an_old_window_record_without_stamps_keeps_ready_first(self):
        # Records written before 0.6.0 carry no time: today's order stands.
        self.init_git()
        self.note_compaction("s1", self.write("## State\nx\n"))
        self.window()
        out = self.panel()
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["threshold"], {"percent": 70, "tier": 65})

    def test_an_old_window_record_without_stamps_keeps_the_threshold_over_normal(self):
        self.init_git()
        self.write("## State\nx\n")
        self.window()
        self.assertEqual(self.panel()["state"], "threshold")

    def test_a_handoff_without_a_readable_date_keeps_todays_order(self):
        self.init_git()
        doc = self.project / ".baton" / "HANDOFF.md"
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text("---\nbaton: 1\nmode: memory\ndate: ayer\n---\n\n## State\nx\n",
                       encoding="utf-8")
        self.window(announced=60)
        self.assertEqual(self.panel()["state"], "threshold")

    def test_garbage_stamps_read_as_no_stamp(self):
        self.init_git()
        self.write("## State\nx\n")
        for garbage in ({"65": 5}, {"65": "ayer"}, ["65"], "x", {"zz": self.ago(1)}):
            with self.subTest(garbage=garbage):
                self.storage.save_window(self.storage.Paths(self.project), {
                    "session": "s1", "fired": [65], "last": {"percent": 70},
                    "announced": garbage})
                self.assertEqual(self.panel()["state"], "threshold")

    @unittest.skipIf(getattr(__import__("os"), "geteuid", lambda: 1)() == 0,
                     "root reads anything")
    def test_a_threshold_wins_over_an_unreadable_handoff_and_keeps_the_error(self):
        import os
        self.init_git()
        self.write("## State\nx\n")
        doc = self.project / ".baton" / "HANDOFF.md"
        os.chmod(doc, 0)
        self.addCleanup(os.chmod, doc, 0o644)
        self.window()
        out = self.panel()
        self.assertEqual(out["state"], "threshold")
        self.assertIn(str(doc), out["error"])
        self.assertIsNone(out["handoff"])

    def test_with_an_active_project_the_threshold_is_read_at_the_session_root(self):
        sys.path.insert(0, str(REPO_ROOT))
        from lib import projects
        self.init_git()
        self.sub("proyectos/radar")
        self.sub("proyectos/otro")
        found = projects.discover(self.project)
        projects.set_active(self.project, next(p for p in found.projects if p.name == "radar"))
        self.window()
        out = self.panel()
        self.assertEqual(out["project"]["name"], "radar")
        self.assertEqual(out["state"], "threshold")
        self.assertFalse((self.project / "proyectos" / "radar" / ".baton" / "local"
                          / "window.json").exists())

    def test_a_sub_project_speaks_its_own_language(self):
        self.init_git()
        self.sub("proyectos/radar")
        sub = self.project / "proyectos" / "radar"
        self.spanish(sub)
        (sub / ".baton" / "HANDOFF.md").write_text(
            "---\nbaton: 1\nmode: memory\ndate: 2026-09-03T10:00:00-05:00\n"
            "branch: main\ncommit: abc1234\n---\n\n## Estado\nx\n\n## Blockers\ny\n",
            encoding="utf-8")
        out = self.panel("--project", "radar")
        self.assertEqual(out["language"], "es")
        self.assertEqual(out["handoff"]["sections"][0],
                         {"slug": "blockers", "label": "Bloqueos", "items": ["• y"],
                          "urgent": True})
        self.assertEqual(out["strings"]["action_write"], "Escribir traspaso")

    # -- strings ---------------------------------------------------------------
    def test_strings_carry_the_band_and_panel_texts_in_the_configured_language(self):
        self.init_git()
        self.spanish()
        self.write()
        s = self.panel()["strings"]
        self.assertTrue(all(isinstance(v, str) for v in s.values()))
        self.assertEqual(s["action_new_session"], "Sesión nueva")
        self.assertEqual(s["action_write"], "Escribir traspaso")
        self.assertIn("✓ traspaso listo", s["band_ready"])
        self.assertIn("sin traspaso en este proyecto", s["band_none"])
        self.assertIn("Aún no hay traspaso en este proyecto", s["empty_title"])


if __name__ == "__main__":
    unittest.main()
