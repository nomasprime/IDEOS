"""Run with the Ansible controller's Python and the installed cao on PATH:
    python3 -m unittest discover -s roles/ideos-cao/tests -v

Tests copy the role into a temporary fixture and add test skills and profiles
there. Real Ansible tasks and CAO's CLI, lookup and validation functions run
with isolated HOME and CAO_HOME_DIR values. Only uv executable discovery is
stubbed; missing-CAO tests remove the fixture's executable link.

CAO creates its own empty runtime folders even on config get, so snapshots
start after that initialization. Tests never provision the real account.
Check mode previews folder and setting changes without calling cao config set.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

REPO = Path(__file__).resolve().parents[3]
ROLE = REPO / "roles/ideos-cao"
ANSIBLE = Path(sys.executable).parent / "ansible-playbook"
BODY = "Read `~/.local/share/ideos/cao/skills/ideos-fixture/checklist.md`."
SKILL = "---\nname: ideos-fixture\ndescription: Temporary test skill\n---\n" + BODY + "\n"
PROFILE = "---\nname: ideos_fixture\ndescription: Temporary test profile\n---\nFixture instructions\n"


class RoleTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ideos-cao-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "home with spaces"
        self.home.mkdir()
        self.cao = shutil.which("cao")
        self.assertIsNotNone(self.cao, "Install the CAO uv tool to run these tests")
        self.cao_python = Path(Path(self.cao).read_text().splitlines()[0][2:])
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "cao").symlink_to(self.cao)
        uv = self.bin / "uv"
        uv.write_text(f"#!{sys.executable}\nimport sys\n"
                      "assert sys.argv[1:] == ['tool', 'dir', '--bin']\n"
                      f"print({str(self.bin)!r})\n")
        uv.chmod(0o755)
        self.role = self.root / "roles/ideos-cao"
        shutil.copytree(ROLE, self.role)
        self.sources = self.role / "files"
        # Generic sync fixtures start empty; the shipped-profile test restores
        # the real tree and verifies it through CAO's parser and lookup.
        for path in (self.sources / "agents").iterdir():
            if path.name != ".gitkeep":
                path.unlink()
        self.destination = self.home / ".local/share/ideos/cao"
        self.facts = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin",
                      "CAO_HOME_DIR": str(self.home / "custom cao"),
                      "CODEX_HOME": str(self.home / "custom codex"),
                      "CLAUDE_CONFIG_DIR": str(self.home / "custom claude")}
        self.settings = Path(self.facts["CAO_HOME_DIR"]) / "settings.json"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("CAO_", "CODEX_", "CLAUDE_", "ANSIBLE_", "UV_"))
                    and key != "VIRTUAL_ENV"}
        self.env.update(self.facts, ANSIBLE_HOME=str(self.root / "ansible"),
                        ANSIBLE_LOCAL_TEMP=str(self.root / "local"),
                        ANSIBLE_REMOTE_TEMP=str(self.root / "remote"),
                        ANSIBLE_NOCOLOR="1", PYTHONDONTWRITEBYTECODE="1")
        config = self.root / "ansible.cfg"
        config.write_text("[defaults]\nretry_files_enabled = False\n")
        self.env["ANSIBLE_CONFIG"] = str(config)
        # CAO initializes its own empty runtime directories even on config get
        # Start snapshots after that initialization, as on a provisioned account
        self.cao_command("config", "get", "skills.extra_dirs")

    def put(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def run_role(self, *flags, success=True):
        play = [{"hosts": "fixture", "gather_facts": False,
                 "vars": {"ansible_env": self.facts,
                          "ansible_python_interpreter": sys.executable,
                          "brew": {"prefix": str(self.root)}},
                 "roles": [str(self.role)]}]
        playbook = self.root / "play.yml"
        playbook.write_text(yaml.safe_dump(play))
        result = subprocess.run([str(ANSIBLE), "-i", "fixture,", "-c", "local", str(playbook), *flags],
                                cwd=self.root, env=self.env, text=True, capture_output=True, timeout=120)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, output)
        return output

    def cao_command(self, *args):
        result = subprocess.run([self.cao, *args], cwd=self.home, env=self.env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def snapshot(self):
        return {str(p.relative_to(self.home)): ("link", os.readlink(p)) if p.is_symlink()
                else ("directory", p.stat().st_mode) if p.is_dir()
                else ("file", p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode)
                for p in self.home.rglob("*")}

    def test_empty_real_lists_install_lookup_prune_and_no_rewrites(self):
        """Keep unchanged files' mtimes; never copy or retain .gitkeep placeholders."""
        # The real account's read-only preflight returned [] for both settings
        self.put(self.settings, json.dumps({"skills": {"extra_dirs": []}, "agents": {"extra_dirs": []}}))
        self.put(self.sources / "skills/ideos-fixture/SKILL.md", SKILL)
        self.put(self.sources / "skills/ideos-fixture/checklist.md", "Fixture checklist\n")
        self.put(self.sources / "skills/ideos-fixture/.nested/keep", "Hidden repo file\n")
        self.put(self.sources / "agents/ideos_fixture.md", PROFILE)
        self.run_role()
        self.assertIn("ideos-fixture", self.cao_command("skills", "list"))
        code = """from pathlib import Path
from cli_agent_orchestrator.utils.skills import load_skill_content
from cli_agent_orchestrator.utils.agent_profiles import _read_agent_profile_source
import sys
assert load_skill_content('ideos-fixture') == sys.argv[1]
assert _read_agent_profile_source('ideos_fixture') == Path(sys.argv[2]).read_text()
"""
        result = subprocess.run([str(self.cao_python), "-c", code, BODY,
                                 str(self.sources / "agents/ideos_fixture.md")],
                                cwd=self.home, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for kind in ["skills", "agents"]:
            self.assertEqual(json.loads(self.cao_command("config", "get", kind + ".extra_dirs")),
                             [str(self.destination / kind)])
            self.assertFalse((self.destination / kind / ".gitkeep").exists())
        before = self.snapshot()
        self.assertRegex(self.run_role(), r"changed=0\s")
        self.assertEqual(self.snapshot(), before)
        kept = self.destination / "agents/ideos_fixture.md"
        kept_mtime = kept.stat().st_mtime_ns
        for kind in ["skills", "agents"]:
            for name in ["manual", ".hidden", ".nested/deep/junk", ".gitkeep"]:
                self.put(self.destination / kind / name, "Remove me\n")
            (self.destination / kind / "empty/deep").mkdir(parents=True)
        self.put(self.destination / "skills/ideos-fixture/.nested/junk", "Remove me too\n")
        shutil.rmtree(self.sources / "skills/ideos-fixture")
        self.run_role()
        self.assertNotIn("ideos-fixture", self.cao_command("skills", "list"))
        self.assertEqual(list((self.destination / "skills").iterdir()), [])
        self.assertEqual(list((self.destination / "agents").iterdir()), [kept])
        self.assertEqual(kept.stat().st_mtime_ns, kept_mtime)

    def test_current_and_legacy_settings_preserve_order_and_unrelated_values(self):
        for legacy in [False, True]:
            with self.subTest(legacy=legacy):
                skills = [str(self.home / "user skills"), "/another/skills"]
                agents = ["/another/agents", str(self.home / "user agents")]
                data = {"terminal": {"backend": "herdr-app"}, "unrelated": {"keep": True}}
                if legacy:
                    data.update(extra_skill_dirs=skills, extra_agent_dirs=agents)
                else:
                    data.update(skills={"extra_dirs": skills}, agents={"extra_dirs": agents})
                self.put(self.settings, json.dumps(data))
                self.run_role()
                for kind, previous in [("skills", skills), ("agents", agents)]:
                    self.assertEqual(json.loads(self.cao_command("config", "get", kind + ".extra_dirs")),
                                     previous + [str(self.destination / kind)])
                updated = json.loads(self.settings.read_text())
                self.assertEqual(updated["terminal"], data["terminal"])
                self.assertEqual(updated["unrelated"], data["unrelated"])
                before = self.snapshot()
                self.assertRegex(self.run_role(), r"changed=0\s")
                self.assertEqual(self.snapshot(), before)

    def test_already_registered_paths_keep_their_position_and_settings_bytes(self):
        for kind in ["skills", "agents"]:
            (self.destination / kind).mkdir(parents=True)
        data = {kind: {"extra_dirs": ["/first", str(self.destination / kind), "/last"]}
                for kind in ["skills", "agents"]}
        self.put(self.settings, json.dumps(data, indent=4) + "\n")
        before = self.snapshot()
        self.assertRegex(self.run_role(), r"changed=0\s")
        self.assertEqual(self.snapshot(), before)

    def test_fresh_account_and_default_cao_home(self):
        self.facts.pop("CAO_HOME_DIR")
        self.env.pop("CAO_HOME_DIR")
        self.run_role()
        self.assertFalse(self.settings.exists())
        self.assertTrue((self.home / ".aws/cli-agent-orchestrator/settings.json").is_file())
        for kind in ["skills", "agents"]:
            self.assertEqual(list((self.destination / kind).iterdir()), [])
        before = self.snapshot()
        self.assertRegex(self.run_role(), r"changed=0\s")
        self.assertEqual(self.snapshot(), before)

    def test_check_mode_changes_nothing_for_missing_and_existing_destinations(self):
        self.put(self.sources / "skills/ideos-fixture/SKILL.md", SKILL)
        self.put(self.sources / "skills/ideos-fixture/checklist.md", "Checklist\n")
        for existing in [False, True]:
            with self.subTest(existing=existing):
                if existing:
                    self.put(self.settings, json.dumps({"extra_skill_dirs": ["/keep"], "extra_agent_dirs": []}))
                    self.put(self.destination / "skills/ideos-fixture/SKILL.md", "Old skill\n")
                    self.put(self.destination / "agents/.hidden/stale", "Remove me\n")
                before = self.snapshot()
                output = self.run_role("--check", "--diff")
                self.assertIn("preview the CAO extra directory change", output)
                self.assertIn(str(self.destination / "skills"), output)
                self.assertEqual(self.snapshot(), before)

    def test_check_mode_without_cao_previews_both_extra_dirs_without_changes(self):
        (self.bin / "cao").unlink()
        shutil.rmtree(self.settings.parent)
        before = self.snapshot()
        output = self.run_role("--check", "--diff")
        for kind in ["skills", "agents"]:
            self.assertIn(f"Would add {self.destination / kind} to {kind}.extra_dirs", output)
        self.assertEqual(self.snapshot(), before)

    def test_real_run_without_cao_fails_before_changing_anything(self):
        (self.bin / "cao").unlink()
        shutil.rmtree(self.settings.parent)
        before = self.snapshot()
        output = self.run_role(success=False)
        self.assertIn("aws-cao should have installed it", output)
        self.assertRegex(output, r"changed=0\s")
        self.assertEqual(self.snapshot(), before)

    def assert_rejects_home_before_work(self, home):
        self.facts["HOME"] = home
        before = self.snapshot()
        # Prove check mode rejects HOME as the first task before any real run
        for flags in [("--check", "--diff"), ()]:
            output = self.run_role(*flags, success=False)
            self.assertIn("HOME must be an absolute path other than /", output)
            self.assertRegex(output, r"ok=0\s+changed=0\s")
            self.assertEqual(self.snapshot(), before)

    def test_empty_home_is_rejected_before_work(self):
        self.assert_rejects_home_before_work("")

    def test_root_home_is_rejected_before_work(self):
        self.assert_rejects_home_before_work("/")

    def test_relative_home_is_rejected_before_work(self):
        self.assert_rejects_home_before_work("relative/home")

    def test_prunes_extras_inside_retained_directories_without_following_links(self):
        self.put(self.sources / "skills/ideos-fixture/SKILL.md", SKILL)
        self.put(self.sources / "skills/ideos-fixture/.nested/keep", "Keep\n")
        self.run_role()
        self.put(self.home / "outside/keep", "Untouched\n")
        outside_before = (self.home / "outside/keep").stat().st_mtime_ns
        for kind, subdir in [("skills", "ideos-fixture/.nested"), ("agents", ".manual")]:
            base = self.destination / kind / subdir
            self.put(base / "deep/.junk", "Junk\n")
            (base / "outside").symlink_to(self.home / "outside", target_is_directory=True)
            (base / "dangling").symlink_to(self.home / "nonexistent")
        self.run_role()
        self.assertEqual((self.home / "outside/keep").read_text(), "Untouched\n")
        self.assertEqual((self.home / "outside/keep").stat().st_mtime_ns, outside_before)
        self.assertEqual(list((self.destination / "skills/ideos-fixture/.nested").iterdir()),
                         [self.destination / "skills/ideos-fixture/.nested/keep"])
        self.assertEqual(list((self.destination / "agents").iterdir()), [])

    def test_sync_replaces_conflicting_types_and_never_writes_through_links(self):
        self.put(self.sources / "skills/ideos-fixture/SKILL.md", SKILL)
        self.put(self.sources / "skills/ideos-fixture/checklist.md", "Checklist\n")
        self.put(self.sources / "agents/ideos_fixture.md", PROFILE)
        self.put(self.home / "outside/keep", "Untouched\n")
        self.put(self.destination / "skills/ideos-fixture", "Old file instead of directory\n")
        (self.destination / "agents").symlink_to(self.home / "outside", target_is_directory=True)
        before = self.snapshot()
        self.run_role("--check", "--diff")
        self.assertEqual(self.snapshot(), before)
        self.run_role()
        self.assertEqual((self.destination / "skills/ideos-fixture/SKILL.md").read_text(), SKILL)
        self.assertFalse((self.destination / "agents").is_symlink())
        self.assertEqual(list((self.home / "outside").iterdir()), [self.home / "outside/keep"])
        # Change a repository directory to a file and an installed file to a link
        shutil.rmtree(self.sources / "skills/ideos-fixture")
        self.put(self.sources / "skills/ideos-fixture", "Replacement file\n")
        agent = self.destination / "agents/ideos_fixture.md"
        agent.unlink()
        agent.symlink_to(self.home / "outside/keep")
        before = self.snapshot()
        self.run_role("--check", "--diff")
        self.assertEqual(self.snapshot(), before)
        self.run_role()
        self.assertEqual((self.destination / "skills/ideos-fixture").read_text(), "Replacement file\n")
        self.assertEqual(agent.read_text(), PROFILE)
        self.assertFalse(agent.is_symlink())
        self.assertEqual((self.home / "outside/keep").read_text(), "Untouched\n")

    def test_profile_launch_commands(self):
        for source in (ROLE / "files/agents").glob("ideos_*.md"):
            self.put(self.settings.parent / "agent-store" / source.name, source.read_text())
        roles = {role: ["*"] for role in ("supervisor", "developer", "reviewer")}
        self.put(self.settings, json.dumps({"agents": {"roles": roles}}))
        code = r"""import shlex, tomllib
from cli_agent_orchestrator.constants import ROLE_TOOL_DEFAULTS
from cli_agent_orchestrator.providers.claude_code import ClaudeCodeProvider
from cli_agent_orchestrator.providers.codex import CodexProvider
from cli_agent_orchestrator.utils.agent_profiles import load_agent_profile
from cli_agent_orchestrator.utils.tool_mapping import resolve_allowed_tools

def flag(command, name):
    assert command.count(name) == 1, name
    return command[command.index(name) + 1]

for name, sandbox, effort in [('ideos_code_supervisor', 'read-only', 'xhigh'),
                              ('ideos_developer', 'workspace-write', 'high')]:
    profile = load_agent_profile(name)
    # Without the profile pin, the wildcard role override forces --yolo.
    role_tools = resolve_allowed_tools(None, profile.role)
    assert role_tools == ['*']
    unpinned = CodexProvider('fixture', 'fixture', 'fixture', agent_profile=name, allowed_tools=role_tools)
    assert '--yolo' in shlex.split(unpinned._build_codex_command())
    allowed = resolve_allowed_tools(profile.allowedTools, profile.role)
    assert allowed == ROLE_TOOL_DEFAULTS[profile.role]
    assert profile.provider == 'codex' and '*' not in allowed
    codex = CodexProvider('fixture', 'fixture', 'fixture', agent_profile=name, allowed_tools=allowed)
    command = shlex.split(codex._build_codex_command())
    assert command[:3] == ['codex', '--profile', 'cao-writable']
    assert '--yolo' not in command
    assert flag(command, '--model') == 'gpt-6.3-astra'
    # Parse the actual -c values, excluding the shell substitution for the prompt
    options = [command[i + 1] for i, arg in enumerate(command) if arg == '-c']
    config = tomllib.loads('\n'.join(o for o in options if not o.startswith('developer_instructions=')))
    assert config['sandbox_mode'] == sandbox
    assert config['approval_policy'] == 'never'
    assert config['model_reasoning_effort'] == effort
    assert set(config['mcp_servers']) == {'cao-mcp-server'}
    server = config['mcp_servers']['cao-mcp-server']
    if name == 'ideos_code_supervisor':
        assert server['default_tools_approval_mode'] == 'approve'
        assert 'tools' not in server
    else:
        assert 'default_tools_approval_mode' not in server
        assert server['tools'] == {tool: {'approval_mode': 'approve'}
                                   for tool in ('send_message', 'memory_recall', 'memory_store')}
    assert server['env_vars'] == profile.mcpServers['cao-mcp-server']['env_vars'] == [
        'CAO_TERMINAL_ID', 'CAO_CALLBACK_TERMINAL_ID', 'CAO_CALLBACK_URL',
        'CAO_ELASTIC_WORKER_ID', 'CAO_ELASTIC_BROKER_URL', 'CAO_ELASTIC_RELEASE_TOKEN',
        'CAO_MEMORY_API_URL', 'CAO_PROJECT_ID', 'CAO_MCP_REQUEST_TIMEOUT',
    ]

profile = load_agent_profile('ideos_reviewer')
assert profile.provider == 'claude_code'
# Verify the role override is active before checking the profile's explicit grant.
assert resolve_allowed_tools(None, profile.role) == ['*']
allowed = resolve_allowed_tools(profile.allowedTools, profile.role)
assert allowed == ['@builtin', 'fs_read', 'fs_list', '@cao-mcp-server']
claude = ClaudeCodeProvider('fixture', 'fixture', 'fixture', agent_profile=profile.name, allowed_tools=allowed)
command = shlex.split(claude._build_claude_command())
assert flag(command, '--permission-mode') == 'auto'
assert '--dangerously-skip-permissions' not in command
assert '--allowedTools' not in command
# CAO turns the reviewer's grant into native denials, not MCP pre-approvals.
denied = {command[i + 1] for i, arg in enumerate(command) if arg == '--disallowedTools'}
assert {'Edit', 'Write', 'NotebookEdit', 'Bash', 'PowerShell', 'Monitor', 'Agent', 'Task'} <= denied
assert {'WebFetch', 'WebSearch'} <= denied
assert denied.isdisjoint({'Read', 'Glob', 'Grep', 'LSP'})
assert '--strict-mcp-config' in command and not any(tool.startswith('mcp__') for tool in denied)
assert flag(command, '--model') == 'claude-opus-5-6'
assert flag(command, '--effort') == 'max'
"""
        result = subprocess.run([str(self.cao_python), "-c", code], cwd=self.home, env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_shipped_profiles_sync_resolve_and_parse_with_expected_providers(self):
        shutil.copytree(ROLE / "files/agents", self.sources / "agents", dirs_exist_ok=True)
        self.run_role()
        installed = self.destination / "agents"
        for source in (ROLE / "files/agents").iterdir():
            if source.name != ".gitkeep":
                self.assertEqual((installed / source.name).read_bytes(), source.read_bytes())
        code = r"""from pathlib import Path
import re, sys
from importlib import resources
from cli_agent_orchestrator.utils.agent_profiles import (
    _read_agent_profile_source, load_agent_profile, list_agent_profiles, resolve_provider,
)
root = Path(sys.argv[1])
for suffix, provider, role in [('code_supervisor', 'codex', 'supervisor'),
                               ('developer', 'codex', 'developer'),
                               ('reviewer', 'claude_code', 'reviewer')]:
    name = 'ideos_' + suffix
    text = (root / (name + '.md')).read_text()
    assert _read_agent_profile_source(name) == text
    profile = load_agent_profile(name)
    assert profile.name == name and profile.provider == provider and profile.role == role
    assert resolve_provider(name, 'kiro_cli') == provider
    assert 'cao-mcp-server' in profile.mcpServers
    assert profile.skills is None
    assert 'Adapted by IDEOS' not in profile.system_prompt
    builtin = (resources.files('cli_agent_orchestrator.agent_store') / (suffix + '.md')).read_text()
    metadata = 'name: ' + name + '\nprovider: ' + provider + '\n'
    notice = ('# Adapted by IDEOS from cli-agent-orchestrator 2.5.5: renamed profile,\n'
              '# pinned provider, model')
    if provider == 'codex':
        assert profile.codexProfile == 'cao-writable'
        tools = ('["@cao-mcp-server", fs_read, fs_list]' if suffix == 'code_supervisor' else
                 '["@builtin", fs_*, execute_bash, web_fetch, "@cao-mcp-server"]')
        metadata += f'model: gpt-6.3-astra\nallowedTools: {tools}\ncodexProfile: cao-writable\ncodexConfig:\n'
        if suffix == 'code_supervisor':
            metadata += ('  sandbox_mode: read-only\n  approval_policy: never\n'
                         '  mcp_servers.cao-mcp-server.default_tools_approval_mode: approve\n'
                         '  model_reasoning_effort: xhigh\n')
        else:
            metadata += '  sandbox_mode: workspace-write\n  approval_policy: never\n'
            metadata += ''.join(f'  mcp_servers.cao-mcp-server.tools.{tool}.approval_mode: approve\n'
                                for tool in ('send_message', 'memory_recall', 'memory_store'))
            metadata += '  model_reasoning_effort: high\n'
        names = profile.mcpServers['cao-mcp-server']['env_vars']
        env = '    env_vars:\n' + ''.join(f'      - {key}\n' for key in names)
        builtin = builtin.replace('    args: []\n', '    args: []\n' + env, 1)
        notice += ', effort and tools, set Codex policy and worker environment'
    else:
        metadata += ('model: claude-opus-5-6\npermissionMode: auto\n'
                     'allowedTools: ["@builtin", fs_read, fs_list, "@cao-mcp-server"]\n'
                     'claudeConfig:\n  effort: max\n')
        notice += ' and effort, set permission mode to auto,\n# restricted tools and returned reviews by callback'
        builtin = builtin.replace(
            '**ALWAYS write your output to a file** and reference using absolute paths',
            '**Return the full review text** with absolute paths in the assignment callback '
            'or the final handoff response')
    expected = builtin.replace('name: ' + suffix + '\n', metadata, 1)
    if suffix == 'code_supervisor':
        notice += ',\n# restricted worker choices and delegated file writes'
        expected = expected.replace('agent_name: developer', 'agent_name: ideos_developer')
        expected = expected.replace('agent_name: reviewer', 'agent_name: ideos_reviewer')
        # The read-only supervisor delegates the built-in prompt's file writes
        expected = expected.replace(
            '**ALWAYS write task descriptions to files** before assigning them to worker agents.',
            '**Use existing task files** when available. For a new task, send the full description '
            'to the Developer Agent and have it save the file before starting work.')
        expected = expected.replace(
            'When creating a child with assign or handoff,',
            "Assign or hand off work only to `ideos_developer` and `ideos_reviewer`. Never use CAO's stock "
            "profiles. For reviews, give the reviewer absolute paths to the developer's task file, report "
            "and changed files. No separate review task file is needed.\n\nWhen creating a child with assign or handoff,")
        expected = expected.replace(
            'The Code Reviewer provides feedback to the Supervisor',
            'The Code Reviewer returns the full review text to the Supervisor in its callback')
        expected = expected.replace(
            'The Supervisor documents the feedback using file system and relay the task to the Developer',
            'The Supervisor passes the review to the Developer to save verbatim in `.cao/reviews/` '
            'at the start of the next revision')
        expected = expected.replace('Create organized directory structures for coding projects',
                                    'Have the Developer Agent create any required project directories')
        expected = expected.replace(
            'Always write task descriptions to files in a dedicated tasks directory before handing off to worker agents',
            'Your sandbox is read-only. Give the Developer Agent an absolute path in the tasks directory '
            'for each new task file')
    notice += ('.\n# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.\n'
               '# Licensed under Apache-2.0; see LICENSE and NOTICE in this folder.\n')
    expected = expected.replace('---\n', '---\n' + notice, 1)
    assert text == expected, 'Unreviewed profile drift: ' + name
    if suffix == 'code_supervisor':
        assert 'agent_name: ideos_developer' in text and 'agent_name: ideos_reviewer' in text
        assert re.findall(r'agent_name:\s*([a-z_]+)', text) == ['ideos_developer', 'ideos_reviewer']
names = {entry['name'] for entry in list_agent_profiles()}
assert not names.intersection({'LICENSE', 'NOTICE'})
"""
        result = subprocess.run([str(self.cao_python), "-c", code, str(installed)],
                                cwd=self.home, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        before = self.snapshot()
        self.assertRegex(self.run_role(), r"changed=0\s")
        self.assertEqual(self.snapshot(), before)
