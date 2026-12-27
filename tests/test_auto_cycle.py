"""PostCompact captures, Stop asks. The automation covering what you don't control."""
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.helpers import REPO_ROOT, BaseCase, clean_env

sys.path.insert(0, str(REPO_ROOT))
from lib import document, output, projects, storage  # noqa: E402


class Base(BaseCase):
    def enable(self, content="---\nbaton: 1\nmode: memory\n---\n## State\nx\n"):
        p = storage.Paths(self.project)
        p.document.parent.mkdir(parents=True, exist_ok=True)
        p.document.write_text(content, encoding="utf-8")
        return p

    def compact(self, summary="Conversation summary: Stripe was migrated.", trigger="auto", **extra):
        return self.run_hook("post-compact", self.payload(
            "PostCompact", trigger=trigger, compact_summary=summary, **extra))

    def stop(self, active=False, **extra):
        return self.run_hook("stop", self.payload("Stop", stop_hook_active=active, **extra))

    def pending(self):
        p = storage.Paths(self.project)
        return json.loads(p.pending.read_text(encoding="utf-8")) if p.pending.exists() else None


class TestPostCompact(Base):
    def test_does_nothing_when_not_enabled(self):
        rc, _, _ = self.compact()
        self.assertEqual(rc, 0)
        self.assertIsNone(self.pending())

    def test_saves_the_summary_and_arms_the_flag(self):
        self.enable()
        rc, _, err = self.compact("Summary: canary xylophone-7731")
        self.assertEqual(rc, 0, err)
        kept = list(storage.Paths(self.project).auto.glob("summary-*.md"))
        self.assertEqual(len(kept), 1)
        self.assertIn("xylophone-7731", kept[0].read_text(encoding="utf-8"))
        self.assertIsNotNone(self.pending())

    def test_never_touches_the_handoff(self):
        # A summary nobody wrote must not overwrite one written with judgement.
        # This is the rule that avoids the worst possible failure.
        p = self.enable("---\nbaton: 1\nmode: continue\n---\n## State\nmine\n")
        before = p.document.read_bytes()
        self.compact()
        self.assertEqual(p.document.read_bytes(), before)

    def test_keeps_only_the_last_three_summaries(self):
        self.enable()
        for i in range(5):
            self.compact(f"summary number {i}")
        self.assertLessEqual(
            len(list(storage.Paths(self.project).auto.glob("summary-*.md"))), 3)

    def test_a_payload_without_a_summary_does_not_break(self):
        self.enable()
        rc, _, err = self.run_hook("post-compact", self.payload("PostCompact", trigger="auto"))
        self.assertEqual(rc, 0, err)


class TestStop(Base):
    def test_silent_without_a_flag(self):
        self.enable()
        rc, out, _ = self.stop()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_silent_when_the_project_is_not_enabled(self):
        rc, out, _ = self.stop()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_with_a_flag_it_asks_for_the_handoff(self):
        self.enable()
        self.compact()
        rc, out, err = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.get("decision"), "block")
        self.assertIn("baton", out.get("reason", "").lower())

    def test_stop_hook_active_disables_it(self):
        # The harness's own loop guard: inside an already blocked Stop we cannot
        # block again.
        self.enable()
        self.compact()
        self.assertIsNone(self.stop(active=True)[1])

    def test_asks_only_once_per_compaction(self):
        self.enable()
        self.compact()
        self.assertEqual(self.stop()[1].get("decision"), "block")
        self.assertIsNone(self.stop()[1], "it cannot ask twice for one compaction")

    def test_another_session_is_not_told_it_was_compacted(self):
        # The summary is in the compacted session's context and in no other: a
        # new session would write a handoff out of nothing, over a good one.
        self.enable()
        self.compact()
        self.assertIsNone(self.stop(session_id="another")[1])
        self.assertEqual(self.stop()[1].get("decision"), "block", "its own still asks")

    def test_two_sessions_that_compacted_are_both_asked(self):
        # One flag for all would be the last one's, and the first would lose the
        # request for the summary only it holds.
        self.enable()
        claude = self.project / ".claude"
        claude.mkdir(exist_ok=True)
        (claude / "baton.json").write_text(json.dumps({"cooldown_minutes": 0}), encoding="utf-8")
        self.compact(session_id="first")
        self.compact(session_id="second")
        for session in ("first", "second"):
            self.assertEqual((self.stop(session_id=session)[1] or {}).get("decision"), "block", session)
            self.assertIsNone(self.stop(session_id=session)[1], "once each")

    def write_as(self, session, *args):
        where = self.project / args[-1] if args else self.project
        draft = storage.Paths(where).draft
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_text("## State\nwritten by hand\n", encoding="utf-8")
        p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "baton.py"),
                            "write", "--mode", "memory", *args],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           cwd=str(self.project), timeout=60,
                           env=dict(clean_env(), BATON_SESSION_ID=session))
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_session_that_wrote_its_handoff_is_not_asked_for_it(self):
        self.enable()
        self.compact(session_id="first")
        self.compact(session_id="second")
        self.write_as("first")
        self.assertIsNone(self.stop(session_id="first")[1])
        self.assertEqual(self.stop(session_id="second")[1].get("decision"), "block",
                         "the other one's work is in no handoff")

    def test_writing_a_project_s_handoff_answers_the_request_left_at_the_root(self):
        # With no project loaded the compaction leaves it at the root, where the
        # Stop looks, and the user may say the work was one of the projects'.
        self.enable()
        inner = storage.Paths(self.project / "a")
        (inner.root / ".git").mkdir(parents=True)
        inner.document.parent.mkdir(parents=True)
        inner.document.write_text("---\nbaton: 1\nmode: memory\n---\n## State\nx\n", encoding="utf-8")
        self.compact()
        self.assertTrue(self.pending()["armed"])
        self.write_as("test-session", "--project", "a")
        self.assertIsNone(self.stop()[1])

    def test_a_later_compaction_that_writes_withdraws_the_request(self):
        self.enable()
        self.compact()
        self.run_hook_text("pre-compact", self.payload("PreCompact", trigger="auto"))
        self.compact(BlockCase.summary("## State\nfrom the block\n"))
        self.assertIn("from the block", storage.Paths(self.project).document.read_text(encoding="utf-8"))
        self.assertIsNone(self.stop()[1])

    def test_a_subagent_s_compaction_is_its_own(self):
        p = self.enable()
        before = p.document.read_bytes()
        out = self.run_hook_text("pre-compact", self.payload("PreCompact", trigger="auto", agent_id="agent-1"))[1]
        self.assertEqual(out, "")
        self.compact(BlockCase.summary("## State\nthe subagent's\n"), agent_id="agent-1")
        self.assertEqual(p.document.read_bytes(), before)
        self.assertIsNone(self.pending())
        self.assertIsNone(self.stop()[1])

    def test_consumes_the_flag_even_if_the_model_never_writes(self):
        self.enable()
        self.compact()
        self.stop()
        p = self.pending()
        self.assertTrue(p is None or p.get("requested"), "the flag must be consumed")

    def test_another_compaction_within_the_cooldown_does_not_interrupt_again(self):
        # Two compactions in a row are not two reasons to interrupt: the
        # cooldown protects the user, not the compaction.
        self.enable()
        self.compact(); self.stop()
        self.compact()
        self.assertIsNone(self.stop()[1])

    def test_another_compaction_past_the_cooldown_does_ask(self):
        self.enable()
        claude = self.project / ".claude"; claude.mkdir(exist_ok=True)
        (claude / "baton.json").write_text(json.dumps({"cooldown_minutes": 0}), encoding="utf-8")
        self.compact(); self.stop()
        self.compact()
        self.assertEqual(self.stop()[1].get("decision"), "block")

    def test_corrupt_stdin_exits_zero(self):
        self.enable()
        rc, _, err = self.run_hook("stop", None, raw_input="{broken")
        self.assertEqual(rc, 0, err)


class TestPreCompact(Base):
    """Before compacting, baton asks the summarizer for the handoff block.

    Its stdout is NOT JSON: Claude Code appends it verbatim to the summarizer's
    instructions and also shows it raw to the person on /compact."""

    def precompact(self, trigger="manual", **extra):
        return self.run_hook_text("pre-compact", self.payload(
            "PreCompact", trigger=trigger, **extra))

    def requests(self):
        return list(Path(self._tmp).rglob("compact-request.json"))

    def log_results(self, where):
        log = storage.Paths(where).log
        return [json.loads(l)["result"] for l in log.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def sub(self, rel):
        d = self.project / rel
        d.mkdir(parents=True)
        return self.enable_at(d)

    def enable_at(self, where):
        p = storage.Paths(where)
        p.document.parent.mkdir(parents=True, exist_ok=True)
        p.document.write_text("---\nbaton: 1\nmode: memory\n---\n## State\nx\n", encoding="utf-8")
        return where

    def test_a_project_with_a_handoff_gets_the_instruction_and_the_note(self):
        self.enable()
        rc, out, err = self.precompact(session_id="sesión 42")
        self.assertEqual(rc, 0, err)
        self.assertIn('<baton-handoff mode=', out)
        self.assertIn("</baton-handoff>", out)
        self.assertFalse(out.lstrip().startswith("{"), "plain text, never JSON")
        note = storage.read_compact_request(storage.Paths(self.project), "sesión 42")
        self.assertEqual(note["session"], "sesión 42")
        self.assertIs(note["written"], False)
        self.assertTrue(note["requested_at"])

    def test_the_instruction_fits_in_twelve_lines(self):
        # Ruling 7: shown to the person on every /compact and kept in the
        # compacted context.
        self.enable()
        _, out, _ = self.precompact()
        self.assertLessEqual(len(out.strip().splitlines()), 12, out)

    def test_auto_and_manual_both_ask(self):
        self.enable()
        for trigger in ("auto", "manual"):
            with self.subTest(trigger=trigger):
                self.assertIn("</baton-handoff>", self.precompact(trigger=trigger)[1])

    def test_a_root_with_two_projects_and_none_active_stays_silent(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        rc, out, err = self.precompact()
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(self.requests(), [])
        self.assertIn("silent: ambiguous target", self.log_results(self.project))

    def test_the_active_project_gets_the_note(self):
        radar = self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        found = projects.discover(self.project)
        target = next(p for p in found.projects if p.name.endswith("radar"))
        projects.set_active(self.project, target, session="test-session")
        rc, out, err = self.precompact()
        self.assertEqual(rc, 0, err)
        self.assertIn("</baton-handoff>", out)
        self.assertEqual(self.requests(), [storage.Paths(radar).compact_request])

    def test_a_session_standing_below_a_root_without_handoff_stays_silent(self):
        # The one case writable_target asks where; a hook cannot ask.
        (self.project / ".claude").mkdir()   # makes it the root seen from below
        self.sub("proyectos/radar")
        here = self.project / "otra carpeta"
        here.mkdir()
        rc, out, _ = self.precompact(cwd=str(here))
        self.assertEqual(rc, 0)
        self.assertEqual(out, "")
        self.assertEqual(self.requests(), [])

    def test_a_project_not_enabled_stays_silent(self):
        rc, out, err = self.precompact()
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(self.requests(), [])

    def test_in_spanish_it_names_estado_as_required(self):
        self.enable()
        claude = self.project / ".claude"; claude.mkdir()
        (claude / "baton.json").write_text(json.dumps({"language": "es"}), encoding="utf-8")
        _, out, _ = self.precompact()
        self.assertIn('"## Estado" (required)', out)
        self.assertIn("Spanish", out)

    def test_it_is_idempotent(self):
        self.enable()
        first = self.precompact(session_id="a")[1]
        second = self.precompact(session_id="b")[1]
        self.assertEqual(first, second)
        # One note per session: b asking does not erase that a asked.
        paths = storage.Paths(self.project)
        self.assertEqual(storage.read_compact_request(paths, "b")["session"], "b")
        self.assertEqual(storage.read_compact_request(paths, "a")["session"], "a")


class TestCompactionInstruction(unittest.TestCase):
    def cfg(self, language="en", **limits):
        return {"language": language,
                "limits": dict({"lines": 120, "characters": 6000, "tokens": 1700}, **limits)}

    def test_names_every_section_and_the_required_one(self):
        for language in ("en", "es"):
            strings = output.load_strings(language)
            text = output.compaction_instruction(self.cfg(language), strings)
            with self.subTest(language=language):
                for name in strings["sections"].values():
                    self.assertIn(f'"## {name}"', text)
                required = strings["sections"][strings["required_section"]]
                self.assertIn(f'"## {required}" (required)', text)

    def test_the_budget_comes_from_the_config(self):
        text = output.compaction_instruction(self.cfg(lines=77, characters=4321),
                                             output.load_strings("en"))
        self.assertIn("77 lines", text)
        self.assertIn("4321 characters", text)

    def test_it_warns_that_the_last_messages_are_out_of_view(self):
        # Ruling 5: the summarizer never sees the preserved tail.
        text = output.compaction_instruction(self.cfg(), output.load_strings("en"))
        self.assertIn("outside your view", text)
        self.assertIn("Distill, do not copy the summary", text)

    def test_it_asks_for_both_modes_and_ends_the_output_with_the_block(self):
        text = output.compaction_instruction(self.cfg(), output.load_strings("en"))
        self.assertIn('"continue"', text)
        self.assertIn('"memory"', text)
        self.assertIn("nothing after </baton-handoff>", text)


class BlockCase(Base):
    """Helpers for the PostCompact that writes the summarizer's block. No tests."""

    PREVIOUS = "---\nbaton: 1\nmode: continue\n---\n## State\nthe previous one\n"

    def setUp(self):
        super().setUp()
        self.paths = self.enable(self.PREVIOUS)
        self.before = self.paths.document.read_bytes()

    @staticmethod
    def summary(body="## State\nStripe migrated in src/pay.py; refunds left.\n",
                mode="memory", tail="\n"):
        tag = output.COMPACTION_TAG
        return ("<analysis>thinking</analysis>\n<summary>Stripe was migrated.</summary>\n"
                f'<{tag} mode="{mode}">\n{body}</{tag}>{tail}')

    def note(self, where=None, session="test-session"):
        storage.note_compact_request(storage.Paths(where or self.project), session)

    def post(self, summary=None, **extra):
        return self.run_hook_text("post-compact", self.payload(
            "PostCompact", trigger="auto",
            compact_summary=self.summary() if summary is None else summary, **extra))

    def config(self, data):
        claude = self.project / ".claude"
        claude.mkdir(exist_ok=True)
        (claude / "baton.json").write_text(json.dumps(data), encoding="utf-8")

    def last_result(self, where=None):
        log = storage.Paths(where or self.project).log
        lines = [l for l in log.read_text(encoding="utf-8").splitlines() if l.strip()]
        return json.loads(lines[-1])["result"]

    def request(self, where=None, session="test-session"):
        note = storage.read_compact_request(storage.Paths(where or self.project), session)
        self.assertIsNotNone(note, f"no note for {session}")
        return note

    def armed(self, where=None):
        p = storage.Paths(where or self.project).pending
        return p.exists() and bool(json.loads(p.read_text(encoding="utf-8")).get("armed"))

    def summaries(self, where=None):
        return list(storage.Paths(where or self.project).auto.glob("summary-*.md"))

    def assert_fell_back(self, out):
        self.assertEqual(out, "")
        self.assertEqual(self.paths.document.read_bytes(), self.before)
        self.assertTrue(self.armed(), "the fallback arms the flag as today")
        self.assertEqual(len(self.summaries()), 1)

    def enable_at(self, where):
        p = storage.Paths(where)
        p.document.parent.mkdir(parents=True, exist_ok=True)
        p.document.write_text("---\nbaton: 1\nmode: memory\n---\n## State\nx\n", encoding="utf-8")


class TestPostCompactWritesTheBlock(BlockCase):
    """With a note from this session's PreCompact and a valid block at the end of
    the summary, the PostCompact writes the handoff and arms nothing. Anything
    else falls back to today's path and leaves the previous handoff untouched."""

    # -- written -------------------------------------------------------------
    def test_a_valid_block_is_written_and_nothing_is_armed(self):
        self.note()
        rc, out, err = self.post()
        self.assertEqual(rc, 0, err)
        text = self.paths.document.read_text(encoding="utf-8")
        self.assertIn("Stripe migrated in src/pay.py", text)
        self.assertIn("mode: memory", text)
        self.assertFalse(self.armed())
        note = self.request()
        self.assertIs(note["written"], True)
        self.assertTrue(note["written_at"])
        self.assertEqual(note["fingerprint"], document.fingerprint(text))
        self.assertEqual(out.strip(), output.load_strings("en")["auto_handoff"]["ready"])
        self.assertFalse(out.lstrip().startswith("{"), "PostCompact stdout is shown raw")
        self.assertIn("handoff written from compaction", self.last_result())

    def test_the_summary_is_saved_even_when_written(self):
        self.note()
        self.post()
        self.assertEqual(len(self.summaries()), 1)

    def test_the_previous_handoff_goes_to_the_history(self):
        self.note()
        self.post()
        kept = list(self.paths.history.glob("HANDOFF-*-continue.md"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_bytes(), self.before)

    def test_a_continue_block_is_written_in_memory_mode(self):
        # Ruling 5: the summarizer cannot see the latest messages.
        self.note()
        self.post(self.summary(mode="continue",
                               body="## State\nhalf done\n## Next step\nedit src/a.py:3\n"))
        text = self.paths.document.read_text(encoding="utf-8")
        self.assertEqual(document.read_mode(text), "memory")
        self.assertIn("edit src/a.py:3", text)
        result = self.last_result()
        self.assertIn("handoff written from compaction", result)
        self.assertIn("continue", result)

    def test_a_filler_section_in_the_block_does_not_cost_the_handoff(self):
        self.note()
        self.post(self.summary(body="## State\nhalf done\n## Blockers\nnone\n"))
        text = self.paths.document.read_text(encoding="utf-8")
        self.assertIn("half done", text)
        self.assertNotIn("Blockers", text)
        self.assertFalse(self.armed())

    def test_in_spanish_the_notice_is_spanish(self):
        self.config({"language": "es"})
        self.note()
        _, out, _ = self.post(self.summary(body="## Estado\nStripe migrado.\n"))
        self.assertEqual(out.strip(),
                         "baton: traspaso listo. Escribe /clear para seguir en una sesión nueva.")

    def test_the_active_project_gets_it_and_the_root_does_not(self):
        radar = self.project / "proyectos" / "radar"
        other = self.project / "proyectos" / "instrumentos"
        for where in (radar, other):
            where.mkdir(parents=True)
            self.enable_at(where)
        found = projects.discover(self.project)
        active = next(p for p in found.projects if p.name.endswith("radar"))
        projects.set_active(self.project, active, session="test-session")
        radar_before = storage.Paths(radar).document.read_bytes()
        self.note(radar)
        rc, _, err = self.post()
        self.assertEqual(rc, 0, err)
        self.assertNotEqual(storage.Paths(radar).document.read_bytes(), radar_before)
        self.assertEqual(self.paths.document.read_bytes(), self.before)
        self.assertFalse(self.armed(radar))
        self.assertIs(self.request(radar)["written"], True)

    def test_the_stop_after_a_written_block_stays_silent(self):
        # Nothing was armed, so nothing is asked: the handoff is already written.
        self.note()
        self.post()
        rc, out, err = self.stop()
        self.assertEqual(rc, 0, err)
        self.assertIsNone(out)
        self.assertFalse(self.armed())

    # -- the mod speaks instead ------------------------------------------------
    def test_another_sessions_precompact_leaves_this_sessions_ready_alone(self):
        # Two sessions in one project: B starting a compaction must not turn
        # A's «ready» back into «saved», nor its handoff into a manual one.
        self.note()
        self.post()
        self.run_hook_text("pre-compact", self.payload(
            "PreCompact", trigger="auto", session_id="session B"))
        self.assertIs(self.request()["written"], True)
        p = self.cli("panel", "--json", "--session", "test-session")
        panel = json.loads(p.stdout)
        self.assertEqual(panel["state"], "ready")
        self.assertEqual(panel["handoff"]["written_by"], "compaction")

    def test_with_the_mod_it_writes_and_prints_nothing(self):
        self.note()
        rc, out, err = self.post(baton_mod=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "")
        self.assertIn("Stripe migrated", self.paths.document.read_text(encoding="utf-8"))
        self.assertFalse(self.armed())

    def test_display_panel_prints_nothing_either(self):
        self.config({"display": "panel"})
        self.note()
        _, out, _ = self.post()
        self.assertEqual(out, "")
        self.assertIn("Stripe migrated", self.paths.document.read_text(encoding="utf-8"))

    # -- fallback --------------------------------------------------------------
    def test_without_a_note_it_behaves_as_today(self):
        rc, out, err = self.post()
        self.assertEqual(rc, 0, err)
        self.assert_fell_back(out)
        self.assertEqual(self.last_result(), "summary saved, handoff pending")

    def test_a_note_from_another_session_is_no_note(self):
        self.note(session="another session")
        _, out, _ = self.post()
        self.assert_fell_back(out)
        self.assertIs(self.request(session="another session")["written"], False)

    def test_an_empty_session_id_is_no_session(self):
        self.note(session="")
        _, out, _ = self.post(session_id="")
        self.assert_fell_back(out)

    def test_over_budget_falls_back(self):
        self.note()
        long = "".join(f"- line {i} of a summary nobody distilled\n" for i in range(200))
        _, out, _ = self.post(self.summary(body=f"## State\n{long}"))
        self.assert_fell_back(out)
        self.assertIs(self.request()["written"], False)
        self.assertIn("compaction block rejected: over_budget", self.last_result())

    def test_an_invalid_block_falls_back(self):
        self.note()
        _, out, _ = self.post(self.summary(body="## Traps\nno state here\n"))
        self.assert_fell_back(out)
        self.assertIn("compaction block rejected: invalid", self.last_result())

    def test_a_summary_without_a_block_falls_back(self):
        self.note()
        _, out, _ = self.post("Summary: Stripe was migrated.")
        self.assert_fell_back(out)
        self.assertIn("compaction block not found", self.last_result())

    def test_a_cut_off_block_falls_back(self):
        self.note()
        _, out, _ = self.post(self.summary(tail="\nand then the summarizer kept talking"))
        self.assert_fell_back(out)
        self.assertIn("compaction block not found", self.last_result())

    def test_a_draft_in_progress_is_not_overwritten(self):
        # Ruling 10: a model may be in the middle of /baton.
        self.note()
        self.paths.ensure_local()
        self.paths.draft.write_text("## State\nmine, half written\n", encoding="utf-8")
        _, out, _ = self.post()
        self.assert_fell_back(out)
        self.assertEqual(self.paths.draft.read_text(encoding="utf-8"),
                         "## State\nmine, half written\n")
        self.assertIn("compaction block not written: draft in progress", self.last_result())

    def test_a_busy_handoff_falls_back_without_retrying(self):
        self.note()
        self.paths.ensure_local()
        self.paths.lock.write_text("99999", encoding="utf-8")   # fresh: another writer
        _, out, _ = self.post()
        self.assert_fell_back(out)
        self.assertIn("compaction block rejected: busy", self.last_result())

    def test_an_unexpected_failure_still_arms_the_flag(self):
        # Failing half-way must not leave a compaction with neither a handoff
        # nor a request for one.
        import importlib.util
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        spec = importlib.util.spec_from_file_location(
            "baton_hook_build_fails", REPO_ROOT / "hooks" / "baton_hook.py")
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)

        def boom(*_):
            raise RuntimeError("git on fire")

        self.note()
        stdin = io.StringIO(json.dumps(self.payload(
            "PostCompact", trigger="auto", compact_summary=self.summary())))
        captured = io.StringIO()
        with mock.patch.object(hook.handoff, "build", boom), \
                mock.patch.object(sys, "argv", ["baton_hook.py", "post-compact"]), \
                mock.patch.object(sys, "stdin", stdin), redirect_stdout(captured):
            self.assertEqual(hook.main(), 0)
        self.assert_fell_back(captured.getvalue())
        self.assertIn("compaction block failed: RuntimeError: git on fire", self.last_result())

    def test_running_twice_ends_in_the_same_state(self):
        self.note()
        self.post()
        first = document.extract_body(self.paths.document.read_text(encoding="utf-8"))
        rc, _, err = self.post()
        self.assertEqual(rc, 0, err)
        self.assertEqual(document.extract_body(self.paths.document.read_text(encoding="utf-8")),
                         first)
        self.assertFalse(self.armed())


class TestTheSubProjectsOwnConfig(BlockCase):
    """An active sub-project with its own `language` and `limits`: both hooks use
    the config `baton.py write` would use for it, not the root's."""

    LIMIT = 22

    def setUp(self):
        super().setUp()
        self.radar = self.project / "proyectos" / "radar"
        other = self.project / "proyectos" / "instrumentos"
        for where in (self.radar, other):
            where.mkdir(parents=True)
            self.enable_at(where)
        (self.radar / ".claude").mkdir()
        (self.radar / ".claude" / "baton.json").write_text(
            json.dumps({"language": "es", "limits": {"lines": self.LIMIT}}), encoding="utf-8")
        found = projects.discover(self.project)
        active = next(p for p in found.projects if p.name.endswith("radar"))
        projects.set_active(self.project, active, session="test-session")
        self.radar_paths = storage.Paths(self.radar)
        self.radar_before = self.radar_paths.document.read_bytes()

    def test_the_instruction_speaks_the_sub_projects_language_and_budget(self):
        _, out, _ = self.run_hook_text("pre-compact", self.payload("PreCompact", trigger="auto"))
        self.assertIn('"## Estado" (required)', out)
        self.assertIn("Spanish", out)
        self.assertIn(f"at most {self.LIMIT} lines", out)

    def test_a_block_over_the_sub_projects_limit_falls_back(self):
        self.note(self.radar)
        items = "".join(f"- punto {i}\n" for i in range(25))   # fits the root's 120
        _, out, _ = self.post(self.summary(body=f"## Estado\n{items}"))
        self.assertEqual(out, "")
        self.assertEqual(self.radar_paths.document.read_bytes(), self.radar_before)
        self.assertTrue(self.armed(self.radar))
        self.assertIn("compaction block rejected: over_budget", self.last_result())

    def test_a_spanish_block_is_written_with_the_sub_projects_sections(self):
        self.note(self.radar)
        _, out, err = self.post(self.summary(body="## Estado\nStripe migrado.\n"))
        text = self.radar_paths.document.read_text(encoding="utf-8")
        self.assertIn("Stripe migrado.", text, err)
        self.assertIn("## Contexto\n", text)
        self.assertNotIn("## Context\n", text)
        self.assertEqual(self.request(self.radar)["fingerprint"],
                         document.fingerprint(text, "Contexto"))
        self.assertEqual(out.strip(),
                         "baton: traspaso listo. Escribe /clear para seguir en una sesión nueva.")
        self.assertEqual(self.paths.document.read_bytes(), self.before)

    def test_an_english_block_is_refused_there(self):
        # What the root's language would have accepted.
        self.note(self.radar)
        _, out, _ = self.post()
        self.assertEqual(out, "")
        self.assertEqual(self.radar_paths.document.read_bytes(), self.radar_before)
        self.assertIn("compaction block rejected: invalid", self.last_result())


class TestModActive(unittest.TestCase):
    def mod_active(self, entry, display="receipt"):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "baton_hook_mod_active", REPO_ROOT / "hooks" / "baton_hook.py")
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        return hook._mod_active(entry, {"display": display})

    def test_the_payload_signal_or_the_panel_display(self):
        from unittest import mock
        from tests.helpers import clean_env
        with mock.patch.dict("os.environ", clean_env(), clear=True):
            self.assertTrue(self.mod_active({"baton_mod": True}))
            self.assertTrue(self.mod_active({}, display="panel"))
            self.assertFalse(self.mod_active({}))
            for fake in ("true", 1, "yes", None):
                with self.subTest(fake=fake):
                    self.assertFalse(self.mod_active({"baton_mod": fake}))


class TestCompactRequest(BaseCase):
    def paths(self):
        return storage.Paths(self.project)

    def test_mark_written_records_the_fingerprint(self):
        storage.note_compact_request(self.paths(), "s1")
        storage.mark_compact_written(self.paths(), "s1", "abc123")
        note = storage.read_compact_request(self.paths(), "s1")
        self.assertIs(note["written"], True)
        self.assertEqual(note["fingerprint"], "abc123")
        self.assertTrue(note["written_at"])

    def test_mark_written_leaves_another_sessions_note_alone(self):
        # Another session's PreCompact may have replaced the note meanwhile.
        storage.note_compact_request(self.paths(), "s2")
        storage.mark_compact_written(self.paths(), "s1", "abc123")
        note = storage.read_compact_request(self.paths(), "s2")
        self.assertIs(note["written"], False)
        self.assertNotIn("fingerprint", note)

    def test_mark_written_without_a_note_writes_nothing(self):
        storage.mark_compact_written(self.paths(), "s1", "abc123")
        self.assertFalse(self.paths().compact_request.exists())

    def test_read_returns_the_note_of_this_session(self):
        storage.note_compact_request(self.paths(), "s1")
        note = storage.read_compact_request(self.paths(), "s1")
        self.assertEqual(note["session"], "s1")
        self.assertIs(note["written"], False)

    def test_another_session_reads_nothing(self):
        storage.note_compact_request(self.paths(), "s1")
        self.assertIsNone(storage.read_compact_request(self.paths(), "s2"))

    def test_an_empty_session_id_is_no_session(self):
        storage.note_compact_request(self.paths(), "")
        self.assertIsNone(storage.read_compact_request(self.paths(), ""))

    def test_an_old_note_reads_nothing(self):
        p = self.paths()
        p.ensure_local()
        old = (datetime.now(timezone.utc) - timedelta(hours=13)).strftime("%Y-%m-%dT%H:%M:%SZ")
        p.compact_request.write_text(json.dumps(
            {"session": "s1", "requested_at": old, "written": False}), encoding="utf-8")
        self.assertIsNone(storage.read_compact_request(p, "s1"))
        self.assertIsNotNone(storage.read_compact_request(p, "s1", max_age_hours=14))

    def test_garbage_reads_nothing(self):
        p = self.paths()
        p.ensure_local()
        for garbage in ("{broken", "[1]", json.dumps({"session": "s1"}),
                        json.dumps({"session": "s1", "requested_at": 5})):
            with self.subTest(garbage=garbage):
                p.compact_request.write_text(garbage, encoding="utf-8")
                self.assertIsNone(storage.read_compact_request(p, "s1"))

    def test_missing_file_reads_nothing(self):
        self.assertIsNone(storage.read_compact_request(self.paths(), "s1"))

    # -- one note per session ------------------------------------------------------
    @staticmethod
    def hours_ago(hours):
        return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_two_sessions_keep_their_own_notes(self):
        storage.note_compact_request(self.paths(), "s1")
        storage.mark_compact_written(self.paths(), "s1", "abc123")
        storage.note_compact_request(self.paths(), "s2")
        one = storage.read_compact_request(self.paths(), "s1")
        two = storage.read_compact_request(self.paths(), "s2")
        self.assertEqual((one["written"], one["fingerprint"]), (True, "abc123"))
        self.assertIs(two["written"], False)

    def test_marking_one_session_leaves_the_others_note_alone(self):
        storage.note_compact_request(self.paths(), "s1")
        storage.note_compact_request(self.paths(), "s2")
        storage.mark_compact_written(self.paths(), "s2", "def456")
        self.assertIs(storage.read_compact_request(self.paths(), "s1")["written"], False)
        self.assertIs(storage.read_compact_request(self.paths(), "s2")["written"], True)

    def test_a_new_note_prunes_the_old_ones(self):
        p = self.paths()
        p.ensure_local()
        p.compact_request.write_text(json.dumps({"sessions": {
            "old": {"session": "old", "requested_at": self.hours_ago(13), "written": False},
            "recent": {"session": "recent", "requested_at": self.hours_ago(1), "written": False},
        }}), encoding="utf-8")
        storage.note_compact_request(p, "s1")
        self.assertEqual(set(storage.compact_notes(p)), {"recent", "s1"})

    def test_the_newest_written_note_outlives_the_pruning(self):
        # It is the one that can describe the document on disk: who wrote it
        # does not expire with the session's readiness.
        p = self.paths()
        p.ensure_local()
        p.compact_request.write_text(json.dumps({"sessions": {
            "older": {"session": "older", "requested_at": self.hours_ago(30),
                      "written": True, "written_at": self.hours_ago(30), "fingerprint": "a"},
            "old": {"session": "old", "requested_at": self.hours_ago(20),
                    "written": True, "written_at": self.hours_ago(20), "fingerprint": "b"},
        }}), encoding="utf-8")
        storage.note_compact_request(p, "s1")
        self.assertEqual(set(storage.compact_notes(p)), {"old", "s1"})
        self.assertIsNone(storage.read_compact_request(p, "old"), "still too old to be ready")

    def test_a_note_in_the_single_note_shape_still_reads(self):
        # What 0.6.0 builds before this change left on disk.
        p = self.paths()
        p.ensure_local()
        p.compact_request.write_text(json.dumps(
            {"session": "s1", "requested_at": storage.now_utc(), "written": True,
             "written_at": storage.now_utc(), "fingerprint": "abc"}), encoding="utf-8")
        self.assertEqual(storage.read_compact_request(p, "s1")["fingerprint"], "abc")
        storage.note_compact_request(p, "s2")
        self.assertEqual(set(storage.compact_notes(p)), {"s1", "s2"})

    def test_garbage_among_the_notes_is_dropped(self):
        p = self.paths()
        p.ensure_local()
        for garbage in ({"sessions": []}, {"sessions": {"s1": "x"}},
                        {"sessions": {"s1": {"session": "s2", "requested_at": storage.now_utc()}}}):
            with self.subTest(garbage=garbage):
                p.compact_request.write_text(json.dumps(garbage), encoding="utf-8")
                self.assertIsNone(storage.read_compact_request(p, "s1"))
                storage.note_compact_request(p, "s3")
                self.assertIsNotNone(storage.read_compact_request(p, "s3"))


class TestAWrittenHandoffEndsTheTurn(Base):
    """`write` marks its session, and the hook that runs after the batch shows
    the receipt and ends the turn. Real CLI, real hook."""

    BODY = "## State\nwritten by hand\n"

    def setUp(self):
        super().setUp()
        self.enable()
        self.mark = storage.Paths(self.project).close_turn
        self.shown = ""   # what the last `write` printed: what the model saw

    def write(self, *args, session="s1", body=BODY, cwd=None, env=None, code=0):
        environment = dict(clean_env(), **(env or {}))
        if session:
            environment["BATON_SESSION_ID"] = session
        p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "baton.py"),
                            "write", "--mode", "memory", "--draft", "-", *args],
                           input=body, capture_output=True, text=True, env=environment,
                           cwd=str(cwd or self.project), timeout=60)
        self.assertEqual(p.returncode, code, p.stderr)
        self.shown = p.stdout
        return p

    @staticmethod
    def call(response, name="Bash"):
        return {"tool_name": name, "tool_input": {}, "tool_use_id": "toolu_01",
                "tool_response": response}

    def batch(self, session="s1", env=None, **extra):
        """The batch that ran the last `write`, unless `tool_calls` says otherwise."""
        extra.setdefault("tool_calls", [self.call(self.shown)])
        rc, out, err = self.run_hook("tool-batch", self.payload(
            "PostToolBatch", session_id=session, **extra), env=env)
        self.assertEqual(rc, 0, err)
        return out or {}   # the hook says {} by printing nothing

    def configure(self, **data):
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "baton.json").write_text(json.dumps(data), encoding="utf-8")

    def nested_repo(self, name="app vault"):
        nested = self.project / name
        (nested / ".git").mkdir(parents=True)
        return nested

    def test_a_written_handoff_ends_the_turn(self):
        receipt = self.write().stdout
        out = self.batch()
        self.assertIs(out["continue"], False)
        self.assertIn(str(storage.Paths(self.project).document), out["stopReason"])
        self.assertIn("/clear", out["stopReason"])
        ready = output.load_strings("en")["auto_handoff"]["ready"]
        self.assertEqual(out["stopReason"], receipt + ready, "the receipt, then what to do")
        self.assertNotIn(ready, receipt, "what `write` prints does not change")
        self.assertEqual(self.batch(), {}, "one write, one turn")

    def test_the_reason_a_mode_was_downgraded_is_shown(self):
        self.write("--mode", "continue")
        self.assertIn("continue → memory", self.batch()["stopReason"])

    def test_a_trimmed_handoff_leaves_the_turn_open(self):
        # The model has to tell the person what was left out.
        fat = "## State\n" + "a fairly long filler line\n" * 200 + "## Traps\nX\n"
        for args in ((), ("--keep-going",), ("--mode", "continue")):
            with self.subTest(args=args):
                self.write()   # the mark of an earlier write must not end it either
                self.assertTrue(self.mark.exists())
                for code in (1, 1, 0):
                    self.write(*args, body=fat, code=code)
                self.assertIn("Left out: Traps", self.shown)
                self.assertNotIn("/clear", self.shown)
                self.assertFalse(self.mark.exists())
                self.assertEqual(self.batch(), {})

    def test_the_missing_gitignore_line_is_shown_too(self):
        self.init_git()
        self.git("config", "core.excludesFile", os.devnull)
        self.write()
        self.assertIn(str(self.project / ".gitignore"), self.batch()["stopReason"])

    def test_the_receipt_speaks_the_project_s_language(self):
        self.configure(language="es")
        self.write(body="## Estado\nescrito a mano\n")
        self.assertIn("traspaso escrito en", self.batch()["stopReason"])

    def test_another_session_is_not_cut(self):
        self.write()
        self.assertNotIn("continue", self.batch("s2"))
        self.assertIs(self.batch("s1")["continue"], False)

    def test_a_subagents_write_does_not_cut_the_session(self):
        self.write()
        self.assertEqual(self.batch(agent_id="agent-1"), {})
        self.assertFalse(self.mark.exists())
        self.assertNotIn("continue", self.batch())

    def test_another_session_s_subagent_leaves_the_mark(self):
        self.write()
        self.batch("s2", agent_id="agent-1")
        self.assertIs(self.batch("s1")["continue"], False)

    def test_keep_going_does_not_end_the_turn(self):
        self.write("--keep-going")
        self.assertFalse(self.mark.exists())
        self.assertNotIn("continue", self.batch())

    def test_keep_going_answers_for_an_earlier_write_of_the_same_batch(self):
        self.write()
        self.write("--keep-going")
        self.assertNotIn("continue", self.batch())

    def test_without_a_session_id_nothing_is_marked(self):
        self.write(session="")
        self.assertFalse(self.mark.exists())
        self.assertNotIn("continue", self.batch())
        self.assertNotIn("continue", self.batch(""))

    def test_a_rejected_draft_does_not_end_the_turn(self):
        for body, code in (("## Traps\nno state here\n", 2),
                           ("## State\n" + "filler line\n" * 200, 1)):
            with self.subTest(code=code):
                self.write(body=body, code=code)
                # The batch alone proves nothing: a rejection prints no receipt.
                self.assertFalse(self.mark.exists())
                self.assertNotIn("continue", self.batch())

    def test_it_ends_the_turn_with_the_window_trigger_off(self):
        self.configure(context_window={"enabled": False})
        self.write()
        self.assertIs(self.batch()["continue"], False)

    def test_the_early_warning_does_not_come_with_it(self):
        transcript = str(self.transcript([self.identity("claude-sonnet-4-6"),
                                          self.answer(124_000, model="claude-sonnet-4-6")]))
        self.write()
        self.assertEqual(set(self.batch(transcript_path=transcript)), {"continue", "stopReason"})
        self.assertIn("hookSpecificOutput", self.batch(transcript_path=transcript),
                      "it was not used up either")

    def test_a_sub_project_handoff_ends_the_turn(self):
        (self.project / "sub").mkdir()
        self.write("--project", "sub")
        self.assertTrue(self.mark.exists(), "at the session's root, where the hook looks")
        self.assertIn(str(self.project / "sub"), self.batch()["stopReason"])

    def test_a_shell_that_went_into_a_subfolder_ends_it_too(self):
        # The CLI knows the session's folder by one variable and the hook by another.
        nested = self.nested_repo()
        self.write(cwd=nested, env={"BATON_PROJECT_DIR": str(self.project)})
        self.assertTrue(self.mark.exists())
        for cwd in (nested, self.project):
            with self.subTest(cwd=cwd):
                self.write(cwd=nested, env={"BATON_PROJECT_DIR": str(self.project)})
                out = self.batch(cwd=str(cwd), env={"CLAUDE_PROJECT_DIR": str(self.project)})
                self.assertIs(out.get("continue"), False)

    def test_the_first_handoff_of_the_repo_the_shell_stands_in_ends_it_too(self):
        # Writing it makes that repo the root the hook finds from there.
        nested = self.nested_repo()
        self.write("--project", nested.name, cwd=nested,
                   env={"BATON_PROJECT_DIR": str(self.project)})
        out = self.batch(cwd=str(nested), env={"CLAUDE_PROJECT_DIR": str(self.project)})
        self.assertIs(out.get("continue"), False)
        self.assertFalse(self.mark.exists(), "nothing left to cut a later turn")

    def test_the_mark_of_an_interrupted_turn_does_not_cut_the_next_one(self):
        # Esc after the write and before its hook: the mark outlives the turn.
        self.write()
        self.assertEqual(self.batch(tool_calls=[self.call("On branch main")]), {})
        self.assertFalse(self.mark.exists())
        self.assertEqual(self.batch(), {}, "used up, whatever comes later")

    def test_a_batch_that_did_not_write_is_not_cut(self):
        # A background subagent shares the session's id: it wrote, and the
        # session's own batch ended first.
        self.write()
        self.assertEqual(self.batch(tool_calls=[self.call("1\timport os", "Read"),
                                                self.call("no matches", "Grep")]), {})

    def test_only_a_shell_shows_the_receipt(self):
        # The report of a subagent, or a file, may quote the line.
        for name in ("Agent", "Read", "", None, ["Bash"]):
            with self.subTest(name=name):
                self.write()
                self.assertEqual(self.batch(tool_calls=[self.call(self.shown, name)]), {})
        self.write()
        self.assertEqual(self.batch(tool_calls=[{"tool_response": self.shown}]), {})
        for name in ("Bash", "PowerShell"):
            with self.subTest(name=name):
                self.write()
                self.assertIs(self.batch(tool_calls=[self.call(self.shown, name)])
                              .get("continue"), False)

    def test_a_discarded_mark_does_not_silence_the_early_warning(self):
        transcript = str(self.transcript([self.identity("claude-sonnet-4-6"),
                                          self.answer(124_000, model="claude-sonnet-4-6")]))
        self.write()
        out = self.batch(transcript_path=transcript, tool_calls=[self.call("On branch main")])
        self.assertEqual(set(out), {"hookSpecificOutput"})

    def test_the_write_among_parallel_calls_ends_the_turn(self):
        self.write()
        out = self.batch(tool_calls=[self.call("1\timport os", "Read"),
                                     self.call("ready\n" + self.shown + "done"),
                                     self.call("no matches", "Grep")])
        self.assertIs(out.get("continue"), False)

    def test_a_response_in_content_blocks_ends_the_turn(self):
        self.write()
        out = self.batch(tool_calls=[self.call([
            {"type": "image", "source": {}}, {"type": "text", "text": self.shown}])])
        self.assertIs(out.get("continue"), False)

    def test_malformed_tool_calls_never_cut(self):
        shown = self.write().stdout
        for calls in (None, "text", shown, 7, True, {}, {"tool_response": shown}, [], [None],
                      [shown], [7], [[shown]], [{}], [self.call(None)], [self.call(7)],
                      [self.call({"text": shown})], [self.call([shown])], [self.call([None, 7])],
                      [self.call([{"type": "text"}])],
                      [self.call([{"type": "text", "text": None}])]):
            with self.subTest(calls=calls):
                self.write()
                self.assertEqual(self.batch(tool_calls=calls), {})
        self.write()
        payload = self.payload("PostToolBatch", session_id="s1")
        self.assertNotIn("tool_calls", payload)
        rc, out, err = self.run_hook("tool-batch", payload)
        self.assertEqual((rc, out), (0, None), err)

    def test_a_mark_with_an_empty_first_line_does_not_cut(self):
        # "" is in every text: it would prove nothing about this batch.
        storage.mark_close(storage.Paths(self.project), "s1", "\nreceipt")
        self.assertEqual(self.batch(tool_calls=[self.call("On branch main")]), {})

    def test_a_mark_that_cannot_be_left_does_not_fail_the_write(self):
        self.mark.mkdir(parents=True)
        self.write()
        self.assertNotIn("continue", self.batch())

    def test_what_reaches_the_terminal_is_clean(self):
        self.shown = "one\x1b[31m\u202e\n  two"
        storage.mark_close(storage.Paths(self.project), "s1", self.shown)
        self.assertEqual(self.batch()["stopReason"], "one[31m\n  two")

    def test_the_log_says_who_ended_the_turn(self):
        self.write()
        self.batch()
        log = storage.Paths(self.project).log.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(l)["result"] for l in log
                          if json.loads(l)["event"] == "tool-batch"],
                         ["turn ended: handoff written"])


if __name__ == "__main__":
    unittest.main()
