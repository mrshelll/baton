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
    """Only what the project had when the handoff was written, and has no more:
    a notice that is often wrong is one the model learns to ignore."""

    def setUp(self):
        super().setUp()
        self.init_git()
        self.add("hooks/mod/band.tsx", "lib/a.py", "lib/b.py")
        self.commit = self.save()

    def add(self, *names):
        for name in names:
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="utf-8")

    def save(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "work")
        return gitinfo.snapshot(self.project).commit

    def missing(self, *cited, root=None, commit=None, session_root=None):
        return gitinfo.missing_paths(root or self.project, list(cited),
                                     self.commit if commit is None else commit, session_root)

    def test_a_path_the_project_had_and_lost(self):
        cited = ("hooks/mod/band.tsx", "mod/band.tsx", "./mod/band.tsx", "lib/a.py")
        self.assertEqual(self.missing(*cited), [])
        (self.project / "hooks" / "mod" / "band.tsx").unlink()
        for state, step in (("unstaged", lambda: None),
                            ("staged", lambda: self.git("add", "-A")),
                            ("committed", self.save)):
            step()
            with self.subTest(state=state):
                self.assertEqual(self.missing(*cited), list(cited[:3]))

    def test_a_file_moved_to_another_folder_is_named(self):
        self.git("mv", "lib", "src")
        self.assertEqual(self.missing("lib/a.py"), ["lib/a.py"])
        self.save()
        self.assertEqual(self.missing("lib/a.py", "src/a.py"), ["lib/a.py"])

    def test_what_the_project_never_had_is_silent(self):
        (self.project / "lib" / "a.py").unlink()
        self.assertEqual(self.missing("hooks/views/frame.tsx", "vercel/next.js", "ib/a.py",
                                      "~/lib/a.py", "/lib/a.py", "../lib/a.py"), [])

    def test_a_file_never_committed_is_silent(self):
        self.add("lib/new.py")
        self.git("add", "-A")
        (self.project / "lib" / "new.py").unlink()
        self.assertEqual(self.missing("lib/new.py"), [])

    def test_one_of_the_files_it_may_mean_is_enough(self):
        self.add("web/mod/band.tsx")
        commit = self.save()
        (self.project / "hooks" / "mod" / "band.tsx").unlink()
        self.assertEqual(self.missing("mod/band.tsx", "hooks/mod/band.tsx", commit=commit),
                         ["hooks/mod/band.tsx"])

    def test_a_sub_project_of_a_bigger_repo(self):
        # The tree is the whole repo's, and so are the names in it.
        self.add("app/lib/c.py", "app/lib/d.py", "docs/plan.md")
        commit = self.save()
        cited = ("lib/c.py", "app/lib/c.py", "docs/plan.md", "lib/d.py", "mod/band.tsx")
        app = self.project / "app"
        self.assertEqual(self.missing(*cited, root=app, commit=commit), [])
        (app / "lib" / "c.py").unlink()
        (self.project / "docs" / "plan.md").unlink()
        self.assertEqual(self.missing(*cited, root=app, commit=commit), list(cited[:3]))

    def test_a_path_under_the_session_s_root_is_not_missing(self):
        workspace = self.project.parent
        (self.project / "lib" / "a.py").unlink()
        (self.project / "lib" / "b.py").unlink()
        (workspace / "lib").mkdir()
        (workspace / "lib" / "a.py").write_text("x", encoding="utf-8")
        self.assertEqual(self.missing("lib/a.py", "lib/b.py", session_root=workspace),
                         ["lib/b.py"])

    def test_an_accented_name(self):
        self.add("docs/guía/año.md")
        commit = self.save()
        (self.project / "docs" / "guía" / "año.md").unlink()
        self.assertEqual(self.missing("guía/año.md", commit=commit), ["guía/año.md"])

    def test_a_commit_nobody_can_reach_is_silent(self):
        (self.project / "lib" / "a.py").unlink()
        self.assertEqual(self.missing("lib/a.py"), ["lib/a.py"])
        self.assertEqual(self.missing("lib/a.py", commit="0" * 7), [])

    def test_only_a_hash_reaches_git(self):
        # The document travels with the repo: its commit is anybody's text.
        (self.project / "lib" / "a.py").unlink()
        with mock.patch.object(gitinfo, "_git", side_effect=AssertionError("asked")):
            for commit in ("", "no-git", "no-commits", "HEAD", "main", "--name-only",
                           self.commit + "\n", self.commit + "^", None):
                with self.subTest(commit=commit):
                    self.assertEqual(gitinfo.missing_paths(
                        self.project, ["lib/a.py"], commit), [])

    def test_git_is_not_asked_when_no_relative_path_is_missing(self):
        workspace = self.project.parent
        (workspace / "notes.d").mkdir()
        (workspace / "notes.d" / "x.md").write_text("x", encoding="utf-8")
        with mock.patch.object(gitinfo, "_git", side_effect=AssertionError("asked")):
            self.assertEqual(self.missing("lib/a.py", "notes.d/x.md", "~/gone/x.md",
                                          "/gone/x.md", session_root=workspace), [])

    def test_without_git_it_is_silent(self):
        (self.project / "lib" / "a.py").unlink()
        with NoGit():
            self.assertEqual(self.missing("lib/a.py"), [])
        shutil.rmtree(self.project / ".git")
        self.assertEqual(self.missing("lib/a.py"), [])

    def test_a_folder_that_cannot_be_read_proves_nothing(self):
        lib = self.project / "lib"
        lib.chmod(0)
        self.addCleanup(lib.chmod, 0o755)
        self.assertEqual(self.missing("lib/a.py"), [])

    def test_a_git_that_hangs_is_silent_within_one_timeout(self):
        # A SessionStart is cut at 10 s, and git has already been asked a lot.
        (self.project / "lib" / "a.py").unlink()
        real, clock, given = subprocess.run, [100.0], []

        def slow(cmd, timeout, **kw):
            given.append(timeout)
            clock[0] += min(timeout, 2)
            if timeout <= 2:
                raise subprocess.TimeoutExpired(cmd, timeout)
            return real(cmd, timeout=timeout, **kw)

        with mock.patch.object(gitinfo.subprocess, "run", slow), \
                mock.patch.object(gitinfo.time, "monotonic", lambda: clock[0]):
            self.assertEqual(self.missing("lib/a.py"), [])
        self.assertEqual(given, [gitinfo.TIMEOUT, gitinfo.TIMEOUT - 2])

    def test_the_notice_names_five_at_most(self):
        names = [f"lib/gone{i}.py" for i in range(8)]
        self.add(*names)
        commit = self.save()
        body = "lib/loose.py " + " ".join(f"`{name}:3`" for name in names)
        self.assertEqual(gitinfo.missing_notice(self.project, body, commit, S), "")
        for name in names:
            (self.project / name).unlink()
        notice = gitinfo.missing_notice(self.project, body, commit, S)
        self.assertIn(": " + ", ".join(names[:5]) + ", +3 more.", notice)
        self.assertNotIn(names[5], notice)
        es = gitinfo.missing_notice(self.project, body, commit, output.load_strings("es"))
        self.assertIn(names[4] + ", +3 más.", es)
        five = " ".join(f"`{name}`" for name in names[:5])
        self.assertIn(names[4] + ". ", gitinfo.missing_notice(self.project, five, commit, S))


if __name__ == "__main__":
    unittest.main()
