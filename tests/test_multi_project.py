"""A root that holds several projects: what the session receives, and where the
handoff ends up."""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from tests.helpers import REPO_ROOT, BaseCase, clean_env

sys.path.insert(0, str(REPO_ROOT))
from lib import document, output, projects, storage  # noqa: E402

S = output.load_strings("en")


class Base(BaseCase):
    def handoff(self, where, mode="memory", body="## State\nx\n", commit="abc1234"):
        text = document.compose(body=body, mode=mode, date="2026-09-03T10:00:00-05:00",
                                branch="main", commit=commit,
                                context="- branch `main`, working tree clean", strings=S)
        paths = storage.Paths(where)
        paths.document.parent.mkdir(parents=True, exist_ok=True)
        paths.document.write_text(text, encoding="utf-8")
        return where

    def sub(self, rel, **kw):
        d = self.project / rel
        d.mkdir(parents=True, exist_ok=True)
        return self.handoff(d, **kw)

    def lose(self, rel):
        """The handoff of `rel`, a repo of its own, cites two files it had. Both
        have gone since, and one is at the root of the session."""
        where = self.project / rel
        names = ("docs/plan.md", "lib/gone.py")

        def git(*args):
            return subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@t") + args,
                                  cwd=where, capture_output=True, text=True, env=clean_env())

        git("init", "-q")
        for path in [where / name for name in names] + [self.project / names[0]]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        git("add", *names)
        git("commit", "-q", "-m", "work")
        commit = git("rev-parse", "--short", "HEAD").stdout.strip()
        self.handoff(where, commit=commit, body="## State\n`docs/plan.md` `lib/gone.py`\n")
        for name in names:
            (where / name).unlink()

    def start(self, source="startup", **extra):
        return self.run_hook("session-start",
                             self.payload("SessionStart", source=source, **extra))

    def context(self, out):
        return out["hookSpecificOutput"]["additionalContext"]


class TestSessionStart(Base):
    def test_a_root_with_no_document_and_no_projects_stays_silent(self):
        rc, out, _ = self.start()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_a_normal_project_is_unchanged(self):
        self.handoff(self.project, body="## State\ncanary xylophone-7731\n")
        _, out, _ = self.start()
        text = self.context(out)
        self.assertIn("xylophone-7731", text)
        self.assertNotIn("baton-index", text)

    def test_two_projects_and_no_root_document_inject_the_index(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        _, out, _ = self.start()
        text = self.context(out)
        self.assertIn("<baton-index", text)
        self.assertIn("radar", text)
        self.assertIn("instrumentos", text)
        self.assertIn("baton.py load", text)

    def test_the_index_does_not_carry_any_project_body(self):
        self.sub("proyectos/radar", body="## State\ncanary xylophone-7731\n")
        text = self.context(self.start()[1])
        self.assertNotIn("xylophone-7731", text)

    def test_the_mixed_case_carries_the_root_document_and_the_index(self):
        self.handoff(self.project, body="## State\ncanary xylophone-7731\n")
        self.sub("proyectos/radar")
        text = self.context(self.start()[1])
        self.assertIn("xylophone-7731", text)
        self.assertIn("<baton-index", text)
        self.assertLess(text.index("MEMORY MODE"), text.index("<baton-index"),
                        "the mode instruction has to come first: it survives any trim")

    def test_the_receipt_names_how_many_projects_are_available(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        _, out, _ = self.start()
        self.assertIn("2 project", out["systemMessage"])
        self.assertIn("none loaded", out["systemMessage"])

    def test_a_fresh_session_clears_the_active_project(self):
        self.sub("proyectos/radar")
        found = projects.discover(self.project)
        projects.set_active(self.project, found.projects[0], session="old")
        self.start(source="startup")
        self.assertIsNone(projects.read_active(self.project, found))

    def test_a_compaction_preserves_the_active_project(self):
        # Clearing here would drop the target exactly when the automatic cycle
        # is about to ask for the handoff.
        self.sub("proyectos/radar")
        found = projects.discover(self.project)
        projects.set_active(self.project, found.projects[0], session="s")
        self.start(source="compact")
        self.assertIsNotNone(projects.read_active(self.project, found))

    def test_the_activation_is_cleared_even_when_injection_is_disabled(self):
        self.sub("proyectos/radar")
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "baton.json").write_text(
            json.dumps({"inject_on": ["resume"]}), encoding="utf-8")
        found = projects.discover(self.project)
        projects.set_active(self.project, found.projects[0], session="old")
        self.start(source="startup")
        self.assertIsNone(projects.read_active(self.project, found))


class TestAutomaticCycle(Base):
    def compact(self, **extra):
        return self.run_hook("post-compact", self.payload(
            "PostCompact", compact_summary="a summary", trigger="auto", **extra))

    def stop(self, **extra):
        return self.run_hook("stop", self.payload("Stop", stop_hook_active=False, **extra))

    def activate(self, rel):
        found = projects.discover(self.project)
        target = [p for p in found.projects if p.rel == rel][0]
        projects.set_active(self.project, target, session="test-session")
        return self.project / rel

    def test_the_summary_lands_in_the_active_project(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        radar = self.activate("proyectos/radar")
        self.compact()
        self.assertTrue(any((radar / ".baton" / "local" / "auto").glob("summary-*.md")))
        self.assertFalse((self.project / ".baton" / "local" / "auto").exists())

    def test_stop_asks_and_names_the_active_project(self):
        self.sub("proyectos/radar")
        self.activate("proyectos/radar")
        self.compact()
        _, out, _ = self.stop()
        self.assertEqual(out["decision"], "block")
        self.assertIn("radar", out["reason"])

    def test_with_no_active_project_and_no_root_document_it_stays_quiet(self):
        # Interrupting with a question the hook cannot answer on its own is
        # worse than saying nothing.
        self.sub("proyectos/radar")
        self.compact()
        _, out, _ = self.stop()
        self.assertIsNone(out)

    def test_a_single_project_root_still_gets_asked(self):
        self.handoff(self.project)
        self.compact()
        _, out, _ = self.stop()
        self.assertEqual(out["decision"], "block")


class TestLoad(Base):
    def setUp(self):
        super().setUp()
        self.sub("proyectos/radar", body="## State\ncanary xylophone-7731\n")
        self.sub("proyectos/instrumentos")

    def test_it_prints_the_handoff_with_its_wrapper(self):
        p = self.cli("load", "radar")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("xylophone-7731", p.stdout)
        self.assertIn("MEMORY MODE", p.stdout)
        self.assertIn("baton-handoff", p.stdout)

    def test_it_marks_the_project_as_active(self):
        self.cli("load", "radar")
        found = projects.discover(self.project)
        self.assertEqual(projects.read_active(self.project, found).rel, "proyectos/radar")

    def test_an_exact_name_beats_a_substring(self):
        # With `radar` and `radar-dos`, typing "radar" is not ambiguous: it names
        # one of them exactly. Treating it as ambiguous would make a project
        # unreachable by its own name.
        self.sub("proyectos/radar-dos")
        p = self.cli("load", "radar")
        self.assertEqual(p.returncode, 0, p.stderr)
        found = projects.discover(self.project)
        self.assertEqual(projects.read_active(self.project, found).rel, "proyectos/radar")

    def test_an_ambiguous_name_loads_nothing(self):
        self.sub("proyectos/radar-dos")
        p = self.cli("load", "rada")
        self.assertEqual(p.returncode, 3)
        self.assertIn("radar-dos", p.stderr)
        found = projects.discover(self.project)
        self.assertIsNone(projects.read_active(self.project, found))

    def test_an_unknown_name_lists_what_exists(self):
        p = self.cli("load", "nada")
        self.assertEqual(p.returncode, 3)
        self.assertIn("instrumentos", p.stderr)

    def test_loading_the_root_clears_the_activation(self):
        self.handoff(self.project)
        self.cli("load", "radar")
        p = self.cli("load", ".")
        self.assertEqual(p.returncode, 0, p.stderr)
        found = projects.discover(self.project)
        self.assertIsNone(projects.read_active(self.project, found))

    def test_freshness_only_counts_commits_that_touched_this_project(self):
        # Spec 8: `git -C <project>` with the pathspec `.` scopes the count to
        # that folder. Without it, in a monorepo every project's handoff would
        # look stale the moment any other project got a commit -- and a notice
        # that always fires is one the model learns to ignore.
        self.init_git()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "todo")
        head = self.git("rev-parse", "--short", "HEAD").stdout.strip()
        radar_doc = self.project / "proyectos" / "radar" / ".baton" / "HANDOFF.md"
        radar_doc.write_text(radar_doc.read_text(encoding="utf-8").replace(
            "commit: abc1234", f"commit: {head}"), encoding="utf-8")
        (self.project / "proyectos" / "instrumentos" / "otro.txt").write_text(
            "cambio ajeno\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "cambio en el otro proyecto")

        p = self.cli("load", "radar")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("new commits", p.stdout)

    def test_it_names_the_paths_neither_the_project_nor_the_root_has(self):
        self.lose("proyectos/radar")
        p = self.cli("load", "radar")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Cited paths that no longer exist: lib/gone.py.", p.stdout)

    def test_a_load_cut_short_is_not_recorded(self):
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location(
            "baton_cli_load", REPO_ROOT / "scripts" / "baton.py")
        cli = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cli   # its dataclass looks itself up there
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(cli)
        with mock.patch.object(cli.gitinfo, "missing_notice", side_effect=RuntimeError("cut short")), \
                mock.patch.dict(os.environ, clean_env(), clear=True), \
                self.assertRaisesRegex(RuntimeError, "cut short"):
            cli.main(["load", "radar", "--cwd", str(self.project)])
        self.assertNotIn("already been delivered", self.cli("load", "radar").stdout)

    def test_the_second_load_says_it_is_a_repeat(self):
        self.cli("load", "radar")
        p = self.cli("load", "radar")
        self.assertIn("already been delivered", p.stdout)


class TestWriteTarget(Base):
    def draft(self, where, text="## State\nwhere we are, concretely\n"):
        d = where / ".baton" / "local"
        d.mkdir(parents=True, exist_ok=True)
        (d / "draft.md").write_text(text, encoding="utf-8")

    def test_it_writes_into_the_active_project(self):
        radar = self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        self.cli("load", "radar")
        self.draft(radar)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(str(radar), p.stdout)
        self.assertIn("where we are, concretely",
                      (radar / ".baton" / "HANDOFF.md").read_text(encoding="utf-8"))

    def test_even_a_single_project_is_asked_about(self):
        # Being the only project on disk is not evidence that THIS handoff is
        # that project's. At the root, working on a folder that has no handoff
        # yet, the count would send its content over the one project that does.
        radar = self.sub("proyectos/radar")
        before = (radar / ".baton" / "HANDOFF.md").read_text(encoding="utf-8")
        self.draft(self.project)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, 3)
        self.assertEqual((radar / ".baton" / "HANDOFF.md").read_text(encoding="utf-8"), before)

    def test_a_root_with_its_own_handoff_is_ambiguous_too(self):
        self.handoff(self.project)
        self.sub("proyectos/radar")
        self.draft(self.project)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, 3)

    def test_with_projects_and_none_active_it_refuses_and_lists_them(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        self.draft(self.project)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, 3)
        self.assertIn("radar", p.stderr)
        self.assertIn("instrumentos", p.stderr)

    def test_an_explicit_project_bootstraps_a_folder_with_no_handoff(self):
        self.sub("proyectos/radar")
        nuevo = self.project / "proyectos" / "nuevo"
        nuevo.mkdir(parents=True)
        self.draft(nuevo)
        p = self.cli("write", "--mode", "memory", "--project", "proyectos/nuevo")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((nuevo / ".baton" / "HANDOFF.md").is_file())

    def test_a_typo_does_not_found_a_project_in_a_folder_nobody_made(self):
        self.sub("proyectos/radar")
        self.draft(self.project)
        p = self.cli("write", "--mode", "memory", "--project", "proyectos/nuevoo")
        self.assertEqual(p.returncode, 3)
        self.assertFalse((self.project / "proyectos" / "nuevoo").exists())

    def test_a_single_project_root_is_unaffected(self):
        self.draft(self.project)
        p = self.cli("write", "--mode", "memory")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.project / ".baton" / "HANDOFF.md").is_file())

    def test_context_reports_the_target_project(self):
        radar = self.sub("proyectos/radar")
        self.cli("load", "radar")
        p = self.cli("context")
        self.assertIn(str(radar), p.stdout)


class TestColdStart(Base):
    """The two failures the manual acceptance run in SECOP found.

    A session opened INSIDE a project folder, under a root that is a root only
    because it has `.claude`, with no handoff anywhere yet.
    """

    def deep_cli(self, where, *args):
        """Like self.cli, but standing in `where` -- the whole point here is
        that the session's directory is not the root."""
        import subprocess
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "baton.py"), *args],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=str(where), timeout=60,
            env={**os.environ, "LC_ALL": "C"})

    def setUp(self):
        super().setUp()
        (self.project / ".claude").mkdir(exist_ok=True)
        self.radar = self.project / "proyectos" / "radar-licitaciones-secop"
        self.radar.mkdir(parents=True)
        (self.project / "proyectos" / "instrumentos-control").mkdir(parents=True)

    def draft(self, where):
        d = where / ".baton" / "local"
        d.mkdir(parents=True, exist_ok=True)
        (d / "draft.md").write_text("## State\ntrabajo del radar\n", encoding="utf-8")

    def test_project_can_be_named_by_its_folder_name(self):
        # `--project proyectos/radar-licitaciones-secop` worked, the bare name
        # did not -- while the index and `load` both take the name. That
        # contradiction is what blocked the first real session.
        self.draft(self.radar)
        p = self.cli("write", "--mode", "memory", "--project", "radar-licitaciones-secop")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.radar / ".baton" / "HANDOFF.md").is_file())

    def test_context_answers_for_a_project_that_does_not_exist_yet(self):
        # The skill asks for the context first. If only `write` accepted a new
        # project, the cold start would die on the first command, before there
        # was even a draft path to answer with.
        p = self.deep_cli(self.radar, "context", "--project", "radar-licitaciones-secop")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(str(self.radar / ".baton" / "local" / "draft.md"), p.stdout)

    def test_a_relative_path_survives_the_draft_moving_the_root(self):
        # Found on the first real run: `context` took
        # `proyectos/radar-licitaciones-secop` and `write` refused the very same
        # string, because by then the root had moved down onto that folder. Both
        # commands have to resolve one string to one folder.
        ctx = self.deep_cli(self.radar, "context",
                            "--project", "proyectos/radar-licitaciones-secop")
        self.assertEqual(ctx.returncode, 0, ctx.stderr)
        self.draft(self.radar)          # this is what moves the root
        p = self.deep_cli(self.radar, "write", "--mode", "memory",
                          "--project", "proyectos/radar-licitaciones-secop")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.radar / ".baton" / "HANDOFF.md").is_file())

    def test_the_flag_survives_the_draft_moving_the_root(self):
        # The real cold-start sequence: context --project, write the draft, then
        # write --project. Creating the draft creates `.baton/`, which IS a root
        # marker, so by the second command the root has moved down to the folder
        # that was named. The flag has to keep meaning the same thing.
        ctx = self.deep_cli(self.radar, "context", "--project", "radar-licitaciones-secop")
        self.assertEqual(ctx.returncode, 0, ctx.stderr)
        self.draft(self.radar)          # this is what moves the root
        p = self.deep_cli(self.radar, "write", "--mode", "memory",
                          "--project", "radar-licitaciones-secop")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.radar / ".baton" / "HANDOFF.md").is_file())

    def test_an_ambiguous_folder_name_creates_nothing(self):
        (self.project / "otros" / "radar-licitaciones-secop").mkdir(parents=True)
        self.draft(self.project)
        p = self.cli("write", "--mode", "memory", "--project", "radar-licitaciones-secop")
        self.assertEqual(p.returncode, 3)
        self.assertIn("otros/radar-licitaciones-secop", p.stderr)
        self.assertFalse((self.radar / ".baton" / "HANDOFF.md").exists())

    def test_a_cold_start_from_inside_a_subfolder_asks(self):
        # It used to claim the root in silence, which is how SECOP ended up with
        # a .baton/ that had to be deleted by hand.
        self.draft(self.project)
        p = self.deep_cli(self.radar, "write", "--mode", "memory")
        self.assertEqual(p.returncode, 3)
        self.assertIn("proyectos/radar-licitaciones-secop", p.stderr)
        self.assertIn("--project .", p.stderr)
        self.assertFalse((self.project / ".baton" / "HANDOFF.md").exists())

    def test_context_asks_too_so_the_question_comes_before_the_drafting(self):
        p = self.deep_cli(self.radar, "context")
        self.assertEqual(p.returncode, 3)
        self.assertIn("--project", p.stderr)

    def test_at_the_root_itself_it_still_writes_without_asking(self):
        self.draft(self.project)
        p = self.deep_cli(self.project, "write", "--mode", "memory")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.project / ".baton" / "HANDOFF.md").is_file())

    def test_a_cold_root_is_told_a_subfolder_may_be_the_target(self):
        # The fifth destination case, found by tracing the SECOP workflow: the
        # session sits at a root that has no handoff and no project yet, and the
        # work was in a subfolder. `context` used to answer as if this were a
        # plain repo, so a bare /baton planted the root's handoff in silence --
        # the one-handoff-for-two-projects failure, back in through the door
        # marked "first time". It still resolves to the root (a plain repo must
        # not grow a question), but it says so, and says what to ask.
        p = self.deep_cli(self.project, "context")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("subfolder", p.stdout)
        self.assertIn("--project", p.stdout)

    def test_the_cold_root_hint_is_gone_once_the_root_has_a_handoff(self):
        self.handoff(self.project)
        p = self.deep_cli(self.project, "context")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("subfolder", p.stdout)

    def test_naming_the_root_explicitly_gets_no_hint(self):
        # `--project .` IS the answer to that question; asking it again would
        # send the model round in a loop.
        p = self.deep_cli(self.project, "context", "--project", ".")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("subfolder", p.stdout)

    def test_standing_in_a_folder_beats_being_the_only_project(self):
        # radar is the only project with a handoff, but the session is standing
        # in a different folder. Picking radar there is the SECOP failure in
        # reverse: one project's handoff written over another's home.
        #
        # Asked through `context`, which is the real sequence: the skill resolves
        # the target before any draft exists. (Writing the draft first would move
        # the answer, since `.baton/` is itself a root marker.)
        self.handoff(self.radar)
        otro = self.project / "proyectos" / "instrumentos-control"
        p = self.deep_cli(otro, "context")
        self.assertEqual(p.returncode, 3)
        self.assertIn("instrumentos-control", p.stderr)
        self.assertNotIn("radar", p.stdout)

    def test_with_the_root_already_enabled_a_subfolder_writes_to_the_root(self):
        # Nothing to ask here: the root's handoff exists, so that is where a
        # session below it belongs. This is the ordinary repo case and it must
        # not have grown a question.
        self.handoff(self.project)
        self.draft(self.project)
        p = self.deep_cli(self.radar, "write", "--mode", "memory")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("trabajo del radar",
                      (self.project / ".baton" / "HANDOFF.md").read_text(encoding="utf-8"))


class TestDoctor(Base):
    def test_it_lists_the_projects_and_the_active_one(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        self.cli("load", "radar")
        p = self.cli("doctor")
        self.assertIn("proyectos/radar", p.stdout)
        self.assertIn("proyectos/instrumentos", p.stdout)
        self.assertIn("active", p.stdout.lower())

    def test_it_says_how_deep_it_looked(self):
        p = self.cli("doctor")
        self.assertIn("depth 2", p.stdout)

    def test_it_warns_when_the_scan_hit_its_cap(self):
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "baton.json").write_text(
            '{"discovery": {"max_dirs": 50}}', encoding="utf-8")
        for i in range(60):
            (self.project / f"vacia{i}").mkdir()
        p = self.cli("doctor")
        self.assertIn("limit", p.stdout.lower())


class TestWritableTarget(Base):
    """Where a handoff may be written without asking anybody.

    One rule for the CLI and the unattended hooks: a hook cannot ask, so the
    cases where the CLI would ask have to come back as "do not write".
    """

    def target(self, here=None):
        found = projects.discover(self.project)
        root_enabled = storage.Paths(self.project).document.is_file()
        return projects.writable_target(self.project, found, here or self.project,
                                        root_enabled)

    def test_a_root_with_no_projects_is_the_root(self):
        self.assertEqual(self.target(), (projects.Target(self.project), "root"))

    def test_two_projects_and_none_active_is_ambiguous(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        self.assertEqual(self.target(), (None, "ambiguous"))

    def test_a_root_with_its_own_handoff_and_one_project_is_ambiguous(self):
        # The case that "active, else the root" gets wrong: the root's handoff
        # being there says nothing about which project this session worked on.
        self.handoff(self.project)
        self.sub("proyectos/radar")
        self.assertEqual(self.target(), (None, "ambiguous"))

    def test_the_active_project_is_the_target(self):
        self.sub("proyectos/radar")
        self.sub("proyectos/instrumentos")
        found = projects.discover(self.project)
        radar = [p for p in found.projects if p.rel == "proyectos/radar"][0]
        projects.set_active(self.project, radar, session="s")
        self.assertEqual(self.target(), (projects.Target(self.project, radar), "active"))

    def test_below_a_root_without_its_own_handoff_it_asks_where(self):
        here = self.project / "carpeta nueva"
        here.mkdir()
        self.assertEqual(self.target(here), (None, "ask_where"))

    def test_the_active_project_wins_over_asking_where(self):
        self.sub("proyectos/radar")
        found = projects.discover(self.project)
        projects.set_active(self.project, found.projects[0], session="s")
        here = self.project / "carpeta nueva"
        here.mkdir()
        self.assertEqual(self.target(here),
                         (projects.Target(self.project, found.projects[0]), "active"))


class TestClearAfterCompaction(Base):
    """A compaction that wrote the ACTIVE sub-project's handoff offers «New
    session»: that /clear continues the project, once. Every other /clear
    forgets it, as before."""

    BODY = ("## Blockers\n1. the staging key is missing\n2. A or B?\n\n"
            "## Next step\nfinish pay.ts:40\n\n## State\nmigration halfway\n")

    def setUp(self):
        super().setUp()
        self.init_git()
        self.sub("alfa")
        self.sub("beta")

    def hook(self, event, name, session="s1", **extra):
        return self.run_hook_text(event, self.payload(name, session_id=session, **extra))

    def load(self, name="alfa"):
        p = self.cli("load", name)
        self.assertEqual(p.returncode, 0, p.stderr)

    def compaction(self, session="s1", block=True, **extra):
        self.hook("pre-compact", "PreCompact", session=session, trigger="auto", **extra)
        tag = output.COMPACTION_TAG
        summary = "summary\n" + (f'<{tag} mode="memory">\n{self.BODY}</{tag}>\n' if block else "")
        self.hook("post-compact", "PostCompact", session=session, trigger="auto",
                  compact_summary=summary, **extra)

    def clear(self, session="s2", **extra):
        rc, out, err = self.hook("session-start", "SessionStart", session=session,
                                 source="clear", **extra)
        self.assertEqual(rc, 0, err)
        return json.loads(out) if out.strip() else None

    def panel(self, session="s2"):
        p = self.cli("panel", "--json", "--session", session)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def mark(self):
        return projects.keep_path(self.project)

    def active(self):
        return projects.read_active(self.project, projects.discover(self.project))

    def test_the_kept_project_s_paths_are_looked_for_at_the_root_too(self):
        self.load()
        self.compaction()
        self.lose("alfa")
        self.assertIn("Cited paths that no longer exist: lib/gone.py.", self.context(self.clear()))

    # -- the chain ---------------------------------------------------------------
    def test_load_compact_clear_continues_the_project_with_its_handoff(self):
        self.hook("session-start", "SessionStart", source="startup", baton_mod=True)
        self.load()
        self.compaction(baton_mod=True)
        self.assertTrue(self.mark().is_file())

        out = self.clear(baton_mod=True)
        text = self.context(out)
        self.assertIn("finish pay.ts:40", text, "alfa's handoff, the one the compaction wrote")
        self.assertIn('source="alfa"', text)
        self.assertNotIn("<baton-index", text,
                         "the index says no project was loaded: not with one that is")
        self.assertNotIn("systemMessage", out, "the mod shows it instead")
        self.assertEqual(self.active().rel, "alfa")

        panel = self.panel()
        self.assertEqual(panel["project"]["name"], "alfa")
        self.assertEqual(panel["state"], "normal")
        blockers = panel["handoff"]["sections"][0]
        self.assertEqual((blockers["slug"], blockers["items"]),
                         ("blockers", ["1. the staging key is missing", "2. A or B?"]))
        self.assertEqual([o["name"] for o in panel["others"]], ["beta"])

    def test_without_the_mod_the_receipt_shows_the_project_kept(self):
        self.load()
        self.compaction()
        out = self.clear()
        self.assertIn("finish pay.ts:40", self.context(out))
        self.assertIn("the staging key is missing", out["systemMessage"])

    def test_the_mark_is_consumed_once(self):
        self.load()
        self.compaction()
        self.clear()
        self.assertFalse(self.mark().exists())
        out = self.clear(session="s3")
        self.assertIsNone(self.active())
        self.assertIn("<baton-index", self.context(out))
        self.assertIsNone(self.panel(session="s3")["project"])

    # -- every other /clear ------------------------------------------------------
    def test_an_ordinary_clear_still_clears(self):
        self.load()
        out = self.clear()
        self.assertIsNone(self.active())
        self.assertIn("<baton-index", self.context(out))
        self.assertNotIn("finish pay.ts:40", self.context(out))

    def test_an_expired_mark_is_ignored_and_removed(self):
        self.load()
        self.compaction()
        data = json.loads(self.mark().read_text(encoding="utf-8"))
        data["at"] = (datetime.now(timezone.utc) - timedelta(hours=13)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        self.mark().write_text(json.dumps(data), encoding="utf-8")
        self.clear()
        self.assertIsNone(self.active())
        self.assertFalse(self.mark().exists())

    def test_a_mark_from_the_future_or_garbage_is_ignored(self):
        later = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for garbage in ("{broken", "[1]", json.dumps({"project": "alfa"}),
                        json.dumps({"project": "alfa", "at": later}),
                        json.dumps({"project": 5, "at": storage.now_utc()})):
            with self.subTest(garbage=garbage):
                self.load()
                self.mark().parent.mkdir(parents=True, exist_ok=True)
                self.mark().write_text(garbage, encoding="utf-8")
                self.clear()
                self.assertIsNone(self.active())
                self.assertFalse(self.mark().exists())

    def test_a_mark_for_a_project_no_longer_active_is_ignored(self):
        self.load()
        self.compaction()
        self.load("beta")
        self.clear()
        self.assertIsNone(self.active())

    def test_a_new_session_discards_the_mark(self):
        self.load()
        self.compaction()
        self.hook("session-start", "SessionStart", session="s9", source="startup")
        self.assertFalse(self.mark().exists())
        self.load()
        self.clear()
        self.assertIsNone(self.active())

    def test_a_resume_keeps_the_mark_for_the_clear_that_follows(self):
        self.load()
        self.compaction()
        self.hook("session-start", "SessionStart", source="resume")
        self.assertTrue(self.mark().exists())
        self.clear()
        self.assertEqual(self.active().rel, "alfa")

    def test_with_clear_out_of_inject_on_it_clears_as_before(self):
        # Keeping a project the new session was never told about would send the
        # next unattended handoff where nobody is looking.
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "baton.json").write_text(
            json.dumps({"inject_on": ["startup", "resume", "compact"]}), encoding="utf-8")
        self.load()
        self.compaction()
        self.clear()
        self.assertIsNone(self.active())
        self.assertFalse(self.mark().exists())

    # -- who leaves a mark ---------------------------------------------------------
    def test_a_compaction_that_did_not_write_leaves_no_mark(self):
        self.load()
        self.compaction(block=False)
        self.assertFalse(self.mark().exists())
        self.clear()
        self.assertIsNone(self.active())

    def test_a_compaction_at_a_plain_root_leaves_no_mark(self):
        for rel in ("alfa", "beta"):
            shutil.rmtree(self.project / rel)
        self.handoff(self.project)
        self.compaction()
        self.assertFalse(self.mark().exists())


if __name__ == "__main__":
    import unittest
    unittest.main()
