"""Composing and measuring a handoff outside the CLI.

The PostCompact hook writes a handoff through the same path as `baton.py write`;
these tests pin what that shared path promises: it writes only a draft that is
valid and fits, and on any other outcome the previous handoff is left alone.
"""
import os
import sys
from unittest import mock

from tests.helpers import REPO_ROOT, BaseCase

sys.path.insert(0, str(REPO_ROOT))

from lib import config, document, handoff, output, storage  # noqa: E402

S = output.load_strings("en")


class TestHandoff(BaseCase):
    def setUp(self):
        super().setUp()
        self.init_git()
        self.cfg = config.load(self.project, global_path=self.project / "no-global.json")
        self.paths = storage.Paths(self.project, document_rel=self.cfg["document"])

    def build(self, body, mode="memory"):
        return handoff.build(body, mode, self.project, self.cfg, S)

    def test_a_valid_body_is_written_in_its_mode(self):
        built = self.build("## State\nMigration to PaymentIntents half done.\n")
        self.assertEqual(handoff.write_if_fits(self.paths, built, self.cfg), "written")
        doc = self.paths.document.read_text(encoding="utf-8")
        self.assertEqual(document.read_mode(doc), "memory")
        self.assertIn("mode: memory", doc)
        self.assertIn("PaymentIntents", doc)
        self.assertEqual(doc, built.final)

    def test_a_body_without_the_required_section_is_invalid_and_writes_nothing(self):
        built = self.build("## Traps\nwatch out for X\n")
        self.assertFalse(built.parsed.valid)
        self.assertEqual(handoff.write_if_fits(self.paths, built, self.cfg), "invalid")
        self.assertFalse(self.paths.document.exists())

    def test_an_oversized_body_is_over_budget_and_the_previous_survives(self):
        handoff.write_if_fits(self.paths, self.build("## State\ngood\n"), self.cfg)
        before = self.paths.document.read_text(encoding="utf-8")
        built = self.build("## State\n" + "filler line\n" * 200)
        self.assertFalse(built.verdict.fits)
        self.assertEqual(handoff.write_if_fits(self.paths, built, self.cfg), "over_budget")
        self.assertEqual(self.paths.document.read_text(encoding="utf-8"), before,
                         "the previous handoff must survive")

    def test_a_busy_lock_is_reported_not_raised(self):
        self.paths.ensure_local()
        self.paths.lock.write_text("123", encoding="utf-8")  # fresh lock: someone else
        built = self.build("## State\nx\n")
        self.assertEqual(handoff.write_if_fits(self.paths, built, self.cfg), "busy")
        self.assertFalse(self.paths.document.exists())

    def test_an_unknown_mode_is_invalid_and_writes_nothing(self):
        built = self.build("## State\nx\n", mode="nope")
        self.assertEqual(handoff.write_if_fits(self.paths, built, self.cfg), "invalid")
        self.assertFalse(self.paths.document.exists())

    def test_build_does_not_write(self):
        built = self.build("## State\nx\n")
        self.assertTrue(built.verdict.fits)
        self.assertFalse(self.paths.document.exists())
        self.assertFalse(self.paths.local.exists())

    def test_continue_needs_a_file_in_the_next_step(self):
        for tail in ("", "## Next step\nask Miguel\n", "## Next step\nTBD\n",
                     "## Traps\nwatch out for a.py:1\n",
                     "## Next step\nask Miguel\n## Traps\nb.py lies, a.py:1 does not\n"):
            with self.subTest(tail=tail):
                built = self.build("## State\nin a.py:1\n" + tail, mode="continue")
                self.assertTrue(built.parsed.valid, built.parsed.errors)
                self.assertEqual(built.mode, "memory")
                self.assertEqual(document.read_mode(built.final), "memory")

    def test_continue_with_a_file_stays(self):
        built = self.build("## State\nx\n## Next step\ndo Y in a.py:1\n", mode="continue")
        self.assertEqual(built.mode, "continue")
        self.assertEqual(document.read_mode(built.final), "continue")

    def test_a_file_on_disk_counts_whatever_its_name(self):
        home = self.project.parent
        (self.project / "bin").mkdir()
        for path in (self.project / "Makefile", self.project / "bin" / "deploy",
                     self.project / "my notes", home / "elsewhere"):
            path.write_text("x", encoding="utf-8")
        absolute = str(self.project / "bin" / "deploy")
        with mock.patch.dict(os.environ, HOME=str(home)):
            for step, mode in (("fix the `Makefile`", "continue"),
                               ("run `make`, then fix `bin/deploy`", "continue"),
                               ("read `my notes`", "continue"),
                               (f"fix `{absolute}`", "continue"),
                               ("fix `~/elsewhere`", "continue"),
                               ("fix the Makefile", "memory"),       # not cited: a word
                               ("fix `bin/gone`", "memory"),
                               ("look in `bin`", "memory"),          # a folder
                               ("look in ``", "memory"),
                               ("fix `~nobody-here/x`", "memory"),
                               ("fix `a\0b`", "memory"),
                               ("fix `~a\0b/x`", "memory"),
                               (f"fix `{'x' * 5000}`", "memory")):
                with self.subTest(step=step[:40]):
                    built = self.build(f"## State\nx\n## Next step\n{step}\n", mode="continue")
                    self.assertEqual(built.mode, mode)

    def test_a_folder_that_cannot_be_read_does_not_raise(self):
        closed = self.project / "closed"
        closed.mkdir()
        (closed / "deploy").write_text("x", encoding="utf-8")
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o755)
        built = self.build("## State\nx\n## Next step\nfix `closed/deploy`\n", mode="continue")
        self.assertEqual(built.mode, "memory")

    def test_memory_never_goes_up(self):
        built = self.build("## State\nx\n## Next step\ndo Y in a.py:1\n")
        self.assertEqual(built.mode, "memory")
        self.assertEqual(document.read_mode(built.final), "memory")
