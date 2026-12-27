"""Paths, activation, log, atomic writing, locking and history rotation."""
import json
import os
import subprocess
import sys
import textwrap
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.helpers import REPO_ROOT, BaseCase, clean_env

sys.path.insert(0, str(REPO_ROOT))
from lib import storage  # noqa: E402


class TestProjectRoot(BaseCase):
    def test_finds_the_root_through_git(self):
        self.init_git()
        deep = self.project / "src" / "very" / "deep"
        deep.mkdir(parents=True)
        self.assertEqual(storage.project_root(deep), self.project)

    def test_git_as_a_file_is_a_valid_worktree(self):
        # In a worktree, .git is a FILE pointing at the real repo.
        (self.project / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
        deep = self.project / "a" / "b"
        deep.mkdir(parents=True)
        self.assertEqual(storage.project_root(deep), self.project)

    def test_finds_the_root_through_the_claude_folder(self):
        (self.project / ".claude").mkdir()
        (self.project / "x").mkdir()
        self.assertEqual(storage.project_root(self.project / "x"), self.project)

    def test_the_baton_folder_marks_the_root_too(self):
        (self.project / ".baton").mkdir()
        (self.project / "x").mkdir()
        self.assertEqual(storage.project_root(self.project / "x"), self.project)

    def test_with_no_marker_it_returns_the_cwd(self):
        self.assertEqual(storage.project_root(self.project), self.project)

    def test_a_missing_cwd_does_not_break(self):
        ghost = self.project / "no" / "such"
        self.assertEqual(storage.project_root(ghost), ghost)


class TestEnabling(BaseCase):
    def test_a_new_project_is_not_enabled(self):
        self.assertFalse(storage.is_enabled(self.project))

    def test_the_document_is_the_enabling_signal(self):
        paths = storage.Paths(self.project)
        paths.document.parent.mkdir(parents=True, exist_ok=True)
        paths.document.write_text("---\nbaton: 1\n---\n", encoding="utf-8")
        self.assertTrue(storage.is_enabled(self.project))


class TestLog(BaseCase):
    def test_one_jsonl_line_per_run(self):
        paths = storage.Paths(self.project)
        storage.log_event(paths, event="session-start", result="silent")
        storage.log_event(paths, event="stop", result="quiet")
        lines = paths.log.read_text(encoding="utf-8").strip().split("\n")
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["event"], "session-start")

    def test_capped_at_two_hundred_lines(self):
        paths = storage.Paths(self.project)
        for i in range(260):
            storage.log_event(paths, event="session-start", result=str(i))
        lines = paths.log.read_text(encoding="utf-8").strip().split("\n")
        self.assertEqual(len(lines), storage.LOG_MAX_LINES)
        self.assertEqual(json.loads(lines[-1])["result"], "259", "the newest must survive")

    def test_never_raises_even_on_an_impossible_target(self):
        storage.log_event(storage.Paths(Path("/proc/never-writable")), event="stop", result="x")


class TestAtomicWrite(BaseCase):
    def paths(self):
        return storage.Paths(self.project)

    def test_the_first_write_creates_the_tree(self):
        p = self.paths()
        storage.write_document(p, "content\n", history_max=10)
        self.assertEqual(p.document.read_text(encoding="utf-8"), "content\n")
        self.assertFalse(any(p.history.glob("*.md")), "the first one rotates nothing")

    def test_the_second_sends_the_previous_to_history(self):
        p = self.paths()
        storage.write_document(p, "---\nbaton: 1\nmode: memory\n---\nfirst\n", history_max=10)
        storage.write_document(p, "---\nbaton: 1\nmode: continue\n---\nsecond\n", history_max=10)
        self.assertIn("second", p.document.read_text(encoding="utf-8"))
        kept = sorted(p.history.glob("*.md"))
        self.assertEqual(len(kept), 1)
        self.assertIn("first", kept[0].read_text(encoding="utf-8"))
        self.assertIn("memory", kept[0].name,
                      "the name carries the mode of the ARCHIVED document, not the new one")

    def test_exactly_the_last_ten_are_kept(self):
        p = self.paths()
        for i in range(12):
            storage.write_document(p, f"v{i}\n", history_max=10)
        self.assertEqual(len(list(p.history.glob("*.md"))), 10)

    def test_history_zero_keeps_nothing(self):
        p = self.paths()
        storage.write_document(p, "a\n", history_max=0)
        storage.write_document(p, "b\n", history_max=0)
        self.assertFalse(list(p.history.glob("*.md")))

    def test_never_deletes_other_peoples_files(self):
        # A plugin that deletes files needs to be incapable of getting it wrong.
        p = self.paths()
        p.history.mkdir(parents=True, exist_ok=True)
        intruder = p.history / "notes.md"
        intruder.write_text("my own notes\n", encoding="utf-8")
        for i in range(15):
            storage.write_document(p, f"v{i}\n", history_max=3)
        self.assertTrue(intruder.is_file(), "baton deleted a file that is not its own")
        self.assertEqual(intruder.read_text(encoding="utf-8"), "my own notes\n")

    def test_a_collision_in_the_same_second_does_not_overwrite(self):
        p = self.paths()
        storage.write_document(p, "one\n", history_max=10)
        for i in range(3):
            storage.write_document(p, f"n{i}\n", history_max=10)
        self.assertEqual(len({q.name for q in p.history.glob("*.md")}), 3)

    def test_the_draft_is_removed_on_a_successful_write(self):
        p = self.paths()
        p.ensure_local()
        p.draft.write_text("## State\nx\n", encoding="utf-8")
        storage.write_document(p, "final\n", history_max=10)
        self.assertFalse(p.draft.exists())


class TestLock(BaseCase):
    def test_two_writers_at_once_do_not_interleave(self):
        # The final file has to be one of the two WHOLE, never half of each.
        script = textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(REPO_ROOT)!r})
            from lib import storage
            p = storage.Paths({str(self.project)!r})
            try:
                storage.write_document(p, sys.argv[1] * 20000 + "\\n", history_max=5)
                print("ok")
            except storage.BusyError:
                print("busy")
        """)
        procs = [subprocess.Popen([sys.executable, "-c", script, letter],
                                  stdout=subprocess.PIPE, text=True, env=clean_env())
                 for letter in ("A", "B")]
        outs = [p.communicate()[0].strip() for p in procs]
        self.assertIn("ok", outs)
        final = storage.Paths(self.project).document.read_text(encoding="utf-8")
        self.assertIn(final, ("A" * 20000 + "\n", "B" * 20000 + "\n"),
                      "the document came out interleaved")

    def test_an_expired_lock_can_be_stolen(self):
        p = storage.Paths(self.project)
        p.ensure_local()
        p.lock.write_text("zombie process", encoding="utf-8")
        old = time.time() - (storage.LOCK_EXPIRY_SECONDS + 30)
        os.utime(p.lock, (old, old))
        storage.write_document(p, "I could write\n", history_max=5)
        self.assertEqual(p.document.read_text(encoding="utf-8"), "I could write\n")

    def test_a_live_lock_blocks(self):
        p = storage.Paths(self.project)
        p.ensure_local()
        p.lock.write_text("another process", encoding="utf-8")
        with self.assertRaises(storage.BusyError):
            storage.write_document(p, "should not\n", history_max=5)

    def test_a_draft_saved_while_another_write_runs_is_not_deleted(self):
        # A `write --draft -` that found the lock taken saves its body right then,
        # and the writer holding the lock is about to clean up.
        p = storage.Paths(self.project)
        for before in (None, "mine, already read\n"):
            with self.subTest(before=before):
                p.ensure_local()
                p.draft.unlink(missing_ok=True)
                if before:
                    p.draft.write_text(before, encoding="utf-8")
                with mock.patch.object(storage, "_rotate", lambda *_: p.draft.write_text(
                        "from another session\n", encoding="utf-8")):
                    storage.write_document(p, "content\n", history_max=5)
                self.assertEqual(p.draft.read_text(encoding="utf-8"), "from another session\n")


class TestEnvironmentErrors(BaseCase):
    def test_without_permissions_it_raises_a_typed_error_not_a_traceback(self):
        p = storage.Paths(self.project)
        p.baton.mkdir(parents=True)
        os.chmod(p.baton, 0o500)
        self.addCleanup(os.chmod, p.baton, 0o700)
        with self.assertRaises(storage.StorageError):
            storage.write_document(p, "x\n", history_max=5)


class TestWindowState(BaseCase):
    """What the automatic handoff by context remembers between turns."""

    def setUp(self):
        super().setUp()
        self.p = storage.Paths(self.project)

    def test_a_first_read_is_a_clean_state_for_this_session(self):
        state = storage.read_window(self.p, "s1")
        self.assertEqual(state, {"session": "s1", "marks": {}, "fired": [], "announced": {},
                                 "warned": False, "compact_at": 0, "last": {}})

    def test_the_same_session_keeps_what_it_did(self):
        state = storage.read_window(self.p, "s1")
        state.update(fired=[65], warned=True, marks={"m": 300_000})
        storage.save_window(self.p, state)
        again = storage.read_window(self.p, "s1")
        self.assertEqual((again["fired"], again["warned"]), ([65], True))

    def test_a_new_session_starts_its_thresholds_over_but_keeps_the_marks(self):
        # The marks are what was learnt about the window; the thresholds are what
        # was asked in ONE session. /clear or a new session asks again.
        state = storage.read_window(self.p, "s1")
        state.update(fired=[65, 85], warned=True, marks={"m": 300_000})
        storage.save_window(self.p, state)
        fresh = storage.read_window(self.p, "s2")
        self.assertEqual((fresh["session"], fresh["fired"], fresh["warned"]), ("s2", [], False))
        self.assertEqual(fresh["marks"], {"m": 300_000})

    def test_announcement_times_belong_to_one_session(self):
        state = storage.read_window(self.p, "s1")
        state["fired"] = [65]
        storage.stamp_announced(state, [65])
        storage.save_window(self.p, state)
        self.assertEqual(set(storage.read_window(self.p, "s1")["announced"]), {"65"})
        self.assertEqual(storage.read_window(self.p, "s2")["announced"], {})

    def test_the_last_announcement_is_the_newest_fired_tier_with_a_time(self):
        state = {"fired": [65, 85], "announced": {"65": "2026-10-22T10:00:00Z",
                                                  "85": "2026-10-22T11:00:00Z"}}
        self.assertEqual(storage.last_announced(state),
                         storage.from_utc("2026-10-22T11:00:00Z"))
        self.assertEqual(storage.last_announced({"fired": [65, 85], "announced": {
            "65": "2026-10-22T10:00:00Z"}}), storage.from_utc("2026-10-22T10:00:00Z"))
        self.assertIsNone(storage.last_announced({"fired": [65], "announced": {}}))
        self.assertIsNone(storage.last_announced({"fired": [], "announced": {
            "65": "2026-10-22T10:00:00Z"}}), "a time for a tier no longer fired is old news")

    def test_garbage_inside_is_dropped_field_by_field(self):
        self.p.ensure_local()
        self.p.window.write_text(json.dumps({
            "session": "s1", "fired": [65, "x", True, 85], "warned": "yes",
            "marks": {"good": 300_000, "bad": "lots", "worse": True}, "last": 7,
            "announced": {"65": "2026-10-22T10:00:00Z", "85": "ayer", "x": "2026-10-22T10:00:00Z"},
        }), encoding="utf-8")
        state = storage.read_window(self.p, "s1")
        self.assertEqual(state["announced"], {"65": "2026-10-22T10:00:00Z"})
        self.assertEqual(state["fired"], [65, 85])
        self.assertIs(state["warned"], False)
        self.assertEqual(state["marks"], {"good": 300_000})
        self.assertEqual(state["last"], {})

    def test_a_garbage_file_is_a_clean_state(self):
        self.p.ensure_local()
        for junk in ("[1, 2, 3]", '"a string"', "null", "{broken", "", "   "):
            with self.subTest(junk=junk):
                self.p.window.write_text(junk, encoding="utf-8")
                self.assertEqual(storage.read_window(self.p, "s1")["fired"], [])


class TestSharedCooldown(BaseCase):
    """Two reasons to interrupt, ONE clock: what the cooldown protects is the
    person, not a particular mechanism."""

    def setUp(self):
        super().setUp()
        self.p = storage.Paths(self.project)

    def pending(self):
        return json.loads(self.p.pending.read_text(encoding="utf-8"))

    def test_with_no_request_ever_the_way_is_clear(self):
        self.assertTrue(storage.cooldown_clear(self.p, 30))

    def test_a_recent_request_holds_the_next_one_back(self):
        storage.note_request(self.p)
        self.assertFalse(storage.cooldown_clear(self.p, 30))
        self.assertTrue(storage.cooldown_clear(self.p, 0))

    def test_a_window_request_does_not_swallow_a_pending_compaction(self):
        # If it marked the compaction as requested, the model would never get
        # the summary that compaction left behind.
        storage.arm_pending(self.p, "s1")
        storage.note_request(self.p)
        data = self.pending()
        self.assertIs(data["requested"], False)
        self.assertIn("armed", data)
        self.assertIn("last_request", data)

    def test_a_window_request_alone_is_not_a_pending_compaction(self):
        # It leaves pending.json with a stamp and nothing else. Read as pending,
        # the next turn would ask for a compaction handoff with no compaction.
        storage.note_request(self.p)
        self.assertFalse(storage.has_pending(self.p, 0))

    def test_the_compaction_path_respects_the_shared_clock(self):
        storage.arm_pending(self.p, "s1")
        storage.note_request(self.p)
        self.assertFalse(storage.has_pending(self.p, 30))
        self.assertTrue(storage.has_pending(self.p, 0))


class TestCloseTurn(BaseCase):
    """The mark `write` leaves so the next batch ends the turn. Whose it is
    matters more than anything: taken by another, it cuts work short."""

    def setUp(self):
        super().setUp()
        self.p = storage.Paths(self.project)

    def aged(self, seconds, session="s1"):
        when = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        self.plant(json.dumps({"session": session, "text": "receipt",
                               "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ")}))

    def plant(self, raw):
        self.p.ensure_local()
        self.p.close_turn.write_text(raw, encoding="utf-8")

    def test_it_is_taken_once_with_its_text(self):
        storage.mark_close(self.p, "s1", "líne 1\n  line → 2")
        self.assertEqual(self.p.close_turn, self.p.local / "close-turn.json")
        self.assertEqual(storage.take_close(self.p, "s1"), "líne 1\n  line → 2")
        self.assertFalse(self.p.close_turn.exists())
        self.assertEqual(storage.take_close(self.p, "s1"), "")

    def test_a_stale_mark_is_ignored(self):
        for asker in ("s1", "s2", ""):
            with self.subTest(asker=asker):
                self.aged(61)
                self.assertEqual(storage.take_close(self.p, asker), "")
                self.assertFalse(self.p.close_turn.exists(), "nobody can use it any more")

    def test_a_mark_from_the_future_is_stale_too(self):
        # A clock set back would otherwise keep it alive for as long as it moved.
        self.aged(-3600)
        self.assertEqual(storage.take_close(self.p, "s1"), "")
        self.assertFalse(self.p.close_turn.exists())

    def test_another_session_s_fresh_mark_is_left_alone(self):
        self.aged(30)
        for asker in ("s2", "", None, 7, ["s1"]):
            with self.subTest(asker=asker):
                self.assertEqual(storage.take_close(self.p, asker), "")
        self.assertEqual(storage.take_close(self.p, "s1"), "receipt")

    def test_a_corrupt_mark_reads_as_none_and_goes(self):
        now = storage.now_utc()
        for raw in ("", "{broken", "[]", "null", "[" * 100_000, "{}",
                    json.dumps({"session": "s1", "text": "x"}),
                    json.dumps({"session": "s1", "text": "x", "ts": 5}),
                    json.dumps({"session": "s1", "text": ["x"], "ts": now}),
                    json.dumps({"session": "s1", "text": "", "ts": now}),
                    json.dumps({"session": None, "text": "x", "ts": now}),
                    json.dumps({"session": "", "text": "x", "ts": now})):
            with self.subTest(raw=raw[:60]):
                self.plant(raw)
                self.assertEqual(storage.take_close(self.p, "s1"), "")
                self.assertFalse(self.p.close_turn.exists())
        self.p.close_turn.write_bytes(b"\xff\xfe\x00")
        self.assertEqual(storage.take_close(self.p, "s1"), "")
        self.assertFalse(self.p.close_turn.exists())

    def test_a_mark_that_cannot_be_removed_does_not_close(self):
        # It would close the next turn as well, and the one after.
        storage.mark_close(self.p, "s1", "receipt")
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("no")):
            self.assertEqual(storage.take_close(self.p, "s1"), "")

    def test_without_a_session_nothing_is_marked(self):
        storage.mark_close(self.p, "", "receipt")
        self.assertFalse(self.p.baton.exists())

    def test_marking_never_raises(self):
        self.p.baton.write_text("a file where the folder goes", encoding="utf-8")
        storage.mark_close(self.p, "s1", "receipt")
        self.assertEqual(storage.take_close(self.p, "s1"), "")

    def test_a_failed_mark_leaves_nothing_behind(self):
        self.p.ensure_local()
        with mock.patch("os.replace", side_effect=OSError("no")):
            storage.mark_close(self.p, "s1", "receipt")
        self.assertEqual(list(self.p.local.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
