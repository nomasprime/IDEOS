"""Run with the Ansible controller's Python: python3 -m unittest discover -s roles/aws-cao/tests -v.

Requires uv; set IDEOS_TEST_TARGET_PYTHON to exercise an older target interpreter.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

import yaml

REPO = Path(__file__).resolve().parents[3]
ANSIBLE = Path(sys.executable).parent / "ansible-playbook"
SETTINGS = b'sandbox_mode = "workspace-write"\napproval_policy = "never"\n'
STATE = b'''# Codex-saved state and formatting must survive
[tui.model_availability_nux]
"sample-model" = true

[hooks.state."/fixture/hooks/first.json"]
trusted_hash = "made-up-first-hash"

[hooks.state."/fixture/hooks/second.json"]
trusted_hash = "made-up-second-hash" # retain this comment

[profiles.strict]
sandbox_mode = "read-only"
approval_policy = "on-request"

[profiles.other]
sandbox_mode = "workspace-write"
approval_policy = "never"
'''


class CodexProfileTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ideos-codex-profile-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.home = self.root / "home with spaces"
        self.home.mkdir()
        self.codex_home = self.home / "custom codex"
        self.profile = self.codex_home / "cao-writable.config.toml"
        self.facts = {"HOME": str(self.home), "CODEX_HOME": str(self.codex_home),
                      "PATH": "/usr/bin:/bin"}
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("CAO_", "CODEX_", "CLAUDE_", "ANSIBLE_", "UV_"))
                    and key != "VIRTUAL_ENV"}
        self.env.update(self.facts, ANSIBLE_HOME=str(self.root / "ansible"),
                        ANSIBLE_LOCAL_TEMP=str(self.root / "local"),
                        ANSIBLE_REMOTE_TEMP=str(self.root / "remote"),
                        ANSIBLE_NOCOLOR="1", PYTHONDONTWRITEBYTECODE="1",
                        UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never",
                        UV_CACHE_DIR=str(self.root / "uv-cache"),
                        UV_PYTHON_INSTALL_DIR=str(self.root / "uv-python"))
        config = self.root / "ansible.cfg"
        config.write_text("[defaults]\nretry_files_enabled = False\n")
        self.env["ANSIBLE_CONFIG"] = str(config)
        (self.root / "bin").mkdir()
        (self.root / "bin/python3").symlink_to(sys.executable)
        real_uv = shutil.which("uv")
        self.assertIsNotNone(real_uv, "Install uv to run these tests")
        self.uv_runs = self.root / "uv-runs"
        uv = self.root / "bin/uv"
        uv.write_text(f"#!{sys.executable}\nimport os, sys\n"
                      "from pathlib import Path\n"
                      "if sys.argv[1:] == ['tool', 'install', 'cli-agent-orchestrator']:\n"
                      "    print('`cli-agent-orchestrator` is already installed', file=sys.stderr)\n"
                      "else:\n"
                      "    assert sys.argv[1:7] == ['run', '--no-project', '--python', '>=3.11', 'python', '-c']\n"
                      "    assert len(sys.argv) == 8\n"
                      f"    with Path({str(self.uv_runs)!r}).open('a') as log:\n"
                      "        log.write('run\\n')\n"
                      f"    os.execv({real_uv!r}, [{real_uv!r}, *sys.argv[1:]])\n")
        uv.chmod(0o755)

    def run_role(self, *flags, success=True):
        # Include the real tasks without the uv role dependency; installation is stubbed
        role = REPO / "roles/aws-cao"
        tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
        play = [{"hosts": "fixture", "gather_facts": False,
                 "vars": {"ansible_env": self.facts,
                          "ansible_python_interpreter": os.environ.get("IDEOS_TEST_TARGET_PYTHON", sys.executable),
                          "brew": {"prefix": str(self.root)}},
                 "tasks": tasks}]
        playbook = self.root / "play.yml"
        playbook.write_text(yaml.safe_dump(play))
        result = subprocess.run([str(ANSIBLE), "-i", "fixture,", "-c", "local", str(playbook), *flags],
                                cwd=self.root, env=self.env, text=True, capture_output=True, timeout=90)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, output)
        return output

    def put(self, content):
        self.codex_home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.profile.write_bytes(content)
        self.profile.chmod(0o600)

    def assert_idempotent(self):
        before = (self.profile.read_bytes(), self.profile.stat().st_mtime_ns)
        self.assertRegex(self.run_role(), r"changed=0\s")
        self.assertEqual((self.profile.read_bytes(), self.profile.stat().st_mtime_ns), before)

    def test_saved_state_is_preserved_byte_for_byte(self):
        original = SETTINGS + b'# Keep this top-level setting\nmodel = "sample-model"\n\n' + STATE
        self.put(original)
        output = self.run_role()
        self.assertEqual(self.profile.read_bytes(), original)
        self.assertRegex(output, r"changed=0\s")
        self.assert_idempotent()

    def test_missing_file_is_created_with_exactly_two_keys(self):
        self.run_role()
        self.assertEqual(self.profile.read_bytes(), SETTINGS)
        self.assertEqual(self.codex_home.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o600)
        self.assert_idempotent()

    def test_existing_codex_home_keeps_0755_permissions(self):
        self.codex_home.mkdir(mode=0o755)
        self.run_role()
        self.assertEqual(self.codex_home.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.profile.read_bytes(), SETTINGS)
        self.assert_idempotent()

    def test_existing_profile_permissions_are_tightened_to_0600(self):
        original = SETTINGS + STATE
        self.put(original)
        self.profile.chmod(0o644)
        self.run_role()
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.profile.read_bytes(), original)
        self.assert_idempotent()

    def test_both_missing_keys_use_new_file_order(self):
        self.put(STATE)
        self.run_role()
        self.assertEqual(self.profile.read_bytes(), SETTINGS + STATE)
        self.assert_idempotent()

    def test_table_like_lines_in_multiline_values_fail_without_writing(self):
        for prefix in [
            b'matrix = [\n  [1, 2],\n]\nsandbox_mode = "read-only"\n',
            b'instructions = """\n[see docs]\n"""\napproval_policy = "on-request"\n',
        ]:
            with self.subTest(prefix=prefix):
                original = prefix + STATE
                tomllib.loads(original.decode())
                self.put(original)
                self.profile.chmod(0o644)
                before = (self.profile.read_bytes(), self.profile.stat())
                for flags in [(), ("--check", "--diff")]:
                    output = self.run_role(*flags, success=False)
                    self.assertIn("TOML validation failed", output)
                    self.assertEqual(self.profile.read_bytes(), before[0])
                    self.assertEqual(self.profile.stat().st_mtime_ns, before[1].st_mtime_ns)
                    self.assertEqual(self.profile.stat().st_mode, before[1].st_mode)

    def test_missing_top_level_keys_cannot_hide_in_multiline_string(self):
        original = b'instructions = \'\'\'\n' + SETTINGS + b"'''\n" + STATE
        self.put(original)
        output = self.run_role(success=False)
        self.assertIn("Required sandbox settings are not top-level", output)
        self.assertEqual(self.profile.read_bytes(), original)

    def test_managed_key_text_inside_string_is_not_overwritten(self):
        original = (b'instructions = """\n' + SETTINGS.replace(b'never', b'on-request')
                    + b'"""\n' + SETTINGS + STATE)
        self.put(original)
        output = self.run_role(success=False)
        self.assertIn("Update would alter another TOML value", output)
        self.assertEqual(self.profile.read_bytes(), original)

    def test_invalid_toml_fails_without_writing(self):
        original = b'matrix = [\n' + STATE
        self.put(original)
        self.run_role(success=False)
        self.assertEqual(self.profile.read_bytes(), original)

    def test_wrong_or_missing_keys_are_top_level_and_state_is_unchanged(self):
        for prefix in [b'sandbox_mode = "read-only"\napproval_policy = "on-request"\n',
                       b'approval_policy = "never"\n',
                       b'sandbox_mode = "workspace-write"\n', b'']:
            with self.subTest(prefix=prefix):
                unrelated = b'# Keep this comment\nmodel = "sample-model"\n\n'
                self.put(prefix + unrelated + STATE)
                self.run_role()
                content = self.profile.read_bytes()
                parsed = tomllib.loads(content.decode())
                self.assertEqual(parsed["sandbox_mode"], "workspace-write")
                self.assertEqual(parsed["approval_policy"], "never")
                self.assertTrue(content.endswith(unrelated + STATE))
                self.assert_idempotent()

    def test_keys_are_corrected_without_tables(self):
        self.put(b'# no tables\nsandbox_mode = "read-only"\napproval_policy = "on-request"')
        self.run_role()
        self.assertEqual(self.profile.read_bytes(), b'# no tables\n' + SETTINGS.rstrip(b'\n'))
        self.assert_idempotent()

    def test_quoted_keys_preserve_indented_tables_crlf_and_final_line(self):
        state = STATE.replace(b"[tui", b" \t[tui").replace(b"\n", b"\r\n").rstrip(b"\r\n")
        self.put(b'  "sandbox_mode" = "read-only"\r\n'
                 b"  'approval_policy' = 'on-request'\r\n" + state)
        self.run_role()
        self.assertEqual(self.profile.read_bytes(), SETTINGS.replace(b"\n", b"\r\n") + state)
        parsed = tomllib.loads(self.profile.read_text())
        self.assertEqual(parsed["sandbox_mode"], "workspace-write")
        self.assertEqual(parsed["approval_policy"], "never")
        self.assert_idempotent()

    def test_unset_and_empty_codex_home_use_default(self):
        for override in [None, ""]:
            with self.subTest(override=override):
                if override is None:
                    self.facts.pop("CODEX_HOME")
                    self.env.pop("CODEX_HOME")
                else:
                    self.facts["CODEX_HOME"] = self.env["CODEX_HOME"] = override
                self.run_role()
                self.assertEqual((self.home / ".codex/cao-writable.config.toml").read_bytes(), SETTINGS)
                self.assertFalse(self.codex_home.exists())

    def test_check_mode_preserves_existing_state_and_creates_nothing(self):
        self.run_role("--check", "--diff")
        self.assertFalse(self.codex_home.exists())
        self.put(b'sandbox_mode = "read-only"\n' + STATE)
        before = (self.profile.read_bytes(), self.profile.stat().st_mtime_ns)
        self.run_role("--check", "--diff")
        self.assertEqual((self.profile.read_bytes(), self.profile.stat().st_mtime_ns), before)

    def test_diff_never_exposes_trust_hashes_when_profile_changes(self):
        state = (b'[hooks.state."/fixture/hooks/near-change.json"]\n'
                 b'trusted_hash = "made-up-diff-hash"\n\n' + STATE)
        original = SETTINGS.replace(b'workspace-write', b'read-only') + state
        hashes = [entry["trusted_hash"] for entry in tomllib.loads(state.decode())["hooks"]["state"].values()]
        for flags in [("--diff",), ("--check", "--diff")]:
            with self.subTest(flags=flags):
                self.put(original)
                before = self.profile.stat().st_mtime_ns
                output = self.run_role(*flags)
                self.assertRegex(output, r"changed=1\s")
                self.assertFalse(any(value in output for value in hashes),
                                 "Ansible output exposed a fixture trust hash")
                if "--check" in flags:
                    self.assertEqual(self.profile.read_bytes(), original)
                    self.assertEqual(self.profile.stat().st_mtime_ns, before)
                else:
                    self.assertEqual(self.profile.read_bytes(), SETTINGS + state)

    def test_uv_validates_with_a_restricted_target_path(self):
        # The role must supply PATH and ignore an unrelated project's Python requirement
        (self.root / "pyproject.toml").write_text(
            '[project]\nname = "unrelated"\nversion = "0.0.0"\nrequires-python = "<3.11"\n')
        original = SETTINGS.replace(b'workspace-write', b'read-only') + STATE
        self.put(original)
        for flags in [("--check", "--diff"), ()]:
            with self.subTest(flags=flags):
                output = self.run_role(*flags)
                self.assertRegex(output, r"changed=1\s")
                self.assertEqual(self.profile.read_bytes(), original if flags else SETTINGS + STATE)
        self.assertTrue(self.uv_runs.exists(), "Validation did not run through uv")
        self.assertEqual(self.uv_runs.read_text().splitlines(), ["run", "run"])
        self.assertFalse((self.root / ".venv").exists())
        self.assertFalse((self.root / "uv.lock").exists())


if __name__ == "__main__":
    unittest.main()
