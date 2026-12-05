"""Exercise real provider CLIs without installing plugins into the user's accounts."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROLE = Path(__file__).resolve().parents[1]
CAO = ROLE.parent / "aws-cao/files"
sys.path.insert(0, str(ROLE / "files"))
from refresh import Providers, refresh


class RefreshTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        self.env = dict(os.environ, HOME=str(self.root), CODEX_HOME=str(self.root / "codex"),
                        CLAUDE_CONFIG_DIR=str(self.root / "claude"),
                        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        codex = Path(self.env["CODEX_HOME"])
        codex.mkdir()
        shutil.copy(CAO / "codex/cao-writable.config.toml", codex)
        self.put(".claude-plugin/plugin.json", {"name": "agent-skills", "version": "1.0.0",
                 "skills": "./skills", "commands": ["./.claude/commands", "./commands"]})
        self.put(".codex-plugin/plugin.json", {"name": "agent-skills", "version": "1.0.0", "skills": "./skills"})
        self.put(".claude-plugin/marketplace.json", {"name": "addy-agent-skills",
                 "owner": {"name": "Test"}, "plugins": [{"name": "agent-skills",
                 "source": {"source": "github", "repo": "addyosmani/agent-skills"}}]})
        self.put(".agents/plugins/marketplace.json", {"name": "agent-skills",
                 "plugins": [{"name": "agent-skills", "source": {"source": "local", "path": "./"}}]})
        for name in ("incremental-implementation", "test-driven-development", "code-review-and-quality"):
            self.put(f"skills/{name}/SKILL.md", f"---\nname: {name}\ndescription: Test skill\n---\nSee `references/shared/check.md`")
            self.put(f"skills/{name}/references/shared/check.md", "Check")
        for cmd in "a11y build code-simplify constraints plan review ship spec test webperf".split():
            self.put(f".claude/commands/{cmd}.md", "---\ndescription: Test command\n---\nReview")
        self.put("commands/extra.md", "---\ndescription: Extra command\n---\nExtra")
        for name in ["code-reviewer", "security-auditor", "test-engineer"]:
            self.put(f"agents/{name}.md", f"---\nname: {name}\ndescription: Test agent\n---\nReview")
        self.git("init", "-q")
        self.commit("original")
        self.state = self.root / "state"
        settings = Path(self.env["CLAUDE_CONFIG_DIR"]) / "settings.json"
        settings.parent.mkdir()
        self.moshi_hooks = {"Stop": [{"hooks": [{"type": "command", "command":
            "'/opt/homebrew/bin/moshi-hook' claude-hook"}]}]}
        self.moshi_plugin = str(settings.parent / "moshi-plugin")
        settings.write_text(json.dumps({"hooks": self.moshi_hooks, "env": {
            "KEEP_THIS": "yes", "CLAUDE_CODE_PLUGIN_DIRS": self.moshi_plugin}}))
        (codex / "config.toml").write_text('model_reasoning_effort = "medium"\n')

    def put(self, filename, payload):
        path = self.upstream / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload))

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
                   "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                   "-c", "commit.gpgSign=false", "-C", str(self.upstream), *args], text=True).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def refresh(self, *, success=True):
        result = subprocess.run([sys.executable, str(ROLE / "files/refresh.py"),
                  "--state-dir", str(self.state), "--source", str(self.upstream),
                  "--agents-dir", str(self.root / "agents"), "--agent-store", str(CAO / "agent-store")],
                  cwd=self.root, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def status(self):
        return json.loads((self.state / "status.json").read_text())

    def test_simultaneous_refreshes_serialize(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = [pool.submit(self.refresh) for _ in range(2)]
            changes = sorted(run.result().split()[0] for run in runs)
        self.assertEqual(changes, ["changed", "unchanged"])
        self.assertEqual(self.status(), {"status": "ready", "revision": self.git("rev-parse", "HEAD")})

    def test_renamed_developer_skill_retains_pair_until_upstream_recovers(self):
        self.refresh()
        good = self.status()
        skill = self.upstream / "skills/incremental-implementation"
        renamed = skill.with_name("renamed-skill")
        skill.rename(renamed)
        (renamed / "SKILL.md").write_text((renamed / "SKILL.md").read_text().replace(skill.name, renamed.name))
        rejected = self.commit("rename a managed skill")
        failure = self.refresh(success=False)
        self.assertIn(skill.name, failure)
        self.assertIn(rejected, failure)
        self.assertEqual(self.status(), good)
        self.git("revert", "--no-edit", "HEAD")
        self.refresh()
        self.assertEqual(self.status(), {"status": "ready", "revision": self.git("rev-parse", "HEAD")})

    def test_fresh_idempotent_same_version_and_rejection(self):
        self.refresh()
        original = self.status()
        self.assertEqual(original["status"], "ready")
        self.assertIn("unchanged", self.refresh())
        skill = "skills/incremental-implementation/SKILL.md"
        self.put(skill, (self.upstream / skill).read_text() + "\nChanged content")
        second = self.commit("new code same version")
        self.refresh()
        self.assertEqual(self.status()["revision"], second)
        cache = next((Path(self.env["CODEX_HOME"]) / "plugins/cache/agent-skills/agent-skills").glob("*/" + skill))
        self.assertIn("Changed content", cache.read_text())
        cache.write_text("stale")
        self.refresh()
        self.assertIn("Changed content", cache.read_text())
        (self.upstream / ".claude/commands/build.md").unlink()
        self.commit("missing build")
        self.assertIn("build", self.refresh(success=False))
        self.assertEqual(self.status()["revision"], second)
        self.assertEqual(self.status()["status"], "ready")

    def test_failed_switch_and_offline_interruption_recover_both_providers(self):
        self.refresh()
        good = self.status()["revision"]
        self.put("commands/extra.md", "---\ndescription: Changed\n---\nSame version replacement")
        rejected = self.commit("change the command")
        live = self.env["CODEX_HOME"]
        native_cli = Providers.cli

        def inject(failure):
            def cli(pair, *args):
                if (pair.env["CODEX_HOME"] == live and pair.market.name == rejected
                        and args[:3] == ("codex", "plugin", "add")):
                    raise failure
                return native_cli(pair, *args)
            return patch.object(Providers, "cli", cli)

        def run_in_process():
            refresh(self.state, str(self.upstream), self.env, CAO / "agent-store", self.root / "agents")

        with inject(RuntimeError("second provider failed")):
            with self.assertRaisesRegex(RuntimeError, "restored " + good):
                run_in_process()
        self.assertEqual(self.status(), {"status": "ready", "revision": good})

        with inject(KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                run_in_process()
        self.assertEqual(self.status(), {"status": "refreshing", "revision": good, "candidate": rejected})
        self.upstream.rename(self.root / "offline")
        self.assertIn("restored " + good, self.refresh(success=False))
        self.assertEqual(self.status(), {"status": "ready", "revision": good})
        restored = Providers(self.state / "versions" / good, self.env, CAO / "agent-store")
        restored.verify()
        settings = json.loads((Path(self.env["CLAUDE_CONFIG_DIR"]) / "settings.json").read_text())
        self.assertEqual(settings["env"]["KEEP_THIS"], "yes")
        self.assertEqual(settings["hooks"], self.moshi_hooks)
        self.assertEqual(settings["env"]["CLAUDE_CODE_PLUGIN_DIRS"], self.moshi_plugin)
        self.assertIn('model_reasoning_effort = "medium"', (Path(live) / "config.toml").read_text())

    def test_first_install_rejects_missing_references_before_live_registration(self):
        (self.upstream / "skills/code-review-and-quality/references/shared/check.md").unlink()
        self.commit("broken reviewer reference")
        self.assertIn("missing references/shared/check.md", self.refresh(success=False))
        self.assertEqual(self.status()["status"], "unverified")
        settings = json.loads((Path(self.env["CLAUDE_CONFIG_DIR"]) / "settings.json").read_text())
        self.assertNotIn("enabledPlugins", settings)
