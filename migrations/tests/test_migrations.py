"""Temporary-account integration tests; providers are always stubs.

Run with the Ansible controller's Python (PyYAML required):
    python3 -m unittest discover -s migrations/tests -v
Requires ansible-playbook and an installed CAO uv tool, but never runs bootstrap.
"""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

from migrations.files import remove_addy_skills

REPO = Path(__file__).resolve().parents[2]
MIGRATION = "2026-12-12-addy-skills"
HERDR_MIGRATION = "2026-12-18-herdr-app"
SCRIPT = REPO / "migrations/files/remove_addy_skills.py"
ANSIBLE = Path(sys.executable).parent / "ansible-playbook"


class MigrationTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ideos-migrations-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "home with spaces"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        cao = shutil.which("cao")
        self.assertIsNotNone(cao, "Install the CAO uv tool to run these tests")
        self.cao_python = Path(Path(cao).read_text().splitlines()[0][2:])
        self.assertTrue(self.cao_python.is_file())
        self.facts = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin",
                      "CAO_HOME_DIR": str(self.home / "custom cao"),
                      "CODEX_HOME": str(self.home / "custom codex"),
                      "CLAUDE_CONFIG_DIR": str(self.home / "custom claude"),
                      "XDG_STATE_HOME": str(self.home / "custom state")}
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("CAO_", "CODEX_", "CLAUDE_", "ANSIBLE_"))}
        self.env.update(self.facts, PYTHONDONTWRITEBYTECODE="1", ANSIBLE_NOCOLOR="1",
                        ANSIBLE_HOME=str(self.root / "ansible"),
                        ANSIBLE_LOCAL_TEMP=str(self.root / "local"),
                        ANSIBLE_REMOTE_TEMP=str(self.root / "remote"))
        # Isolate historical migrations from later migrations' role prerequisites.
        # The stock-profile suite uses this same runner with its own migration set.
        self.migration_repo = self.root / "migration repo"
        shutil.copytree(REPO / "tasks", self.migration_repo / "tasks")
        shutil.copytree(REPO / "migrations/files", self.migration_repo / "migrations/files")
        for name in (MIGRATION, HERDR_MIGRATION):
            shutil.copyfile(REPO / "migrations" / (name + ".yml"),
                            self.migration_repo / "migrations" / (name + ".yml"))
        self.runner = self.migration_repo / "tasks/migrations.yml"
        shutil.copytree(REPO / "lookup_plugins", self.root / "lookup_plugins")
        self.config = self.root / "ansible.cfg"
        self.config.write_text("[defaults]\nretry_files_enabled = False\n")
        self.env["ANSIBLE_CONFIG"] = str(self.config)
        self.old = self.home / ".local/share/ideos/agent-skills"
        self.marker = Path(self.facts["XDG_STATE_HOME"]) / "ideos/migrations" / (MIGRATION + ".done")
        self.stub("uv", "import sys\nassert sys.argv[1:] == ['tool', 'dir']\n"
                  f"print({str(self.cao_python.parent.parent.parent)!r})\n")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n" + body)
        path.chmod(0o755)

    def run_runner(self, *flags, success=True, tasks=None, groups=()):
        post_tasks = copy.deepcopy(yaml.safe_load((REPO / "hosts.yml").read_text())[0]["post_tasks"])
        post_tasks[0]["ansible.builtin.include_tasks"]["file"] = str(self.runner)
        play = [{"hosts": "fixture", "gather_facts": False,
                 "vars": {"ansible_env": self.facts,
                          "ansible_python_interpreter": sys.executable,
                          "brew": {"prefix": str(self.root)}},
                 "post_tasks": tasks or post_tasks}]
        playbook = self.root / "play.yml"
        playbook.write_text(yaml.safe_dump(play))
        inventory = self.root / "inventory"
        inventory.write_text("fixture\n" + "".join(f"[{group}]\nfixture\n" for group in groups))
        result = subprocess.run([str(ANSIBLE), "-i", str(inventory), "-c", "local", str(playbook), *flags],
                                cwd=self.root, env=self.env, text=True, capture_output=True, timeout=90)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, output)
        return output

    def snapshot(self):
        return {str(p.relative_to(self.home)): ("link", os.readlink(p)) if p.is_symlink()
                else ("directory", p.stat().st_mode) if p.is_dir()
                else ("file", p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.home.rglob("*")}

    def put(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))

    def paired(self):
        self.put(self.old / "status.json", {"status": "ready", "revision": "a" * 40})
        self.put(self.old / "retired-skills/edited/SKILL.md", "Retained local edits")
        self.put(self.old / "retired-skills/.hidden", "Also retained")
        self.put(self.home / ".agents/.skill-lock.json", {"skills": {"mine": {"source": "me/mine"}}})
        self.put(self.home / ".agents/skills/mine/SKILL.md", "Keep my skill")
        self.put(Path(self.facts["CODEX_HOME"]) / "cao-writable.config.toml", "Keep this profile")
        for provider, var, market in [("claude", "CLAUDE_CONFIG_DIR", "addy-agent-skills"),
                                      ("codex", "CODEX_HOME", "agent-skills")]:
            key = "id" if provider == "claude" else "pluginId"
            self.put(Path(self.facts[var]) / "registrations.json", {
                "plugins": [{key: "agent-skills@" + market, "scope": "user"},
                            {key: "unrelated@other", "scope": "user"}],
                "marketplaces": [{"name": market, "path": str(self.old / "versions" / ("a" * 40)),
                                  "marketplaceSource": {"source": str(self.old / "versions" / ("a" * 40) / "plugins/agent-skills")}},
                                 {"name": "other", "path": "/unrelated"}]})
            self.stub(provider, (REPO / "migrations/tests/provider_stub.py").read_text())
        for directory in ["agent-store", "agent-context"]:
            for name in ["code_supervisor", "developer", "reviewer"]:
                self.put(Path(self.facts["CAO_HOME_DIR"]) / directory / (name + ".md"),
                         "Check that ~/.local/share/ideos/agent-skills/status.json is ready at the assigned revision.")
        self.put(Path(self.facts["CAO_HOME_DIR"]) / "agent-store/mine.md", "Keep my agent")

    def verify_stock(self):
        code = """from importlib import resources
from cli_agent_orchestrator.utils.agent_profiles import _read_agent_profile_source
for name in ('code_supervisor', 'developer', 'reviewer'):
    assert _read_agent_profile_source(name) == (resources.files('cli_agent_orchestrator.agent_store') / (name + '.md')).read_text()
print('All three loaded profile texts match packaged built-ins')
"""
        result = subprocess.run([str(self.cao_python), "-c", code], cwd=self.home,
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_paired_plugins_retirement_profiles_and_unrelated_state(self):
        self.paired()
        keep = [p for p in self.home.rglob("*") if p.is_file() and
                (p.name in ("cao-writable.config.toml", ".skill-lock.json", "mine.md") or "mine" in p.parts)]
        before = {p: p.read_bytes() for p in keep}
        self.run_runner()
        self.assertTrue(self.marker.is_file())
        self.assertFalse(self.old.exists())
        retired = self.home / ".local/share/ideos/retired-skills"
        self.assertEqual((retired / "edited/SKILL.md").read_text(), "Retained local edits")
        self.assertEqual((retired / ".hidden").read_text(), "Also retained")
        self.assertEqual({p: p.read_bytes() for p in keep}, before)
        for var in ["CLAUDE_CONFIG_DIR", "CODEX_HOME"]:
            data = json.loads((Path(self.facts[var]) / "registrations.json").read_text())
            self.assertEqual([m["name"] for m in data["marketplaces"]], ["other"])
            self.assertEqual(len(data["plugins"]), 1)
            self.assertIn("unrelated@other", data["plugins"][0].values())
        self.assertEqual(list((Path(self.facts["CAO_HOME_DIR"]) / "agent-context").iterdir()), [])
        self.verify_stock()
        before = self.snapshot()
        self.assertRegex(self.run_runner(), r"changed=0\s")
        self.assertEqual(self.snapshot(), before)

    def test_standalone_reports_owned_lock_copy_and_symlink_before_changes(self):
        self.paired()
        skill = self.home / ".agents/skills/older-skill"
        self.put(skill / "SKILL.md", "Edited standalone")
        self.put(self.home / ".agents/.skill-lock.json", {"skills": {
            "older-skill": {"source": "addyosmani/agent-skills", "skillFolderHash": "original"},
            "mine": {"source": "me/mine"}}})
        link = Path(self.facts["CLAUDE_CONFIG_DIR"]) / "skills/older-skill"
        link.parent.mkdir()
        link.symlink_to(skill)
        before = self.snapshot()
        output = self.run_runner(success=False)
        for text in ["Standalone", ".skill-lock.json", str(skill), str(link)]:
            self.assertIn(text, output)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.snapshot(), before)

    def test_provider_command_timeout_names_the_command(self):
        self.stub("codex", "import time\ntime.sleep(1)\nprint('{}')\n")
        command = "codex plugin marketplace list --json"
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(remove_addy_skills, "CLI_TIMEOUT_SECONDS", 0.1, create=True):
            with self.assertRaisesRegex(RuntimeError, command + " timed out after 0.1 seconds"):
                remove_addy_skills.cli(self.home, "codex", "plugin", "marketplace", "list", "--json")

    def test_codex_without_addy_marketplace_never_lists_plugins(self):
        self.paired()
        config = Path(self.facts["CODEX_HOME"]) / "registrations.json"
        data = json.loads(config.read_text())
        data["plugins"] = data["plugins"][1:]
        data["marketplaces"] = data["marketplaces"][1:]
        self.put(config, data)
        before = config.read_bytes()
        self.run_runner()
        self.assertTrue(self.marker.is_file())
        self.assertFalse(self.old.exists())
        self.assertEqual(config.read_bytes(), before)
        calls = [json.loads(line) for line in (self.home / "provider-calls.jsonl").read_text().splitlines()]
        self.assertEqual([call for call in calls if call[0] == "codex"],
                         [["codex", "plugin", "marketplace", "list", "--json"]] * 2)
        self.verify_stock()

    def test_missing_cli_with_configuration_fails_before_unregistration(self):
        self.paired()
        (self.bin / "codex").unlink()
        before = self.snapshot()
        output = self.run_runner(success=False)
        self.assertIn("codex CLI is missing", output)
        self.assertIn("registrations.json", output)
        self.assertFalse(self.marker.exists())
        # Inventory is allowed, but provider registrations and state must be intact
        after = self.snapshot()
        after.pop("provider-calls.jsonl", None)
        self.assertEqual(after, before)

    def test_existing_retirement_destination_preserves_both_folders(self):
        self.paired()
        destination = self.home / ".local/share/ideos/retired-skills/keep"
        self.put(destination, "Previous retirement")
        output = self.run_runner(success=False)
        self.assertIn("Retirement destination already exists", output)
        self.assertEqual(destination.read_text(), "Previous retirement")
        self.assertEqual((self.old / "retired-skills/edited/SKILL.md").read_text(), "Retained local edits")
        self.assertFalse(self.marker.exists())
        destination.unlink()
        destination.parent.rmdir()
        self.run_runner()
        self.assertTrue(self.marker.exists())

    def test_non_ideos_override_fails_and_lists_the_candidate(self):
        self.paired()
        cao = Path(self.facts["CAO_HOME_DIR"])
        override = self.home / "other agents/developer/agent.md"
        self.put(override, "My own developer profile")
        self.put(cao / "settings.json", {"agents": {"extra_dirs": [str(override.parent.parent)]}})
        output = self.run_runner(success=False)
        self.assertIn("CAO profile still overrides the built-in: developer", output)
        self.assertIn(str(override), output)
        self.assertEqual(override.read_text(), "My own developer profile")
        self.assertTrue(self.old.exists())
        self.assertFalse(self.marker.exists())
        self.assertFalse((cao / "agent-context/developer.md").exists())

    def test_interrupted_unregistration_resumes(self):
        self.paired()
        for var in ["CLAUDE_CONFIG_DIR", "CODEX_HOME"]:
            path = Path(self.facts[var]) / "registrations.json"
            data = json.loads(path.read_text())
            data["plugins"] = data["plugins"][1:]
            data["marketplaces"] = data["marketplaces"][1:]
            self.put(path, data)
        self.run_runner()
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.old.exists())
        self.verify_stock()

    def test_failed_uninstall_and_failed_postcheck_keep_state_and_no_marker(self):
        for fault in ["fail-uninstall", "keep-registration"]:
            with self.subTest(fault=fault):
                self.paired()
                self.put(self.home / fault, "")
                output = self.run_runner(success=False)
                self.assertIn("uninstall" if fault == "fail-uninstall" else "registrations remain", output)
                self.assertTrue(self.old.exists())
                self.assertFalse(self.marker.exists())
                (self.home / fault).unlink()

    def test_clean_accounts_with_default_and_empty_overrides(self):
        for blank in [False, True]:
            with self.subTest(blank=blank):
                for key in ["CAO_HOME_DIR", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_STATE_HOME"]:
                    self.facts.pop(key, None)
                    self.env.pop(key, None)
                    if blank:
                        self.facts[key] = ""
                        self.env[key] = ""
                marker = self.home / ".local/state/ideos/migrations" / (MIGRATION + ".done")
                self.run_runner()
                self.assertTrue(marker.is_file())
                marker.unlink()

    def test_missing_clis_with_unrelated_config_complete(self):
        for var in ["CLAUDE_CONFIG_DIR", "CODEX_HOME"]:
            self.put(Path(self.facts[var]) / "settings.json", {"keep": "unrelated"})
        self.run_runner()
        self.assertTrue(self.marker.is_file())
        for var in ["CLAUDE_CONFIG_DIR", "CODEX_HOME"]:
            self.assertEqual(json.loads((Path(self.facts[var]) / "settings.json").read_text()), {"keep": "unrelated"})

    def test_missing_claude_with_configuration_fails(self):
        self.paired()
        (self.bin / "claude").unlink()
        output = self.run_runner(success=False)
        self.assertIn("claude CLI is missing", output)
        self.assertFalse(self.marker.exists())
        self.assertTrue(self.old.exists())

    def test_check_and_tagged_paired_accounts_are_unchanged(self):
        self.paired()
        before = self.snapshot()
        for flags in [("--check",), ("--tags", "aws-cao"), ("--skip-tags", "install")]:
            with self.subTest(flags=flags):
                self.assertRegex(self.run_runner(*flags), r"changed=0\s")
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.marker.exists())

    def test_start_at_task_only_lists_pending_migrations(self):
        self.paired()
        before = self.snapshot()
        output = self.run_runner("--start-at-task", "run pending IDEOS migrations")
        self.assertIn("Pending migration: " + MIGRATION, output)
        self.assertIn("--start-at-task", output)
        self.assertRegex(output, r"changed=0\s")
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.snapshot(), before)

    def test_nested_profile_removal_cleans_only_empty_directories(self):
        self.paired()
        cao = Path(self.facts["CAO_HOME_DIR"])
        empty = []
        keep = []
        for directory in ["agent-store", "agent-context"]:
            for name in ["code_supervisor", "developer", "reviewer"]:
                profile = cao / directory / name / "agent.md"
                self.put(profile, "Check that ~/.local/share/ideos/agent-skills/status.json is ready")
                if name == "reviewer":
                    other = profile.parent / "notes.txt"
                    self.put(other, "Retain my notes")
                    keep.append(other)
                else:
                    empty.append(profile.parent)
        self.run_runner()
        self.assertTrue(self.marker.is_file())
        for folder in empty:
            self.assertFalse(folder.exists(), str(folder))
        for other in keep:
            self.assertEqual(other.read_text(), "Retain my notes")
            self.assertFalse((other.parent / "agent.md").exists())
        self.verify_stock()

    def test_configured_context_and_disabled_override(self):
        self.paired()
        cao = Path(self.facts["CAO_HOME_DIR"])
        context = self.home / "configured context"
        self.put(context / "developer.md", "Check that " + "~/.local/share/ideos/agent-skills/status.json is ready")
        override = self.home / "disabled profiles/developer.md"
        self.put(override, "Disabled local profile")
        self.put(cao / "settings.json", {"agents": {"dirs": {"cao_installed": str(context)},
                  "extra_dirs": [str(override.parent)], "disabled_dirs": [str(override.parent)]}})
        self.run_runner()
        self.assertFalse((context / "developer.md").exists())
        self.assertFalse((cao / "agent-context/developer.md").exists())
        self.assertEqual(override.read_text(), "Disabled local profile")
        self.verify_stock()

    def test_legacy_flat_profile_settings_are_checked(self):
        self.paired()
        override = self.home / "other agents/developer.md"
        self.put(override, "Personal developer")
        self.put(Path(self.facts["CAO_HOME_DIR"]) / "settings.json",
                 {"extra_agent_dirs": [str(override.parent)]})
        output = self.run_runner(success=False)
        self.assertIn(str(override), output)
        self.assertFalse(self.marker.exists())

    def test_orphaned_lock_entry_and_broken_claude_link_are_reported(self):
        self.put(self.home / ".agents/.skill-lock.json", {"skills": {"orphan": {"source": "addyosmani/agent-skills"}}})
        link = Path(self.facts["CLAUDE_CONFIG_DIR"]) / "skills/orphan"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.home / ".agents/skills/orphan")
        before = self.snapshot()
        output = self.run_runner(success=False)
        self.assertIn("skills.orphan", output)
        self.assertIn(str(link), output)
        self.assertEqual(self.snapshot(), before)

    def test_runner_orders_ids_retries_failure_and_marks_group_skips(self):
        fixture_repo = self.root / "runner repo"
        shutil.copytree(REPO / "tasks", fixture_repo / "tasks")
        self.runner = fixture_repo / "tasks/migrations.yml"
        # Create in reverse order, so only the runner's ID sort can produce the right order
        for name in ["2026-12-14-group", "2026-12-13-second", "2026-12-12-first"]:
            if name.endswith("group"):
                tasks = [{"ansible.builtin.fail": {"msg": "Not for this host"},
                          "when": "'human_workstations' in group_names"}]
            else:
                tasks = [{"ansible.builtin.lineinfile": {"path": str(self.home / "order"),
                          "line": name, "create": True}}]
                if name.endswith("second"):
                    tasks.append({"ansible.builtin.fail": {"msg": "Interrupted second migration"}})
            self.put(fixture_repo / "migrations" / (name + ".yml"), yaml.safe_dump(tasks))
        self.run_runner(success=False)
        markers = self.marker.parent
        self.assertTrue((markers / "2026-12-12-first.done").exists())
        self.assertFalse((markers / "2026-12-13-second.done").exists())
        self.assertFalse((markers / "2026-12-14-group.done").exists())
        self.assertEqual((self.home / "order").read_text().splitlines(), ["2026-12-12-first", "2026-12-13-second"])
        second = fixture_repo / "migrations/2026-12-13-second.yml"
        self.put(second, yaml.safe_dump(yaml.safe_load(second.read_text())[:1]))
        self.run_runner()
        self.assertTrue((markers / "2026-12-13-second.done").exists())
        self.assertTrue((markers / "2026-12-14-group.done").exists())
        self.assertEqual((self.home / "order").read_text().splitlines(), ["2026-12-12-first", "2026-12-13-second"])
        self.assertRegex(self.run_runner(), r"changed=0\s")

    def test_one_host_failure_does_not_stop_another_host(self):
        fixture_repo = self.root / "runner repo"
        shutil.copytree(REPO / "tasks", fixture_repo / "tasks")
        migration = [{"ansible.builtin.fail": {"msg": "Only this host fails"},
                      "when": "inventory_hostname == 'fixture_bad'"}]
        self.put(fixture_repo / "migrations/2026-12-12-host-check.yml", yaml.safe_dump(migration))
        playbook = self.root / "multi.yml"
        self.put(playbook, yaml.safe_dump([{"hosts": "all", "gather_facts": False,
                 "vars": {"ansible_python_interpreter": sys.executable,
                          "ansible_env": dict(self.facts, XDG_STATE_HOME=str(self.home / "{{ inventory_hostname }}")),
                          "brew": {"prefix": str(self.root)}},
                 "post_tasks": [{"ansible.builtin.include_tasks": str(fixture_repo / "tasks/migrations.yml")}]}]))
        result = subprocess.run([str(ANSIBLE), "-i", "fixture_bad,fixture_good,", "-c", "local", str(playbook)],
                                cwd=self.root, env=self.env, text=True, capture_output=True, timeout=90)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Only this host fails", result.stdout)
        suffix = "ideos/migrations/2026-12-12-host-check.done"
        self.assertFalse((self.home / "fixture_bad" / suffix).exists())
        self.assertTrue((self.home / "fixture_good" / suffix).exists())

    def test_unrelated_plugin_in_addy_marketplace_is_preserved(self):
        self.paired()
        config = Path(self.facts["CODEX_HOME"]) / "registrations.json"
        data = json.loads(config.read_text())
        data["plugins"].append({"pluginId": "other-plugin@agent-skills"})
        self.put(config, data)
        output = self.run_runner(success=False)
        self.assertIn("Unmanaged plugin", output)
        self.assertEqual(json.loads(config.read_text()), data)
        self.assertFalse(self.marker.exists())

    def stock_role_tasks(self, binary="hc"):
        if binary:
            self.stub(binary, "")
        self.stub("uv", """import os, sys
if sys.argv[1:] == ['tool', 'install', 'cli-agent-orchestrator']:
    print('`cli-agent-orchestrator` is already installed', file=sys.stderr)
elif sys.argv[1:] == ['tool', 'dir', '--bin']:
    print(%r)
elif sys.argv[1:] == ['tool', 'dir']:
    print(%r)
elif sys.argv[1:7] == ['run', '--no-project', '--python', '>=3.11', 'python', '-c']:
    assert len(sys.argv) == 8
    os.execv(sys.executable, [sys.executable, *sys.argv[6:]])
else:
    raise AssertionError(sys.argv)
""" % (str(self.bin), str(self.cao_python.parent.parent.parent)))
        cao = self.bin / "cao"
        cao.write_text(f"#!{self.cao_python}\nfrom cli_agent_orchestrator.cli.main import cli\ncli()\n")
        cao.chmod(0o755)
        role = REPO / "roles/aws-cao"
        return yaml.safe_load((role / "tasks/main.yml").read_text())

    def test_stock_role_selects_herdr_app_and_keeps_codex_profile(self):
        tasks = self.stock_role_tasks()
        settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        # Existing IDEOS hosts must move off the retired TUI backend
        self.put(settings, {"terminal": {"backend": "herdr"}, "keep": "this"})
        self.run_runner(tasks=tasks)
        data = json.loads(settings.read_text())
        self.assertEqual(data["terminal"]["backend"], "herdr-app")
        self.assertNotIn("herdr_app_session", data["terminal"])
        self.assertEqual(data["keep"], "this")
        self.assertEqual((Path(self.facts["CODEX_HOME"]) / "cao-writable.config.toml").read_bytes(),
                         b'sandbox_mode = "workspace-write"\napproval_policy = "never"\n')
        self.verify_stock()
        before = settings.stat().st_mtime_ns
        self.assertRegex(self.run_runner(tasks=tasks), r"changed=0\s")
        self.assertEqual(settings.stat().st_mtime_ns, before)

    def test_stock_role_accepts_herdr_core_without_hc(self):
        tasks = self.stock_role_tasks(binary="herdr-core")
        settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        self.put(settings, {"terminal": {"backend": "tmux"}})
        self.run_runner(tasks=tasks)
        self.assertEqual(json.loads(settings.read_text())["terminal"], {"backend": "herdr-app"})

    def test_stock_role_creates_settings_with_default_session(self):
        tasks = self.stock_role_tasks()
        settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        self.run_runner(tasks=tasks)
        self.assertEqual(json.loads(settings.read_text())["terminal"], {"backend": "herdr-app"})

    def test_stock_role_does_not_select_backend_with_only_retired_tui(self):
        tasks = self.stock_role_tasks(binary="herdr")
        settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        self.put(settings, {"terminal": {"backend": "tmux"}})
        before = settings.read_bytes()
        self.run_runner(tasks=tasks)
        self.assertEqual(settings.read_bytes(), before)

    def test_stock_role_rejects_invalid_settings_before_rewriting(self):
        tasks = self.stock_role_tasks()
        settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        self.put(settings, "{invalid JSON")
        self.run_runner(tasks=tasks, success=False)
        self.assertEqual(settings.read_text(), "{invalid JSON")

    def stub_brew(self, formulae):
        # All Homebrew operations stay inside this fixture, including failures
        self.stock_role_tasks(binary=None)
        self.put(Path(self.facts["CAO_HOME_DIR"]) / "settings.json",
                 {"terminal": {"backend": "herdr-app"}})
        self.processes = self.root / "processes.json"
        self.pgrep_calls = self.root / "pgrep-calls.jsonl"
        self.pgrep_failure = self.root / "pgrep-failure"
        self.put(self.processes, [])
        # Model pgrep's POSIX regex semantics against fixture data, never live
        # processes; this also checks the role's actual patterns and flags
        self.stub("pgrep", f"""import json, os, subprocess, sys
from pathlib import Path
assert os.getcwd() == {str(self.home)!r}
args = sys.argv[1:]
assert len(args) == 2 and args[0] in ['-x', '-f'], args
with Path({str(self.pgrep_calls)!r}).open('a') as log:
    log.write(json.dumps(args) + '\\n')
if Path({str(self.pgrep_failure)!r}).exists():
    print('Simulated process lookup failure', file=sys.stderr)
    sys.exit(2)
found = False
for process in json.loads(Path({str(self.processes)!r}).read_text()):
    value = process['name'] if args[0] == '-x' else process['command']
    flags = ['-x'] if args[0] == '-x' else []
    result = subprocess.run(['/usr/bin/grep', '-E', '-q', *flags, '--', args[1]],
                            input=value + '\\n', text=True)
    assert result.returncode in [0, 1]
    if result.returncode == 0:
        print(12345)
        found = True
sys.exit(0 if found else 1)
""")
        cao = self.bin / "cao"
        cao.write_text(f"#!{self.cao_python}\nimport os, sys\n"
                       "from cli_agent_orchestrator.cli.main import cli\n"
                       "if sys.argv[1:] == ['config', 'get', 'terminal.backend']:\n"
                       f"    assert os.getcwd() == {str(self.home)!r}\n"
                       "cli()\n")
        self.brew_state = self.root / "formulae.json"
        self.brew_calls = self.root / "brew-calls.jsonl"
        self.brew_failure = self.root / "brew-failure"
        self.put(self.brew_state, formulae)
        self.stub("brew", f"""import json, os, sys
from pathlib import Path
assert os.getcwd() == {str(self.home)!r}
state = Path({str(self.brew_state)!r})
failure = Path({str(self.brew_failure)!r})
args = sys.argv[1:]
with Path({str(self.brew_calls)!r}).open('a') as log:
    log.write(json.dumps(args) + '\\n')
if failure.exists() and failure.read_text() == args[0]:
    sys.exit('Simulated Homebrew failure')
formulae = json.loads(state.read_text())
if args == ['list', '--formula']:
    print('\\n'.join(formulae))
elif args == ['uninstall', '--formula', 'herdr']:
    formulae.remove('herdr')
    state.write_text(json.dumps(formulae))
else:
    raise AssertionError(args)
""")
        return self.marker.parent / (HERDR_MIGRATION + ".done")

    def test_herdr_migration_removes_only_tui_and_repeats_after_partial_run(self):
        marker = self.stub_brew(["herdr", "herdr-core", "tmux"])
        self.run_runner(groups=("ideos",))
        self.assertTrue(marker.exists())
        self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr-core", "tmux"])
        calls = self.brew_calls.read_text()
        self.assertIn('["uninstall", "--formula", "herdr"]', calls)
        self.assertRegex(self.run_runner(groups=("ideos",)), r"changed=0\s")
        self.assertEqual(self.brew_calls.read_text(), calls)
        # Removal succeeded but marker creation was interrupted: repeat safely
        marker.unlink()
        self.run_runner(groups=("ideos",))
        self.assertTrue(marker.exists())
        self.assertEqual(self.brew_calls.read_text(), calls + '["list", "--formula"]\n')

    def test_herdr_migration_succeeds_when_formula_is_absent(self):
        marker = self.stub_brew([])
        (self.bin / "cao").unlink()
        self.pgrep_failure.touch()
        self.run_runner(groups=("ideos",))
        self.assertTrue(marker.exists())
        self.assertEqual(self.brew_calls.read_text(), '["list", "--formula"]\n')
        self.assertFalse(self.pgrep_calls.exists())

    def test_herdr_migration_requires_backend_switch_when_core_is_missing(self):
        marker = self.stub_brew(["herdr", "herdr-core"])
        tasks = self.stock_role_tasks(binary="herdr")
        settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        self.put(settings, {"terminal": {"backend": "herdr"}})
        # The stock role skips its switch without hc/herdr-core on PATH; the
        # migration must retain the old formula rather than orphan that backend
        tasks.append({"ansible.builtin.include_tasks": str(self.runner)})
        output = self.run_runner(tasks=tasks, groups=("ideos",), success=False)
        self.assertIn("CAO has not left the herdr backend", output)
        self.assertFalse(marker.exists())
        self.assertEqual(json.loads(settings.read_text())["terminal"]["backend"], "herdr")
        self.assertEqual(self.brew_calls.read_text(), '["list", "--formula"]\n')
        self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr", "herdr-core"])
        self.stub("hc", "")
        self.run_runner(tasks=tasks, groups=("ideos",))
        self.assertTrue(marker.exists())
        self.assertEqual(json.loads(settings.read_text())["terminal"]["backend"], "herdr-app")

    def test_herdr_migration_requires_cao_when_formula_is_present(self):
        marker = self.stub_brew(["herdr"])
        (self.bin / "cao").unlink()
        output = self.run_runner(groups=("ideos",), success=False)
        self.assertIn("Cannot verify the CAO backend", output)
        self.assertFalse(marker.exists())
        self.assertEqual(self.brew_calls.read_text(), '["list", "--formula"]\n')
        self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr"])

    def test_herdr_migration_backend_command_errors_and_invalid_values_fail_closed(self):
        marker = self.stub_brew(["herdr"])
        for body in ["import sys\nsys.exit('Backend lookup failed')\n",
                     "print('not JSON')\n", "print('null')\n"]:
            with self.subTest(body=body):
                self.stub("cao", body)
                self.run_runner(groups=("ideos",), success=False)
                self.assertFalse(marker.exists())
                self.assertNotIn("uninstall", self.brew_calls.read_text())
                self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr"])

    def test_herdr_migration_blocks_running_herdr_and_cao_servers(self):
        marker = self.stub_brew(["herdr"])
        processes = [
            {"name": "herdr", "command": "/opt/homebrew/bin/herdr --session cao"},
            {"name": "python3.12", "command": "/venv/bin/python /home/user/.local/bin/cao-server --port 9889"},
            {"name": "cao-server", "command": "cao-server"},
            {"name": "python3.12", "command": "python -m cli_agent_orchestrator.api.main"},
            {"name": "python3.12", "command": "uvicorn cli_agent_orchestrator.api.main:app --port 9889"},
        ]
        for process in processes:
            with self.subTest(process=process):
                self.put(self.processes, [process])
                output = self.run_runner(groups=("ideos",), success=False)
                self.assertIn("Stop CAO sessions", output)
                self.assertIn("re-run bootstrap from a separate", output)
                self.assertFalse(marker.exists())
                self.assertNotIn("uninstall", self.brew_calls.read_text())
                self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr"])
        self.put(self.processes, [])
        self.run_runner(groups=("ideos",))
        self.assertTrue(marker.exists())

    def test_herdr_migration_process_patterns_exclude_core_and_similar_names(self):
        marker = self.stub_brew(["herdr"])
        self.put(self.processes, [
            {"name": "herdr-core", "command": "/opt/homebrew/bin/herdr-core"},
            {"name": "herdr-app", "command": "/opt/homebrew/bin/herdr-app"},
            {"name": "Herdr", "command": "/Applications/Herdr.app/Contents/MacOS/Herdr"},
            {"name": "tail", "command": "tail -f /tmp/cao-server.log"},
            {"name": "helper", "command": "/opt/bin/cao-server-helper"},
        ])
        self.run_runner(groups=("ideos",))
        self.assertTrue(marker.exists())
        self.assertIn("uninstall", self.brew_calls.read_text())

    def test_herdr_migration_process_lookup_errors_fail_closed(self):
        marker = self.stub_brew(["herdr"])
        # pgrep uses 1 for no matches; failures must return a different status
        self.stub("pgrep", "import sys\nprint('Process lookup failed', file=sys.stderr)\nsys.exit(2)\n")
        self.run_runner(groups=("ideos",), success=False)
        self.assertFalse(marker.exists())
        self.assertEqual(self.brew_calls.read_text(), '["list", "--formula"]\n')
        self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr"])

    def test_herdr_migration_failure_leaves_no_marker_and_retries(self):
        marker = self.stub_brew(["herdr", "herdr-core"])
        for operation in ["list", "uninstall"]:
            with self.subTest(operation=operation):
                self.put(self.brew_failure, operation)
                self.assertIn("Simulated Homebrew failure",
                              self.run_runner(groups=("ideos",), success=False))
                self.assertFalse(marker.exists())
                self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr", "herdr-core"])
        self.brew_failure.unlink()
        self.run_runner(groups=("ideos",))
        self.assertTrue(marker.exists())

    def test_herdr_migration_skips_non_ideos_hosts(self):
        marker = self.stub_brew(["herdr"])
        self.run_runner()
        self.assertTrue(marker.exists())
        self.assertFalse(self.brew_calls.exists())
        self.assertEqual(json.loads(self.brew_state.read_text()), ["herdr"])

    def test_herdr_migration_check_and_tagged_runs_do_not_call_brew(self):
        marker = self.stub_brew(["herdr"])
        for flags in [("--check",), ("--tags", "unrelated"), ("--skip-tags", "unrelated")]:
            with self.subTest(flags=flags):
                output = self.run_runner(*flags, groups=("ideos",))
                self.assertIn(HERDR_MIGRATION, output)
                self.assertIn("Pending migration", output)
                self.assertFalse(marker.exists())
                self.assertFalse(self.brew_calls.exists())

    def test_clean_account_and_second_run(self):
        self.run_runner()
        self.assertTrue(self.marker.is_file())
        before = self.snapshot()
        output = self.run_runner()
        self.assertRegex(output, r"changed=0\s")
        self.assertNotIn("remove Addy", output)
        self.assertEqual(self.snapshot(), before)

    def test_check_and_tagged_runs_only_list_pending_migrations(self):
        for flags in [("--check",), ("--tags", "unrelated"), ("--skip-tags", "unrelated")]:
            with self.subTest(flags=flags):
                before = self.snapshot()
                output = self.run_runner(*flags)
                self.assertIn(MIGRATION, output)
                self.assertIn("Pending migration", output)
                self.assertRegex(output, r"changed=0\s")
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
