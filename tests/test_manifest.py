"""The two manifests have to agree on the version, and the skill is the only way in.

`plugin.json` is what the installed plugin reports; `marketplace.json` is what
`claude plugin update` reads to decide there is something new. Bumping only the
first ships a release nobody can install: the code changes, the marketplace still
says 0.3.2, and the update is a no-op with no error anywhere.

Same reasoning as the README test count: remove the possibility, not the symptom.
"""
import json
import re
import sys
import unittest

from tests.helpers import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT))
from lib import output  # noqa: E402

MANIFEST = REPO_ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE = REPO_ROOT / ".claude-plugin" / "marketplace.json"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestManifests(unittest.TestCase):
    def test_both_are_valid_json_objects(self):
        for path in (MANIFEST, MARKETPLACE):
            with self.subTest(file=path.name):
                self.assertIsInstance(_load(path), dict)

    def test_the_marketplace_lists_the_plugin_once(self):
        entries = [p for p in _load(MARKETPLACE)["plugins"]
                   if p["name"] == _load(MANIFEST)["name"]]
        self.assertEqual(len(entries), 1)

    def test_the_version_is_the_same_in_both(self):
        plugin = _load(MANIFEST)
        entry = next(p for p in _load(MARKETPLACE)["plugins"]
                     if p["name"] == plugin["name"])
        self.assertEqual(entry["version"], plugin["version"],
                         "marketplace.json says {}, plugin.json says {}: "
                         "`claude plugin update` would not pick the release up"
                         .format(entry["version"], plugin["version"]))

    def test_the_version_looks_like_a_version(self):
        parts = _load(MANIFEST)["version"].split(".")
        self.assertEqual(len(parts), 3)
        for part in parts:
            self.assertTrue(part.isdigit(), f"not a number: {part!r}")


class TestTheSkill(unittest.TestCase):
    """`/baton` is the skill, and the skill arrives with the context in it."""

    TEXT = (REPO_ROOT / "skills" / "baton" / "SKILL.md").read_text(encoding="utf-8")

    def test_the_skill_is_the_only_entry_point(self):
        self.assertFalse((REPO_ROOT / "commands" / "baton.md").exists())
        for piece in ("context --inject", "--draft -", "<<'BATON_DRAFT'", "$ARGUMENTS"):
            self.assertIn(piece, self.TEXT)

    def test_only_the_context_runs_while_it_loads(self):
        # Claude Code runs every !`...` of a skill, wherever it is.
        self.assertEqual(re.findall(r"^.*!`.*$", self.TEXT, re.M), [
            '!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" context --inject`'])

    def test_the_example_teaches_no_section_name(self):
        # Copied into a project in another language, the heading is rejected.
        for language in ("en", "es"):
            for name in output.load_strings(language)["sections"].values():
                self.assertNotIn(f"## {name}\n", self.TEXT)


if __name__ == "__main__":
    unittest.main()
