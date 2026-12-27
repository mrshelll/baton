"""Validating the model's draft and composing the final file."""
import sys
import unittest

from tests.helpers import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT))
from lib import document, output  # noqa: E402

S = output.load_strings("en")


class TestValidate(unittest.TestCase):
    def validate(self, body, mode="memory"):
        return document.validate_draft(body, mode=mode, strings=S)

    def test_state_alone_is_valid(self):
        self.assertTrue(self.validate("## State\nsomething concrete\n").valid)

    def test_missing_state(self):
        p = self.validate("## Traps\nwatch out for X\n")
        self.assertFalse(p.valid)
        self.assertTrue(any("State" in e for e in p.errors), p.errors)

    def test_unknown_section_lists_the_valid_ones(self):
        p = self.validate("## State\nx\n## Loose notes\ny\n")
        self.assertFalse(p.valid)
        joined = " ".join(p.errors)
        self.assertIn("Loose notes", joined)
        self.assertIn("Traps", joined)

    def test_an_optional_filler_section_is_dropped_in_every_shape(self):
        # The empty one is filler too.
        for junk in ("none", "N/A", "-", "—", "nothing", "TBD", "not applicable", ""):
            with self.subTest(junk=junk):
                p = self.validate(f"## State\nx\n## Blockers\n{junk}\n## Traps\ny\n")
                self.assertTrue(p.valid, p.errors)
                self.assertEqual(p.body, "## State\nx\n\n## Traps\ny\n")
                self.assertNotIn("blockers", p.sections)

    def test_a_filler_state_is_still_rejected(self):
        for body in ("## State\nnone\n", "## State\n\n## Traps\ny\n", "## Blockers\nnone\n"):
            with self.subTest(body=body):
                p = self.validate(body)
                self.assertFalse(p.valid)
                self.assertEqual(len(p.errors), 1, p.errors)
                self.assertIn("State", p.errors[0])

    def test_a_repeated_section_is_joined_in_order(self):
        p = self.validate("## Traps\none\n## State\nx\n## traps\nnone\n## TRAPS\n\n## Traps\ntwo\n")
        self.assertTrue(p.valid, p.errors)
        self.assertEqual(p.body, "## State\nx\n\n## Traps\none\n\ntwo\n")
        self.assertEqual(p.sections["traps"], ("Traps", "one\n\ntwo"))

    def test_a_repeated_state_counts_when_one_of_them_says_something(self):
        for body in ("## State\nx\n## State\nnone\n", "## State\nnone\n## State\nx\n"):
            with self.subTest(body=body):
                self.assertEqual(self.validate(body).body, "## State\nx\n")

    def test_a_repeated_unknown_section_is_one_error(self):
        p = self.validate("## State\nx\n## Loose notes\ny\n## Loose notes\nz\n")
        self.assertEqual(len(p.errors), 1, p.errors)

    def test_filler_does_not_excuse_an_unknown_section(self):
        self.assertFalse(self.validate("## State\nx\n## Loose notes\nnone\n").valid)

    def test_continue_with_next_step_is_valid(self):
        self.assertTrue(self.validate(
            "## State\nx\n## Next step\ndo Y in z.py:10\n", mode="continue").valid)

    def test_memory_may_carry_next_step(self):
        # Allowed on purpose: the danger is neutralised in the injected text,
        # not by rejecting useful information.
        self.assertTrue(self.validate("## State\nx\n## Next step\nsomeday Y\n").valid)

    def test_labels_with_different_case_or_accents_are_accepted(self):
        self.assertTrue(self.validate("## state\nx\n## Decisions and why\nA because B\n").valid)

    def test_loose_text_before_the_first_section_is_rejected(self):
        self.assertFalse(self.validate("this is loose\n## State\nx\n").valid)

    def test_empty_draft_is_rejected(self):
        self.assertFalse(self.validate("").valid)

    def test_the_models_frontmatter_is_ignored(self):
        p = self.validate("---\nmode: continue\n---\n## State\nx\n")
        self.assertTrue(p.valid, p.errors)
        self.assertNotIn("mode:", p.body)


class TestNamesAFile(unittest.TestCase):
    """What makes a next step concrete enough to start on without asking."""

    def check(self, expected, *texts):
        for text in texts:
            with self.subTest(text=text):
                self.assertIs(document.names_a_file(text), expected)

    def test_a_name_with_an_extension_or_a_line(self):
        self.check(True, "do Y in a.py:1", "edit `src/pay.ts`", "fix Makefile:12",
                   "fix pay.py.", "(see lib/a.py)", "**pay.py**", "[pay](src/pay.ts#L12)",
                   "types/index.d.ts", "src\\pay.ts", "`Agentes IA/año.md`", "pay.py:3-9",
                   "docs/v0.6.4.md", "v2.py")

    def test_nothing_that_names_a_file(self):
        self.check(False, "publish v0.6.4", "ask Miguel", "", "run it 1.5 times",
                   "edit src/pay", "the `lib/` folder", "wait...then ask", "Makefile: 12 lines")

    def test_version_numbers_are_not_files(self):
        self.check(False, "0.6.4", "`v0.6.4`", "v0.6:3", "2.x", "Python3.x", "1.0.rc1",
                   "1.0.0-beta.2", "opus 5.6", "`1.5`", "1.5s", "release/v0.6.4")

    def test_abbreviations_are_not_files(self):
        self.check(False, "a store, e.g. Redis", "i.e. ask", "p. ej. preguntar", "p.ej. esto",
                   "at 9 a.m.", "a.k.a. baton", "U.S.A")

    def test_times_and_digests_are_not_lines(self):
        self.check(False, "at 10:30", "2026-12-26T10:30:05", "127.0.0.1:8080", "sha256:9f8e")

    def test_a_weak_stem_needs_something_else_to_be_a_file(self):
        self.check(False, "a.c", ".gitignore")
        self.check(True, "a.c:3", "`a.c`", "src/a.c", "`.gitignore`", "~/.zshrc")


class TestCitedPaths(unittest.TestCase):
    """What the delivery looks for on disk: a wrong hit is a false alarm there,
    so only what is plainly a path counts."""

    def test_cited_paths(self):
        body = ("`src/pay.ts:214` `lib/a.py` `lib/a.py:3-9` `~/x/y.md` "
                "`/clear` `origin/main` `src/*.ts` `https://a.co/b.html` `foo.bar()` lib/loose.py")
        self.assertEqual(document.cited_paths(body), ["src/pay.ts", "lib/a.py", "~/x/y.md"])

    def test_what_looks_like_a_path_and_is_not(self):
        for text in ("`release/v0.6.4`", "`node/2.x`", "`src/`", "`src/lib`", "`config/.env`",
                     "`<project>/a.py`", "`$HOME/a.py`", "`${ROOT}/a.py`", "`src/{a,b}.ts`",
                     "`app/[id]/page.tsx`", "`cat lib/a.py`", "`lib/a.foo()`", "`@/ui/Button.tsx`",
                     "`HEAD~1:lib/a.py`", "`.../a.py`", "`a.py`", "", "`", "``", "`/`"):
            with self.subTest(text=text):
                self.assertEqual(document.cited_paths(text), [])

    def test_what_is_a_path(self):
        for text, path in (("`docs/año.md`", "docs/año.md"), ("``lib/a.py``", "lib/a.py"),
                           ("`./lib/a.py`", "./lib/a.py"), ("`../b/a.py:3,7`", "../b/a.py"),
                           ("`/etc/a.conf`", "/etc/a.conf"), ("`docs/v0.6.4.md`", "docs/v0.6.4.md"),
                           ("`.github/workflows/ci.yml`", ".github/workflows/ci.yml"),
                           ("`app/(auth)/page.tsx`", "app/(auth)/page.tsx")):
            with self.subTest(text=text):
                self.assertEqual(document.cited_paths(text), [path])

    def test_the_backticks_pair_up_within_a_line(self):
        # The comma between two quotes is not a quote, and one left open spoils
        # its own line alone.
        self.assertEqual(document.cited_paths("`git diff`,`lib/a.py`\nan open `one\n`lib/b.py`\n"),
                         ["lib/a.py", "lib/b.py"])

    def test_a_name_too_long_to_be_one_is_left_out(self):
        self.assertEqual(document.cited_paths("`" + "a/" * 2000 + "b.py`"), [])


class TestCompose(unittest.TestCase):
    def compose(self, body="## State\nx\n", mode="memory", **kw):
        base = dict(body=body, mode=mode, date="2026-09-03T10:00:00-05:00",
                    branch="main", commit="abc1234",
                    context="- branch `main`, working tree clean", strings=S)
        base.update(kw)
        return document.compose(**base)

    def test_frontmatter_has_the_five_keys_in_order(self):
        header = self.compose().split("---")[1].strip().split("\n")
        self.assertEqual([l.split(":")[0] for l in header],
                         ["baton", "mode", "date", "branch", "commit"])

    def test_what_is_composed_reads_back(self):
        text = self.compose(mode="continue", body="## State\nx\n## Next step\ny\n")
        self.assertEqual(document.read_mode(text), "continue")
        self.assertEqual(document.read_version(text), document.VERSION)
        self.assertEqual(document.read_fields(text)["commit"], "abc1234")

    def test_carries_the_rewrite_warning(self):
        self.assertIn("REWRITTEN IN FULL", self.compose())

    def test_includes_the_git_context(self):
        self.assertIn("## Context", self.compose())
        self.assertIn("working tree clean", self.compose())

    def test_without_git_the_fields_say_so(self):
        self.assertEqual(document.read_fields(
            self.compose(branch="no-git", commit="no-git"))["branch"], "no-git")

    def test_extract_body_returns_what_the_model_wrote(self):
        text = self.compose(body="## State\nmy state\n")
        self.assertIn("my state", document.extract_body(text))
        self.assertNotIn("## Context", document.extract_body(text))

    def test_read_sections_joins_a_repeated_label(self):
        text = self.compose(body="## State\none\n## Traps\ny\n## Blockers\n\n## state\ntwo\n")
        self.assertEqual(document.read_sections(text),
                         {"State": "one\n\ntwo", "Traps": "y", "Blockers": ""})

    def test_the_fingerprint_ignores_the_git_context(self):
        # Two handoffs with the same body and different git are the SAME
        # handoff: otherwise every commit would make it look like news.
        a = self.compose(context="- branch `main`, working tree clean")
        b = self.compose(context="- branch `other`, 9 uncommitted: x")
        self.assertEqual(document.fingerprint(a), document.fingerprint(b))

    def test_the_fingerprint_changes_with_the_body(self):
        self.assertNotEqual(document.fingerprint(self.compose(body="## State\none\n")),
                            document.fingerprint(self.compose(body="## State\ntwo\n")))


class TestSpanishStrings(unittest.TestCase):
    """The section labels are translatable; the mode enum is not."""

    def test_spanish_labels_validate(self):
        es = output.load_strings("es")
        p = document.validate_draft("## Estado\nalgo\n## Trampas\nojo\n",
                                    mode="memory", strings=es)
        self.assertTrue(p.valid, p.errors)

    def test_the_mode_enum_stays_english_in_every_language(self):
        es = output.load_strings("es")
        text = document.compose(body="## Estado\nx\n", mode="memory",
                                date="2026-09-03T10:00:00Z", branch="main",
                                commit="abc1234", context="- rama `main`", strings=es)
        self.assertIn("mode: memory", text)
        self.assertEqual(document.read_mode(text), "memory")


class TestExtractCompactionBlock(unittest.TestCase):
    """The block the summarizer appends after its summary, and nothing else."""

    SUMMARY = "<analysis>thinking</analysis>\n<summary>Stripe was migrated.</summary>\n"

    def block(self, body="## State\nStripe migrated; refunds left.\n", mode="memory"):
        return f'<{output.COMPACTION_TAG} mode="{mode}">\n{body}</{output.COMPACTION_TAG}>'

    def extract(self, text):
        return document.extract_compaction_block(text)

    def test_a_block_at_the_end(self):
        self.assertEqual(self.extract(self.SUMMARY + self.block() + "\n\n"),
                         ("memory", "## State\nStripe migrated; refunds left."))

    def test_the_mode_of_the_attribute_comes_back(self):
        found = self.extract(self.SUMMARY + self.block(mode="continue"))
        self.assertEqual(found[0], "continue")

    def test_two_blocks_give_the_last(self):
        # The first one quoted mid-summary -- the instruction itself, say.
        quoted = self.block(body="## State\n...\n")
        text = (self.SUMMARY + f"The user was told:\n{quoted}\nand carried on.\n"
                + self.block(body="## State\nthe real one\n"))
        self.assertEqual(self.extract(text), ("memory", "## State\nthe real one"))

    def test_an_unclosed_block_is_none(self):
        text = self.SUMMARY + f'<{output.COMPACTION_TAG} mode="memory">\n## State\ncut off'
        self.assertIsNone(self.extract(text))

    def test_text_after_the_close_is_none(self):
        self.assertIsNone(self.extract(self.SUMMARY + self.block() + "\nOne more thing."))

    def test_an_unknown_mode_is_none(self):
        for mode in ("otro", "Memory", ""):
            with self.subTest(mode=mode):
                self.assertIsNone(self.extract(self.SUMMARY + self.block(mode=mode)))

    def test_a_block_without_a_mode_is_none(self):
        text = (self.SUMMARY + f"<{output.COMPACTION_TAG}>\n## State\nx\n"
                f"</{output.COMPACTION_TAG}>")
        self.assertIsNone(self.extract(text))

    def test_a_stray_close_inside_the_last_block_is_none(self):
        # The last opening tag, then a close, then loose text, then another
        # close: what sits between them is not one block.
        text = self.SUMMARY + self.block().replace(
            "refunds left.\n", f"refunds left.\n</{output.COMPACTION_TAG}>\nloose\n")
        self.assertIsNone(self.extract(text))

    def test_crlf_and_trailing_blank_lines_are_tolerated(self):
        text = (self.SUMMARY + self.block() + "\r\n  \r\n").replace("\n", "\r\n")
        self.assertEqual(self.extract(text)[0], "memory")

    def test_garbage_is_none(self):
        for garbage in (None, "", "   ", 42, f"</{output.COMPACTION_TAG}>"):
            with self.subTest(garbage=garbage):
                self.assertIsNone(self.extract(garbage))


if __name__ == "__main__":
    unittest.main()
