"""No network, real disk images, Applications writes or GUI launches."""
import io
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from roles.moshi.files import desktop


class DesktopTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.apps = self.home / "System Applications"
        self.apps.mkdir()
        self.app = self.apps / "Moshi.app"
        self.failure = None
        self.commands = []
        self.patch(desktop, "APPLICATIONS", self.apps)
        self.patch(Path, "home", return_value=self.home)
        self.patch(desktop.platform, "mac_ver", return_value=("14.1", "", "arm64"))
        self.patch(desktop.subprocess, "run", side_effect=self.command)
        self.https = self.patch(desktop.http.client, "HTTPSConnection")
        response = io.BytesIO(b"image")
        response.status = 200
        self.https.return_value.getresponse.return_value = response

    def patch(self, *args, **kwargs):
        change = patch.object(*args, **kwargs)
        self.addCleanup(change.stop)
        return change.start()

    def bundle(self, path, identifier="app.getmoshi.desktop", minimum="13.0"):
        binary = path / "Contents/MacOS/Moshi"
        binary.parent.mkdir(parents=True)
        binary.touch(mode=0o755)
        (path / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": identifier, "CFBundleExecutable": "Moshi",
            "LSMinimumSystemVersion": minimum,
        }))

    def command(self, args, *, check):
        self.assertTrue(check)
        name = Path(args[0]).name
        if name == "hdiutil":
            name = args[1]
        self.commands.append(name)
        if self.failure == name:
            raise subprocess.CalledProcessError(1, args)
        if name == "attach":
            self.assertTrue({"-readonly", "-nobrowse", "-noautoopen"}.issubset(args))
            self.assertEqual(args[-1].read_bytes(), b"image")
            self.bundle(args[-2] / "Moshi.app")
        elif name == "detach":
            shutil.rmtree(args[-1] / "Moshi.app")
        elif name == "ditto":
            shutil.copytree(args[1], args[2])
        elif name == "codesign":
            self.assertTrue({"--deep", "--verify", "--strict"}.issubset(args))
            self.assertIn("FL442366Y7", args[-2])
            self.assertIn("app.getmoshi.desktop", args[-2])
            self.assertIn("anchor apple generic", args[-2])
        elif name == "mv":
            self.assertEqual(args[1], "-n")
            self.assertEqual(args[-1], self.apps)
            if self.failure == "race":
                self.app.mkdir()
            else:
                args[2].rename(self.app)
        else:
            self.assertIn(name, ("lipo", "spctl"))

    def test_fresh_install_verify_and_rerun(self):
        self.assertTrue(desktop.provision("install"))
        self.https.assert_called_once_with("cdn.getmoshi.app", timeout=60)
        self.https.return_value.request.assert_called_once_with("GET", "/desktop-go/moshi-go-arm64.dmg")
        self.assertEqual(self.commands, ["attach", "ditto", "detach", "codesign", "lipo",
                                         "spctl", "mv", "codesign", "lipo", "spctl"])
        self.assertFalse(desktop.provision("verify"))
        self.assertFalse(desktop.provision("install"))
        self.assertEqual(list(self.apps.iterdir()), [self.app])
        self.assertEqual(self.https.call_count, 1)

    def test_user_install_and_missing_verify_never_download(self):
        with self.assertRaises(ValueError):
            desktop.provision("verify")
        self.bundle(self.home / "Applications/Moshi.app")
        self.assertFalse(desktop.provision("install"))
        self.assertEqual(self.commands, ["codesign", "lipo", "spctl"])
        self.assertFalse(self.app.exists())
        self.https.assert_not_called()

    def test_invalid_existing_app_is_preserved(self):
        for identifier, minimum in (("other.app", "13.0"), ("app.getmoshi.desktop", "15.0")):
            self.bundle(self.app, identifier, minimum)
            with self.assertRaises(ValueError):
                desktop.provision("install")
            self.assertTrue(self.app.is_dir())
            shutil.rmtree(self.app)
        self.app.symlink_to(self.home / "missing")
        with self.assertRaises(ValueError):
            desktop.provision("install")
        self.assertTrue(self.app.is_symlink())
        self.https.assert_not_called()

    def test_download_rejects_redirect(self):
        self.https.return_value.getresponse.return_value.status = 302
        with self.assertRaises(ValueError):
            desktop.provision("install")
        self.assertEqual(self.commands, [])
        self.assertEqual(list(self.apps.iterdir()), [])

    def test_errors_clean_up_and_prevent_publication(self):
        for failure in ("attach", "ditto", "codesign", "lipo", "spctl", "mv"):
            with self.subTest(failure=failure):
                self.failure = failure
                self.commands.clear()
                response = io.BytesIO(b"image")
                response.status = 200
                self.https.return_value.getresponse.return_value = response
                with self.assertRaises(subprocess.CalledProcessError):
                    desktop.provision("install")
                self.assertEqual(list(self.apps.iterdir()), [])
                if failure != "attach":
                    self.assertIn("detach", self.commands)
                if failure != "mv":
                    self.assertNotIn("mv", self.commands)

    def test_failed_detach_preserves_mount_and_prevents_publication(self):
        self.failure = "detach"
        # Simulate a busy volume inside the fixture so teardown owns the fake mount.
        self.patch(desktop.tempfile, "tempdir", str(self.home))
        self.patch(Path, "is_mount", return_value=True)
        with self.assertRaises(subprocess.CalledProcessError) as error:
            desktop.provision("install")
        mount = error.exception.cmd[-1]
        self.assertEqual(error.exception.cmd, ["/usr/bin/hdiutil", "detach", mount])
        self.assertEqual(self.commands, ["attach", "ditto", "detach"])
        self.assertTrue((mount / "Moshi.app/Contents/MacOS/Moshi").is_file())
        self.assertEqual(list(self.apps.iterdir()), [])

    def test_concurrent_install_is_not_overwritten(self):
        self.failure = "race"
        with self.assertRaisesRegex(ValueError, "appeared"):
            desktop.provision("install")
        self.assertEqual(list(self.app.iterdir()), [])
