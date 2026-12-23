"""Install or independently verify the native Apple Silicon Moshi client."""

import http.client
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile


APPLICATIONS = Path("/Applications")
BUNDLE = "Moshi.app"
# The official Desktop link is mutable. Pin the Developer ID requirement from
# Moshi's signed bundle, independently of the downloaded image and its plist.
REQUIREMENT = (
    'identifier "app.getmoshi.desktop" and anchor apple generic '
    'and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
    'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
    'and certificate leaf[subject.OU] = "FL442366Y7"'
)


def verify(app):
    binary = app / "Contents/MacOS/Moshi"
    if app.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError(f"Missing or invalid Moshi executable in {app}")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict",
                    "-R=" + REQUIREMENT, app], check=True)
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    if info.get("CFBundleIdentifier") != "app.getmoshi.desktop" or info.get("CFBundleExecutable") != "Moshi":
        raise ValueError(f"Unexpected Moshi bundle in {app}")
    minimum = info.get("LSMinimumSystemVersion", "13.0")
    if tuple(map(int, platform.mac_ver()[0].split("."))) < tuple(map(int, minimum.split("."))):
        raise ValueError(f"{app} requires macOS {minimum} or later")
    subprocess.run(["/usr/bin/lipo", binary, "-verify_arch", "arm64"], check=True)
    subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "execute", app], check=True)


def download(image):
    # https://getmoshi.app/desktop links directly here. Reject redirects and
    # use the system Python's HTTPS certificate checks. Never run an installer.
    connection = http.client.HTTPSConnection("cdn.getmoshi.app", timeout=60)
    try:
        connection.request("GET", "/desktop-go/moshi-go-arm64.dmg")
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"Moshi Desktop download returned HTTP {response.status}")
            with image.open("xb") as output:
                shutil.copyfileobj(response, output)
    finally:
        connection.close()


def install():
    # Stage on the same filesystem for a single no-clobber move. Keep the
    # mount outside the recursive cleanup tree even if detach fails.
    with tempfile.TemporaryDirectory(dir=APPLICATIONS, prefix=".ideos-moshi-") as directory:
        image = Path(directory) / "Moshi.dmg"
        staged = Path(directory) / BUNDLE
        download(image)
        mount = Path(tempfile.mkdtemp(prefix="ideos-moshi-"))
        try:
            subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse",
                            "-noautoopen", "-mountpoint", mount, image], check=True)
            try:
                source = mount / BUNDLE
                if source.is_symlink() or not source.is_dir():
                    raise ValueError(f"Expected {BUNDLE} at the root of the Moshi disk image")
                subprocess.run(["/usr/bin/ditto", source, staged], check=True)
            finally:
                subprocess.run(["/usr/bin/hdiutil", "detach", mount], check=True)
        finally:
            # hdiutil may already have removed its mount point.
            if mount.exists() and not mount.is_mount():
                mount.rmdir()
        verify(staged)
        subprocess.run(["/bin/mv", "-n", staged, APPLICATIONS], check=True)
        if staged.exists():
            raise ValueError("Moshi appeared during installation. Check it and retry")


def provision(mode):
    # Treat broken links and incomplete bundles as conflicts, never as a
    # request to overwrite them. A per-user install also satisfies this role.
    for app in (APPLICATIONS / BUNDLE, Path.home() / "Applications" / BUNDLE):
        if app.exists() or app.is_symlink():
            verify(app)
            return False
    if mode != "install":
        raise ValueError("Moshi Desktop is missing")
    install()
    verify(APPLICATIONS / BUNDLE)
    return True


if __name__ == "__main__":
    try:
        if sys.argv[1:] not in (["install"], ["verify"]):
            raise ValueError("Expected install or verify")
        if provision(sys.argv[1]):
            print("changed")
    except (OSError, ValueError, http.client.HTTPException, subprocess.CalledProcessError,
            plistlib.InvalidFileException) as error:
        sys.exit(f"{error}. Check Moshi Desktop at https://getmoshi.app/desktop and retry")
