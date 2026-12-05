"""Run Moshi configuration tasks on temporary homes, substituting only the installer.

Run with Python 3.11+ and PyYAML on the controller, Ansible, and the real Codex CLI:
    python3 -m unittest discover -s roles/moshi/tests -v

Target modules use Ansible's interpreter discovery. To exercise macOS Python 3.9:
    ANSIBLE_PYTHON_INTERPRETER=/usr/bin/python3 python3 -m unittest discover -s roles/moshi/tests -v
"""
import copy
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

import yaml

ROLE = Path(__file__).resolve().parents[1]
REPO = ROLE.parents[1]
CLAUDE_HOOKS = {"Stop": [{"hooks": [{"type": "command", "command":
    "'/opt/homebrew/bin/moshi-hook' claude-hook"}]}]}
PREFIX = '# Keep this comment\nmodel = "gpt-test"\n\n'
SUFFIX = '''[plugins."documents@openai-primary-runtime"]
enabled = true # Keep this too

[desktop]
notification = "all"
daemon_auto_start = true
'''
TASK_NAMES = {
    "check Codex configuration directory",
    "create Codex configuration directory when missing",
    "check Codex shared background server feature",
    "disable Codex shared background server before installing hooks",
    "detect existing Claude Moshi hooks",
    "detect existing Codex Moshi hooks",
    "install Moshi agent hooks when missing",
}


class MoshiHooksTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ideos-moshi-", dir="/private/tmp")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.codex = self.root / "custom codex"
        self.claude = self.root / "custom claude"
        self.codex.mkdir()
        self.claude.mkdir()
        self.facts = {"HOME": str(self.root), "CODEX_HOME": str(self.codex),
                      "CLAUDE_CONFIG_DIR": str(self.claude)}
        self.tasks = [task for task in yaml.safe_load((ROLE / "tasks/main.yml").read_text())
                      if task["name"] in TASK_NAMES]
        self.assertCountEqual([task["name"] for task in self.tasks], TASK_NAMES)
        executable = shutil.which("codex")
        self.assertIsNotNone(executable, "The real Codex CLI must be installed")
        self.brew = self.root / "brew with spaces"
        (self.brew / "bin").mkdir(parents=True)
        (self.brew / "bin/codex").symlink_to(executable)
        self.installer = self.root / "install_fixture.py"
        self.installer.write_text('''import json, os, re, sys
from pathlib import Path
assert sys.argv[1:] == ["install", "--target", "claude,codex"]
assert sys.stdin.read() == "", "installer must receive EOF"
codex = Path(os.environ["CODEX_HOME"])
claude = Path(os.environ["CLAUDE_CONFIG_DIR"])
assert re.search(r"(?m)^daemon_auto_start\\s*=\\s*false", (codex / "config.toml").read_text())
claude.mkdir(parents=True, exist_ok=True)
settings = claude / "settings.json"
data = json.loads(settings.read_text()) if settings.exists() else {}
data["hooks"] = {"Stop": [{"hooks": [{"command": "'/opt/homebrew/bin/moshi-hook' claude-hook"}]}]}
settings.write_text(json.dumps(data))
(codex / "hooks.json").write_text('{"hooks": "moshi-hook"}')
(codex / "installer-ran").touch()
''')

    def run_tasks(self, *, check=False, success=True):
        tasks = copy.deepcopy(self.tasks)
        for task in tasks:
            if task["name"] == "install Moshi agent hooks when missing":
                task["ansible.builtin.shell"] = task["ansible.builtin.shell"].replace(
                    "{{ (brew['prefix'] ~ '/bin/moshi-hook') | quote }}",
                    shlex.join([sys.executable, str(self.installer)]), 1)
        play = [{"hosts": "localhost", "gather_facts": False,
                 "vars": {"ansible_env": self.facts,
                          "brew": {"prefix": str(self.brew)}}, "tasks": tasks}]
        playbook = self.root / "play.yml"
        playbook.write_text(yaml.safe_dump(play))
        config = self.root / "ansible.cfg"
        config.write_text('[defaults]\nretry_files_enabled = False\n')
        env = dict(os.environ, ANSIBLE_CONFIG=str(config),
                   ANSIBLE_LOCAL_TEMP=str(self.root / "local"),
                   ANSIBLE_REMOTE_TEMP=str(self.root / "remote"),
                   ANSIBLE_NOCOLOR="1", HOME=str(self.root),
                   CODEX_HOME=str(self.codex), CLAUDE_CONFIG_DIR=str(self.claude))
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local",
                                 str(playbook), *(["--check"] if check else [])],
                                cwd=REPO, env=env, text=True, capture_output=True, timeout=90)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout

    def put_hooks(self, claude=True, codex=True):
        (self.claude / "settings.json").write_text(json.dumps({
            "hooks": CLAUDE_HOOKS if claude else {}, "env": {"KEEP": "yes"}}))
        (self.codex / "hooks.json").write_text(json.dumps({"hooks": "moshi-hook" if codex else "other"}))

    def test_config_preservation_and_idempotence(self):
        self.put_hooks()
        for section in ["", "[features]\nother = true\n\n",
                        "[features]\ndaemon_auto_start = true\nother = true\n\n",
                        "[features]\ndaemon_auto_start = false\nother = true\n\n",
                        "[features]\ndaemon_auto_start=false\nother = true\n\n",
                        "[features]\ndaemon_auto_start = true # keep comment\nother = true\n\n",
                        "[features]\ndaemon_auto_start = false # keep comment\nother = true\n\n"]:
            with self.subTest(section=section):
                original = PREFIX + section + SUFFIX
                config = self.codex / "config.toml"
                if not section:
                    expected = original + "\n[features]\ndaemon_auto_start = false\n"
                elif "daemon_auto_start" not in section:
                    expected = PREFIX + section.replace("other = true\n", "other = true\ndaemon_auto_start = false\n") + SUFFIX
                else:
                    expected = PREFIX + section.replace("daemon_auto_start = true", "daemon_auto_start = false") + SUFFIX
                # Exercise the real writer even for already-false inputs that the role skips
                config.write_text(original)
                result = subprocess.run([str(self.brew / "bin/codex"), "features", "disable", "daemon_auto_start"],
                                        cwd=self.root, text=True, capture_output=True, timeout=30,
                                        env=dict(os.environ, HOME=str(self.root), CODEX_HOME=str(self.codex)))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(config.read_bytes(), expected.encode())
                config.write_text(original)
                output = self.run_tasks()
                updated = config.read_text()
                parsed = tomllib.loads(original)
                parsed.setdefault("features", {})["daemon_auto_start"] = False
                self.assertEqual(tomllib.loads(updated), parsed)
                self.assertEqual(config.read_bytes(), expected.encode())
                again = self.run_tasks()
                self.assertRegex(again, r"changed=0\s")
                self.assertEqual(config.read_text(), updated)
                if "false" in section:
                    self.assertRegex(output, r"changed=0\s")
                else:
                    self.assertRegex(output, r"changed=1\s")
                self.assertFalse((self.codex / "installer-ran").exists())

    def test_codex_hook_requires_executable_name(self):
        self.put_hooks()
        (self.codex / "config.toml").write_text("[features]\ndaemon_auto_start = false\n")
        (self.codex / "hooks.json").write_text('{"description": "moshi", "hooks": []}')
        self.assertRegex(self.run_tasks(), r"changed=1\s")
        self.assertTrue((self.codex / "installer-ran").exists())

    def test_hook_presence_combinations(self):
        for claude, codex in [(True, True), (True, False), (False, True), (False, False)]:
            with self.subTest(claude=claude, codex=codex):
                self.put_hooks(claude, codex)
                (self.codex / "config.toml").write_text("[features]\ndaemon_auto_start = false\n")
                marker = self.codex / "installer-ran"
                marker.unlink(missing_ok=True)
                output = self.run_tasks()
                self.assertEqual(marker.exists(), not (claude and codex))
                self.assertRegex(output, rf"changed={0 if claude and codex else 1}\s")

    def test_fresh_home_and_empty_environment_fallbacks(self):
        for blank in [False, True]:
            with self.subTest(blank=blank):
                home = self.root / str(blank)
                home.mkdir()
                self.codex, self.claude = home / ".codex", home / ".claude"
                self.facts = {"HOME": str(home)}
                if blank:
                    self.facts.update(CODEX_HOME="", CLAUDE_CONFIG_DIR="")
                self.assertRegex(self.run_tasks(), r"changed=3\s")
                config = self.codex / "config.toml"
                self.assertTrue(config.is_file())
                self.assertIs(tomllib.loads(config.read_text())["features"]["daemon_auto_start"], False)
                self.assertTrue((self.codex / "installer-ran").is_file())
                self.assertRegex(self.run_tasks(), r"changed=0\s")

    def test_invalid_config_is_not_written_and_installer_does_not_run(self):
        config = self.codex / "config.toml"
        original = b"[broken\n"
        config.write_bytes(original)
        self.run_tasks(success=False)
        self.assertEqual(config.read_bytes(), original)
        self.assertFalse((self.codex / "installer-ran").exists())

    def test_check_mode_detects_present_and_absent_hooks_without_writes(self):
        self.put_hooks()
        config = self.codex / "config.toml"
        config.write_text("[features]\ndaemon_auto_start = false\n")
        self.assertRegex(self.run_tasks(check=True), r"changed=0\s")
        for path in [config, self.codex / "hooks.json", self.claude / "settings.json"]:
            path.unlink()
        output = self.run_tasks(check=True)
        self.assertRegex(output, r"changed=0\s")
        self.assertFalse(config.exists())
        self.assertFalse((self.codex / "installer-ran").exists())
        # Both probes must execute even in check mode
        self.assertEqual(len(re.findall(r"TASK \[detect existing [^\n]* hooks\].*?\nok:", output, re.S)), 2)
        self.assertRegex(output, r"(?s)TASK \[check Codex shared background server feature\].*?\nok:")

    def test_check_mode_on_fresh_home_does_not_create_config_directories(self):
        self.codex.rmdir()
        self.claude.rmdir()
        self.assertRegex(self.run_tasks(check=True), r"changed=1\s")
        self.assertFalse(self.codex.exists())
        self.assertFalse(self.claude.exists())


if __name__ == "__main__":
    unittest.main()
