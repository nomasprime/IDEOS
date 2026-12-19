"""Exercise the repository skill contract using CAO's installed Python and validators."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROLE = Path(__file__).resolve().parents[1]


class SkillContractTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ideos-skill-contract-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.skills = self.root / "skills"
        self.skills.mkdir()
        cao = shutil.which("cao")
        self.assertIsNotNone(cao, "Install CAO to run its skill validators")
        self.python = Path(Path(cao).read_text().splitlines()[0][2:])
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("CAO_")}
        self.env.update(HOME=str(self.root), CAO_HOME_DIR=str(self.root / "cao"),
                        CODEX_HOME=str(self.root / "codex"), PYTHONDONTWRITEBYTECODE="1")

    def errors(self, root=None):
        code = "from validate_skills import validate; import json, sys; print(json.dumps(validate(sys.argv[1])))"
        result = subprocess.run([str(self.python), "-c", code, str(root or self.skills)],
                                cwd=ROLE / "tests", env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def skill(self, name="ideos-test", description="Test skill", body="Instructions"):
        folder = self.skills / name
        folder.mkdir(exist_ok=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}\n")
        return folder

    def test_every_repository_skill_passes(self):
        self.assertEqual(self.errors(ROLE / "files/skills"), [])

    def test_empty_source_and_gitkeep_pass(self):
        self.assertEqual(self.errors(), [])
        (self.skills / ".gitkeep").touch()
        self.assertEqual(self.errors(), [])

    def test_valid_skill_at_all_limits_with_existing_installed_references(self):
        name = "ideos-" + "a" * 58
        body = f"Read `~/.local/share/ideos/cao/skills/{name}/checklist.md`.\n" + "line\n" * 499
        folder = self.skill(name=name, description="d" * 1024, body=body)
        (folder / "checklist.md").write_text("Checklist")
        self.assertEqual(self.errors(), [])

    def test_cao_validation_rejects_missing_or_mismatched_metadata(self):
        folder = self.skills / "ideos-test"
        folder.mkdir()
        self.assertTrue(self.errors())
        (folder / "SKILL.md").write_text("---\nname: ideos-other\ndescription: Test\n---\nBody")
        self.assertIn("does not match", "\n".join(self.errors()))

    def test_each_agent_skills_limit_is_enforced(self):
        for kwargs, code in [({"name": "ideos-Upper"}, "skill.name_pattern"),
                             ({"name": "ideos-" + "a" * 59}, "skill.name_length"),
                             ({"description": "d" * 1025}, "skill.description_length"),
                             ({"body": "line\n" * 501}, "skill.body_length")]:
            with self.subTest(code=code):
                folder = self.skill(**kwargs)
                self.assertIn(code, "\n".join(self.errors()))
                shutil.rmtree(folder)

    def test_requires_ideos_names(self):
        self.skill(name="other-skill")
        self.assertIn("ideos-", "\n".join(self.errors()))

    def test_rejects_root_nested_and_dangling_symlinks(self):
        folder = self.skill()
        for location, target in [(self.skills / "ideos-link", folder),
                                 (folder / "nested/link", folder / "SKILL.md"),
                                 (folder / "dangling", self.root / "missing")]:
            with self.subTest(location=location):
                location.parent.mkdir(exist_ok=True)
                location.symlink_to(target)
                self.assertIn("symlink", "\n".join(self.errors()))
                location.unlink()

    def test_all_installed_references_must_exist_in_the_same_skill(self):
        for reference in ["ideos-test/missing.md", "ideos-test/../../outside",
                          "ideos-other/checklist.md"]:
            with self.subTest(reference=reference):
                self.skill(body=f"Read `~/.local/share/ideos/cao/skills/{reference}`.")
                self.assertIn("installed path", "\n".join(self.errors()))

    def test_checks_every_reference(self):
        folder = self.skill(body="Read [checklist](~/.local/share/ideos/cao/skills/ideos-test/checklist.md), "
                                 "then ~/.local/share/ideos/cao/skills/ideos-test/missing.md.")
        (folder / "checklist.md").touch()
        self.assertIn("missing.md", "\n".join(self.errors()))

    def test_home_variable_absolute_and_markdown_paths_are_checked(self):
        for prefix in ["~", "$HOME", "${HOME}", "/home/example"]:
            with self.subTest(prefix=prefix):
                path = prefix + "/.local/share/ideos/cao/skills/ideos-test/checklist.md"
                folder = self.skill(body=f"Read [{path}]({path}), then `{path}`.")
                self.assertIn("installed path", "\n".join(self.errors()))
                (folder / "checklist.md").touch()
                self.assertEqual(self.errors(), [])
                (folder / "checklist.md").unlink()

    def test_resource_reference_to_excluded_gitkeep_fails(self):
        folder = self.skill(body="Read `~/.local/share/ideos/cao/skills/ideos-test/.gitkeep`.")
        (folder / ".gitkeep").touch()
        self.assertIn("installed path", "\n".join(self.errors()))
