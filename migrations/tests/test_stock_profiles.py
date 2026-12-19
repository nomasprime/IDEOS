"""Stock-profile retirement through the real runner and installed CAO Python."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import test_migrations
from migrations.files.remove_addy_skills import stock_profile_matches, without_top_level_keys

REPO = test_migrations.REPO
MIGRATION = "2026-12-18-stock-profiles"
NAMES = ("code_supervisor", "developer", "reviewer")


class StockProfilesTest(unittest.TestCase):
    stub = test_migrations.MigrationTest.stub
    put = test_migrations.MigrationTest.put
    run_runner = test_migrations.MigrationTest.run_runner
    snapshot = test_migrations.MigrationTest.snapshot

    def setUp(self):
        test_migrations.MigrationTest.setUp(self)
        for path in (self.migration_repo / "migrations").glob("*.yml"):
            path.unlink()
        shutil.copyfile(REPO / "migrations" / (MIGRATION + ".yml"),
                        self.migration_repo / "migrations" / (MIGRATION + ".yml"))
        self.marker = self.marker.parent / (MIGRATION + ".done")
        self.cao = Path(self.facts["CAO_HOME_DIR"])
        self.replacements = self.home / ".local/share/ideos/cao/agents"
        shutil.copytree(REPO / "roles/ideos-cao/files/agents", self.replacements)
        self.settings = self.cao / "settings.json"
        self.put(self.settings, {"agents": {"extra_dirs": [str(self.replacements)]}})
        code = """from importlib import resources
import json
root = resources.files('cli_agent_orchestrator.agent_store')
print(json.dumps({name: (root / (name + '.md')).read_text()
                  for name in ('code_supervisor', 'developer', 'reviewer')}))
"""
        result = subprocess.run([str(self.cao_python), "-c", code], cwd=self.home,
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.builtins = json.loads(result.stdout)
        # Initialize CAO's runtime folders before no-change snapshots.
        self.verify_stock()

    def stamped(self, name):
        return self.builtins[name].replace("---\n", f"---\nx-cao-source-stem: '{name}'\n", 1)

    def context_copies(self):
        for name in NAMES:
            self.put(self.cao / "agent-context" / (name + ".md"), self.stamped(name))

    def verify_stock(self):
        code = """import json
from cli_agent_orchestrator.utils.agent_profiles import _read_agent_profile_source
print(json.dumps({name: _read_agent_profile_source(name)
                  for name in ('code_supervisor', 'developer', 'reviewer')}))
"""
        result = subprocess.run([str(self.cao_python), "-c", code], cwd=self.home,
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, text in json.loads(result.stdout).items():
            self.assertIn(text, (self.builtins[name], self.stamped(name)))

    def copies(self, position="end"):
        for name, text in self.builtins.items():
            fields = "provider: codex\ncodexProfile: cao-writable\n" if name == "developer" else "provider: claude_code\n"
            if position == "start":
                text = text.replace("---\n", "---\n" + fields, 1)
            else:
                text = text.replace("\n---\n", "\n" + fields + "---\n", 1)
            self.put(self.cao / "agent-store" / (name + ".md"), text)

    def assert_untouched_failure(self):
        before = self.snapshot()
        output = self.run_runner(success=False)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.snapshot(), before)
        return output

    def test_clean_account_and_second_run(self):
        self.run_runner()
        self.assertTrue(self.marker.exists())
        self.verify_stock()
        before = self.snapshot()
        self.assertRegex(self.run_runner(), r"changed=0\s")
        self.assertEqual(self.snapshot(), before)

    def test_clean_account_runs_all_migrations_in_order(self):
        for name in (test_migrations.MIGRATION, test_migrations.HERDR_MIGRATION):
            shutil.copyfile(REPO / "migrations" / (name + ".yml"),
                            self.migration_repo / "migrations" / (name + ".yml"))
        self.run_runner()
        self.assertEqual({p.stem for p in self.marker.parent.glob("*.done")},
                         {test_migrations.MIGRATION, test_migrations.HERDR_MIGRATION, MIGRATION})
        self.verify_stock()

    def test_copies_removed_and_context_and_codex_state_untouched(self):
        self.copies()
        self.context_copies()
        self.put(Path(self.facts["CODEX_HOME"]) / "cao-writable.config.toml", 'sandbox_mode = "workspace-write"\n# saved state\n')
        self.put(self.cao / "agent-store/unrelated.md", "Unrelated profile")
        keep = {p: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.home.rglob("*") if p.is_file() and
                ("agent-context" in p.parts or p.name in ("cao-writable.config.toml", "unrelated.md"))}
        self.run_runner()
        for name in NAMES:
            self.assertFalse((self.cao / "agent-store" / (name + ".md")).exists())
        self.verify_stock()
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in keep}, keep)
        # Simulate deletion completing before the runner wrote its marker.
        self.marker.unlink()
        self.assertFalse(json.loads(self.run_script().stdout)["changed"])
        self.run_runner()
        self.assertTrue(self.marker.exists())

    def run_script(self):
        result = subprocess.run([str(self.cao_python), str(test_migrations.SCRIPT), "--stock-profiles"],
                                cwd=self.home, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_any_other_edit_blocks_all_deletions(self):
        self.copies()
        path = self.cao / "agent-store/reviewer.md"
        original = path.read_text()
        for changed in [original + "Local body edit\n",
                        original.replace("description:", "description: changed #", 1),
                        original.replace("mcpServers:\n", "mcpServers:\n  provider: nested\n", 1),
                        original + "provider: body text\n", original.replace("\n", "\r\n"),
                        original.replace("\n---\n", "\n# extra comment\n---\n", 1)]:
            with self.subTest(changed=changed[-45:]):
                path.write_bytes(changed.encode())
                self.assertIn(str(path), self.assert_untouched_failure())

    def test_missing_unregistered_disabled_and_shadowed_replacements_block_deletion(self):
        self.copies()
        target = self.replacements / "ideos_reviewer.md"
        original = target.read_text()
        target.unlink()
        self.assertIn(str(target), self.assert_untouched_failure())
        self.put(target, original)
        for settings in [{"agents": {"extra_dirs": []}},
                         {"agents": {"extra_dirs": [str(self.replacements)],
                                     "disabled_dirs": [str(self.replacements)]}}]:
            self.put(self.settings, settings)
            self.assertIn("IDEOS replacement", self.assert_untouched_failure())
        self.put(self.settings, {"agents": {"extra_dirs": [str(self.replacements)]}})
        shadow = self.cao / "agent-store/ideos_reviewer.md"
        self.put(shadow, "A different local reviewer")
        self.assertIn(str(shadow), self.assert_untouched_failure())

    def test_partial_earlier_run_completes(self):
        self.copies()
        (self.cao / "agent-store/code_supervisor.md").unlink()
        self.run_runner()
        self.assertTrue(self.marker.exists())
        self.verify_stock()

    def test_nonstock_context_fails_before_deletion_and_retry_completes(self):
        self.copies()
        path = self.cao / "agent-context/reviewer.md"
        self.put(path, "Other reviewer")
        self.assertIn(str(path), self.assert_untouched_failure())
        self.assertEqual(path.read_text(), "Other reviewer")
        self.put(path, self.builtins["reviewer"])
        self.run_runner()
        self.verify_stock()

    def test_check_tags_skip_tags_and_start_at_change_nothing(self):
        self.copies()
        before = self.snapshot()
        for flags in [("--check",), ("--tags", "unrelated"), ("--skip-tags", "unrelated"),
                      ("--start-at-task", "run pending IDEOS migrations")]:
            with self.subTest(flags=flags):
                output = self.run_runner(*flags)
                self.assertIn("Pending migration: " + MIGRATION, output)
                self.assertRegex(output, r"changed=0\s")
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.snapshot(), before)

    def test_only_top_level_yaml_fields_are_removed_without_reserialization(self):
        stock = "---\nname: developer\nmcpServers:\n  provider: nested\n---\nprovider: body\n"
        for fields in ['provider: codex\ncodexProfile: cao-writable\n',
                       '"provider": codex\n\'codexProfile\': cao-writable\n',
                       'provider: |\n  codex\ncodexProfile: cao-writable\n']:
            self.assertEqual(without_top_level_keys(stock.replace("---\n", "---\n" + fields, 1), {"provider", "codexProfile"}), stock)
        self.assertEqual(without_top_level_keys(stock, {"provider", "codexProfile"}), stock)

    def test_provider_keys_at_start_and_end_of_frontmatter(self):
        self.context_copies()
        for position in ("start", "end"):
            with self.subTest(position=position):
                self.copies(position)
                self.assertTrue(json.loads(self.run_script().stdout)["changed"])
                for name in NAMES:
                    self.assertFalse((self.cao / "agent-store" / (name + ".md")).exists())
                self.verify_stock()

    def test_hand_edited_copies_with_no_markers_complete_all_migrations(self):
        self.copies()
        self.context_copies()
        context = {p: (p.read_bytes(), p.stat().st_mtime_ns)
                   for p in (self.cao / "agent-context").glob("*.md")}
        for name in (test_migrations.MIGRATION, test_migrations.HERDR_MIGRATION):
            shutil.copyfile(REPO / "migrations" / (name + ".yml"),
                            self.migration_repo / "migrations" / (name + ".yml"))
        self.assertFalse(self.marker.parent.exists())
        self.run_runner()
        self.assertEqual({p.stem for p in self.marker.parent.glob("*.done")},
                         {test_migrations.MIGRATION, test_migrations.HERDR_MIGRATION, MIGRATION})
        self.verify_stock()
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in context}, context)
        for name in NAMES:
            self.assertFalse((self.cao / "agent-store" / (name + ".md")).exists())

    def test_no_pending_files_do_not_require_replacements(self):
        for state in ("missing", "disabled", "unregistered"):
            with self.subTest(state=state):
                if self.marker.exists():
                    self.marker.unlink()
                shutil.rmtree(self.replacements)
                if state != "missing":
                    shutil.copytree(REPO / "roles/ideos-cao/files/agents", self.replacements)
                settings = {"agents": {"extra_dirs": [str(self.replacements)]}}
                if state == "disabled":
                    settings["agents"]["disabled_dirs"] = [str(self.replacements)]
                elif state == "unregistered":
                    settings["agents"]["extra_dirs"] = []
                self.put(self.settings, settings)
                self.run_runner()
                self.assertTrue(self.marker.exists())
                self.verify_stock()
                if state == "missing":
                    self.replacements.mkdir()

    def test_no_pending_files_still_require_stock_postcheck(self):
        shutil.rmtree(self.replacements)
        path = self.cao / "agent-context/reviewer.md"
        self.put(path, "Not the stock reviewer")
        self.assertIn(str(path), self.assert_untouched_failure())

    def test_remaining_candidate_validation_includes_hidden_extra_dirs(self):
        self.copies()
        self.context_copies()
        path = self.home / "other profiles/reviewer/agent.md"
        self.put(path, self.stamped("reviewer") + "Local edit\n")
        self.put(self.settings, {"agents": {"extra_dirs": [str(self.replacements), str(path.parent.parent)]}})
        self.assertIn(str(path), self.assert_untouched_failure())
        self.put(path, self.stamped("reviewer"))
        self.run_runner()
        self.verify_stock()

    def test_invalid_stems_and_other_differences_fail_before_deletion(self):
        self.copies()
        self.context_copies()
        path = self.cao / "agent-context/reviewer.md"
        builtin = self.builtins["reviewer"]
        stamp = "x-cao-source-stem: 'reviewer'\n"
        variants = [self.stamped("reviewer").replace(stamp, replacement, 1)
                    for replacement in ["x-cao-source-stem: 'developer'\n",
                                        "x-cao-source-stem: null\n",
                                        "x-cao-source-stem: [reviewer]\n",
                                        "!custom x-cao-source-stem: reviewer\n",
                                        stamp + "!custom x-cao-source-stem: reviewer\n",
                                        stamp + stamp]]
        variants += [builtin.replace("mcpServers:\n", "mcpServers:\n  " + stamp, 1),
                     builtin + stamp, self.stamped("reviewer") + "Local edit\n",
                     self.stamped("reviewer").replace("\n---\n", "\nprovider: claude_code\n---\n", 1)]
        for text in variants:
            with self.subTest(text=text[:90]):
                self.put(path, text)
                self.assertIn(str(path), self.assert_untouched_failure())

    def test_stem_tolerance_is_exact_and_provider_tolerance_is_opt_in(self):
        for name in NAMES:
            builtin = self.builtins[name]
            self.assertTrue(stock_profile_matches(self.stamped(name), builtin, name))
            pinned = self.stamped(name).replace("\n---\n", "\nprovider: codex\n---\n", 1)
            self.assertFalse(stock_profile_matches(pinned, builtin, name))
            self.assertTrue(stock_profile_matches(pinned, builtin, name, tolerate_provider_keys=True))
            self.assertFalse(stock_profile_matches(pinned + "Edited\n", builtin, name, tolerate_provider_keys=True))
            wrong = pinned.replace(f"x-cao-source-stem: '{name}'", "x-cao-source-stem: 'wrong'", 1)
            self.assertFalse(stock_profile_matches(wrong, builtin, name, tolerate_provider_keys=True))

    def test_real_host_layout_copied_read_only_and_migrated_in_temp_home(self):
        # Opt in on the reviewed host; other accounts use the portable stamped
        # fixtures above. Only these six named Markdown sources are ever read.
        source = os.environ.get("IDEOS_TEST_CAO_PROFILE_SOURCE")
        if not source:
            self.skipTest("Set IDEOS_TEST_CAO_PROFILE_SOURCE to test a read-only host snapshot")
        source = Path(source)
        self.assertTrue(source.is_absolute())
        real_files = [source / directory / (name + ".md")
                      for directory in ("agent-store", "agent-context") for name in NAMES]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in real_files}
        for path in real_files:
            destination = self.cao / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
        for name in NAMES:
            fields = "provider: codex\ncodexProfile: cao-writable" if name == "developer" else "provider: claude_code"
            self.assertIn(fields + "\n---\n", (self.cao / "agent-store" / (name + ".md")).read_text())
            self.assertEqual((self.cao / "agent-context" / (name + ".md")).read_text(), self.stamped(name))
        context = {p: (p.read_bytes(), p.stat().st_mtime_ns)
                   for p in (self.cao / "agent-context").glob("*.md")}
        # This is the requested rehearsal: execute the real script on the copy,
        # never against the source account. No bootstrap or provider is launched.
        self.assertTrue(json.loads(self.run_script().stdout)["changed"])
        self.verify_stock()
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in context}, context)
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in real_files}, before)
        self.assertFalse(json.loads(self.run_script().stdout)["changed"])
