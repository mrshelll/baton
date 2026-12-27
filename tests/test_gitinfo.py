"""git: deterministic snapshot and freshness notice. Always degrade, never raise."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.helpers import REPO_ROOT, BaseCase

sys.path.insert(0, str(REPO_ROOT))
from lib import gitinfo, output  # noqa: E402

S = output.load_strings("en")


class NoGit:
    """Leaves PATH without `git`, to exercise the degraded path for real."""

    def __enter__(self):
        self._path = os.environ.get("PATH", "")
        self._empty = tempfile.mkdtemp(prefix="baton-no-git-")
        os.environ["PATH"] = self._empty
        gitinfo.clear_git_cache()
        return self

    def __exit__(self, *exc):
        os.environ["PATH"] = self._path
        shutil.rmtree(self._empty, ignore_errors=True)
        gitinfo.clear_git_cache()


class TestSnapshot(BaseCase):
    def test_clean_repo(self):
        self.init_git()
        s = gitinfo.snapshot(self.project)
        self.assertTrue(s.has_git)
        self.assertEqual(s.branch, "main")
        self.assertEqual(len(s.commit), 7)
        self.assertEqual(s.dirty, [])

    def test_uncommitted_files_show_up(self):
        self.init_git()
        for name in ("a.txt", "b.txt", "c.txt"):
            (self.project / name).write_text("x", encoding="utf-8")
        s = gitinfo.snapshot(self.project)
        self.assertEqual(len(s.dirty), 3)
        self.assertIn("a.txt", s.dirty)

    def test_names_with_spaces_and_accents(self):
        self.init_git()
        (self.project / "a file with ñ and tildé.txt").write_text("x", encoding="utf-8")
        self.assertIn("a file with ñ and tildé.txt", gitinfo.snapshot(self.project).dirty)

    def test_many_dirty_files_are_summarised(self):
        self.init_git()
        for i in range(30):
            (self.project / f"f{i:02d}.txt").write_text("x", encoding="utf-8")
        block = gitinfo.context_block(gitinfo.snapshot(self.project), S)
        self.assertLessEqual(len(block.split("\n")), 7, block)
        self.assertIn("+20 more", block)

    def test_repo_without_commits_does_not_break(self):
        self.init_git(commit=False)
        s = gitinfo.snapshot(self.project)
        self.assertTrue(s.has_git)
        self.assertEqual(s.commit, "no-commits")

    def test_directory_that_is_not_a_repo(self):
        s = gitinfo.snapshot(self.project)
        self.assertFalse(s.has_git)
        self.assertEqual(s.branch, "no-git")

    def test_no_git_on_the_path(self):
        self.init_git()
        with NoGit():
            s = gitinfo.snapshot(self.project)
        self.assertFalse(s.has_git)
        self.assertEqual(s.commit, "no-git")

    def test_the_context_block_never_exceeds_six_lines(self):
        self.init_git()
        block = gitinfo.context_block(gitinfo.snapshot(self.project), S)
        self.assertLessEqual(len(block.split("\n")), 6)

    def test_batons_own_files_are_not_the_users_work(self):
        self.init_git()
        (self.project / ".baton" / "local").mkdir(parents=True)
        (self.project / ".baton" / "HANDOFF.md").write_text("x", encoding="utf-8")
        (self.project / "code.py").write_text("y", encoding="utf-8")
        self.assertEqual(gitinfo.snapshot(self.project).dirty, ["code.py"])


class TestFreshness(BaseCase):
    def freshness(self, date, branch, commit):
        return gitinfo.freshness(self.project, date, branch, commit, S)

    def test_up_to_date_document_says_nothing(self):
        self.init_git()
        s = gitinfo.snapshot(self.project)
        self.assertEqual(self.freshness(gitinfo.now_iso(), s.branch, s.commit).notice(), "")

    def test_new_commits_are_counted(self):
        self.init_git()
        old = gitinfo.snapshot(self.project).commit
        for i in range(3):
            (self.project / f"n{i}.txt").write_text("x", encoding="utf-8")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", f"c{i}")
        f = self.freshness(gitinfo.now_iso(), "main", old)
        self.assertEqual(f.new_commits, 3)
        self.assertIn("3 new commits", f.notice())

    def test_freshness_ignores_batons_own_files(self):
        self.init_git()
        old = gitinfo.snapshot(self.project).commit
        (self.project / ".baton").mkdir()
        (self.project / ".baton" / "HANDOFF.md").write_text("x", encoding="utf-8")
        (self.project / "code.py").write_text("y", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "changes")
        f = self.freshness(gitinfo.now_iso(), "main", old)
        self.assertEqual(f.changed_files, 1, "only code.py is the user's work")

    def test_different_branch_names_both(self):
        self.init_git()
        s = gitinfo.snapshot(self.project)
        notice = self.freshness(gitinfo.now_iso(), "other-branch", s.commit).notice()
        self.assertIn("other-branch", notice)
        self.assertIn("main", notice)

    def test_lost_commit_warns_about_a_rebase(self):
        self.init_git()
        f = self.freshness(gitinfo.now_iso(), "main", "0" * 7)
        self.assertTrue(f.commit_lost)
        self.assertIn("no longer exists", f.notice())

    def test_old_document_states_its_age(self):
        self.init_git()
        s = gitinfo.snapshot(self.project)
        self.assertIn("days ago", self.freshness("2020-01-01T00:00:00Z", s.branch, s.commit).notice())

    def test_without_git_it_can_only_talk_about_age(self):
        notice = self.freshness("2020-01-01T00:00:00Z", "main", "abc1234").notice()
        self.assertIn("days ago", notice)
        self.assertIn("not a git repository", notice)

    def test_unparseable_date_does_not_raise(self):
        self.init_git()
        self.assertIsInstance(self.freshness("yesterday afternoon", "main", "abc1234").notice(), str)


    def test_a_commit_touching_only_batons_files_is_not_a_change(self):
        # The design says the handoff is committed, so this happens on every
        # single handoff. Counting it would fire a freshness notice for the act
        # of saving the handoff itself -- and a notice that always fires is one
        # the model learns to ignore.
        self.init_git()
        old = gitinfo.snapshot(self.project).commit
        (self.project / ".baton").mkdir()
        (self.project / ".baton" / "HANDOFF.md").write_text("x", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: handoff")
        f = self.freshness(gitinfo.now_iso(), "main", old)
        self.assertEqual(f.new_commits, 0, "committing the handoff is not a code change")
        self.assertEqual(f.notice(), "", "it must not spend a single line")

    def test_a_commit_touching_code_and_baton_still_counts(self):
        self.init_git()
        old = gitinfo.snapshot(self.project).commit
        (self.project / ".baton").mkdir()
        (self.project / ".baton" / "HANDOFF.md").write_text("x", encoding="utf-8")
        (self.project / "code.py").write_text("y", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: real work")
        f = self.freshness(gitinfo.now_iso(), "main", old)
        self.assertEqual(f.new_commits, 1)
        self.assertEqual(f.changed_files, 1)

    def test_the_notice_never_contradicts_itself(self):
        # "1 new commits and 0 changed files" is nonsense: if nothing the user
        # owns changed, there is nothing to warn about.
        self.init_git()
        old = gitinfo.snapshot(self.project).commit
        (self.project / ".baton").mkdir()
        for i in range(3):
            (self.project / ".baton" / "HANDOFF.md").write_text(f"v{i}", encoding="utf-8")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", f"chore: handoff {i}")
        f = self.freshness(gitinfo.now_iso(), "main", old)
        self.assertFalse(f.new_commits and not f.changed_files, f.notice())

    def test_every_notice_carries_the_same_marker(self):
        # One marker to look for, not three wordings saying the same thing.
        self.init_git()
        s = gitinfo.snapshot(self.project)
        for args in (("2020-01-01T00:00:00Z", s.branch, s.commit),
                     (gitinfo.now_iso(), "other", s.commit),
                     (gitinfo.now_iso(), "main", "0" * 7)):
            with self.subTest(args=args):
                self.assertIn("Freshness notice", self.freshness(*args).notice())


class TestMissingPaths(BaseCase):
    def add(self, *names):
        for name in names:
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")

    def missing(self, *cited):
        return gitinfo.missing_paths(self.project, list(cited))

    def test_missing_paths(self):
        self.init_git()
        self.add("hooks/mod/band.tsx")   # untracked: it counts all the same
        cited = ("hooks/mod/band.tsx", "mod/band.tsx", "mod/gone.tsx", "od/band.tsx")
        self.assertEqual(self.missing(*cited), ["mod/gone.tsx", "od/band.tsx"])
        self.git("add", "-A")
        self.assertEqual(self.missing(*cited), ["mod/gone.tsx", "od/band.tsx"])

    def test_without_git_only_the_disk_counts(self):
        self.add("hooks/mod/band.tsx")
        self.assertEqual(self.missing("hooks/mod/band.tsx", "mod/band.tsx"), ["mod/band.tsx"])
        self.init_git()
        with NoGit():
            self.assertEqual(self.missing("hooks/mod/band.tsx", "mod/band.tsx"), ["mod/band.tsx"])

    def test_a_deleted_file_git_still_lists_is_missing(self):
        self.init_git()
        self.add("lib/gone.py")
        self.git("add", "-A")
        (self.project / "lib" / "gone.py").unlink()
        self.assertEqual(self.missing("lib/gone.py"), ["lib/gone.py"])

    def test_an_accented_name_is_found_by_its_suffix(self):
        self.init_git()
        self.add("docs/guía/año.md")
        self.assertEqual(self.missing("guía/año.md", "./guía/año.md"), [])

    def test_git_is_not_asked_when_nothing_is_missing(self):
        self.add("lib/a.py")
        with mock.patch.object(gitinfo, "_git", side_effect=AssertionError("asked")):
            self.assertEqual(self.missing("lib/a.py"), [])

    def test_a_git_that_hangs_leaves_only_the_disk(self):
        self.init_git()
        self.add("hooks/mod/band.tsx")
        with mock.patch.object(gitinfo.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("git", 3)):
            self.assertEqual(self.missing("mod/band.tsx"), ["mod/band.tsx"])

    def test_the_home_folder_and_absolute_paths(self):
        self.add("notes/a.md")
        with mock.patch.dict(os.environ, {"HOME": str(self.project)}):
            self.assertEqual(self.missing("~/notes/a.md", "~/notes/b.md",
                                          f"{self.project}/notes/a.md", "/no-such-dir/b.md"),
                             ["~/notes/b.md", "/no-such-dir/b.md"])

    def test_what_cannot_be_looked_up_is_not_reported(self):
        self.add("lib/here.py")
        self.assertEqual(self.missing("~no-such-user-baton/a.md", "lib/" + "a" * 300 + ".py",
                                      "lib/\0.py"), [])

    def notice(self, body, *more):
        return gitinfo.missing_notice(self.project, body, S, *more)

    def test_the_notice_names_five_at_most(self):
        self.add("lib/here.py")
        self.assertEqual(self.notice("## State\n`lib/here.py` lib/loose.py\n"), "")
        notice = self.notice(" ".join(f"`lib/gone{i}.py`" for i in range(8)))
        self.assertIn("lib/gone0.py, lib/gone1.py", notice)
        self.assertIn("lib/gone4.py", notice)
        self.assertNotIn("lib/gone5.py", notice)

    def test_a_path_from_the_session_s_root_is_not_missing(self):
        self.add("docs/plan.md", "app/lib/a.py")
        notice = gitinfo.missing_notice(
            self.project / "app", "`docs/plan.md` `lib/a.py` `lib/gone.py`", S, self.project)
        self.assertIn("lib/gone.py", notice)
        self.assertNotIn("plan.md", notice)
        self.assertNotIn("lib/a.py", notice)

    def test_the_paths_of_the_other_root_do_not_use_up_the_five(self):
        self.add(*(f"docs/p{i}.md" for i in range(6)))
        body = " ".join([f"`docs/p{i}.md`" for i in range(6)] + ["`lib/gone.py`"])
        (self.project / "app").mkdir()
        self.assertIn("lib/gone.py",
                      gitinfo.missing_notice(self.project / "app", body, S, self.project))

    def test_two_roots_share_one_git_timeout(self):
        # A SessionStart is cut at 10 s, and git has already been asked a lot.
        (self.project / "app").mkdir()
        given = []

        def slow(cmd, timeout, **_):
            given.append(timeout)
            clock[0] += timeout
            raise subprocess.TimeoutExpired(cmd, timeout)

        clock = [100.0]
        with mock.patch.object(gitinfo.subprocess, "run", slow), \
                mock.patch.object(gitinfo.time, "monotonic", lambda: clock[0]):
            notice = gitinfo.missing_notice(self.project / "app", "`lib/gone.py`", S, self.project)
        self.assertIn("lib/gone.py", notice)
        self.assertLessEqual(sum(given), gitinfo.TIMEOUT)


if __name__ == "__main__":
    unittest.main()
