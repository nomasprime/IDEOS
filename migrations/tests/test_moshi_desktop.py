"""Exercise the Desktop task and retirement through the temporary Ansible runner."""
import sys
import unittest

import yaml

import test_migrations


REPO = test_migrations.REPO
MIGRATION = "2026-12-22-moshi-desktop"


class MoshiMigrationTest(unittest.TestCase):
    stub = test_migrations.MigrationTest.stub
    run_runner = test_migrations.MigrationTest.run_runner

    def setUp(self):
        test_migrations.MigrationTest.setUp(self)
        migrations = self.migration_repo / "migrations"
        for path in migrations.glob("*.yml"):
            path.unlink()
        source = (REPO / "migrations" / (MIGRATION + ".yml")).read_text()
        (migrations / (MIGRATION + ".yml")).write_text(source.replace("/usr/bin/pgrep", str(self.bin / "pgrep")))
        self.marker = self.marker.parent / (MIGRATION + ".done")
        self.calls = self.root / "calls"
        self.failure = self.root / "fail"
        self.casks = self.root / "casks"
        self.casks.write_text("herdr-app\nother\n")
        common = f"""import os, sys
from pathlib import Path
args = sys.argv[1:]
fail = Path({str(self.failure)!r})
fault = fail.read_text() if fail.exists() else ''
with Path({str(self.calls)!r}).open('a') as log:
    print(*args, file=log)
if args[0] == fault:
    sys.exit(2)
"""
        self.stub("brew", common + f"""
casks = Path({str(self.casks)!r})
if args == ['list', '--cask', '--full-name']:
    print(casks.read_text())
else:
    assert args == ['uninstall', '--cask', 'homebrew/cask/herdr-app']
    assert os.environ['HOMEBREW_NO_AUTOREMOVE'] == '1'
    if fault != 'pinned':
        casks.write_text('other\\n')
""")
        self.stub("pgrep", common + """
# An assertion failure would exit 1, which pgrep reserves for no matches.
if args != ['-x', '-a', '(Herdr|herdr-app)']:
    sys.exit(2)
sys.exit(0 if fault == 'running' else 1)
""")
        self.stub("hc", common + "assert args == ['--version']")
        self.stub("moshi-hook", common + """
assert args == ['version']
print('moshi-hook v0.4.46' if fault == 'old' else 'moshi-hook v0.4.47')
""")
        self.helper = self.migration_repo / "roles/moshi/files/desktop.py"
        self.helper.parent.mkdir(parents=True)
        self.helper.write_text(common + """
assert args in (['install'], ['verify'])
if args == ['install']:
    print('simulated hdiutil output')
    print('changed')
""")

    def play(self, *flags, success=True, os_family="Darwin", arch="arm64", role=False):
        variables = {"ansible_os_family": os_family, "ansible_architecture": arch,
                     "ansible_facts": {"python": {"executable": sys.executable}}}
        tasks = []
        if role:
            desktop = next(task for task in yaml.safe_load((REPO / "roles/moshi/tasks/main.yml").read_text())
                           if "ansible.builtin.script" in task)
            self.assertEqual(desktop["ansible.builtin.script"]["cmd"], "desktop.py install")
            desktop["ansible.builtin.script"]["cmd"] = f"'{self.helper}' install"
            tasks.append(dict(desktop, vars=variables))
        runner = yaml.safe_load((REPO / "hosts.yml").read_text())[0]["post_tasks"][0]
        runner["ansible.builtin.include_tasks"]["file"] = str(self.runner)
        tasks.append(dict(runner, vars=variables))
        return self.run_runner(*flags, success=success, groups=("ideos",), tasks=tasks)

    def test_full_run_and_partial_retry(self):
        self.play(role=True)
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.casks.read_text(), "other\n")
        self.assertEqual(self.calls.read_text().splitlines(), [
            "install", "list --cask --full-name", "verify", "--version", "version",
            "-x -a (Herdr|herdr-app)", "uninstall --cask homebrew/cask/herdr-app", "list --cask --full-name"])
        self.calls.unlink()
        self.assertIn("changed=0", self.play())
        self.assertFalse(self.calls.exists())
        self.marker.unlink()
        self.casks.write_text("other/tap/herdr-app\nherdr-app-preview\n")
        self.play()
        self.assertEqual(self.calls.read_text(), "list --cask --full-name\n")
        self.assertTrue(self.marker.exists())

    def test_failures_leave_no_marker_and_retry(self):
        for failure in ("install", "list", "verify", "--version", "version", "old", "-x",
                        "running", "uninstall", "pinned"):
            with self.subTest(failure=failure):
                self.failure.write_text(failure)
                self.play(success=False, role=failure == "install")
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.casks.read_text(), "herdr-app\nother\n")
                self.assertEqual("uninstall" in self.calls.read_text(), failure in ("uninstall", "pinned"))
                self.calls.unlink()
        self.failure.unlink()
        self.play()
        self.assertTrue(self.marker.exists())

    def test_limited_runs_and_unsupported_hosts(self):
        for flags in (("--check",), ("--tags", "unrelated"), ("--skip-tags", "other")):
            with self.subTest(flags=flags):
                self.assertIn("Pending migration", self.play(*flags, role=True))
                self.assertFalse(self.marker.exists())
                # Skipping an unrelated tag still executes ordinary role tasks.
                if flags[0] == "--skip-tags":
                    self.assertEqual(self.calls.read_text(), "install\n")
                    self.calls.unlink()
                else:
                    self.assertFalse(self.calls.exists())
        for family, arch in (("Debian", "arm64"), ("Darwin", "x86_64")):
            self.play(os_family=family, arch=arch, role=True)
            self.assertTrue(self.marker.exists())
            self.marker.unlink()
            self.assertFalse(self.calls.exists())
