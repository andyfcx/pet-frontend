import hashlib
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from packaging.tags import sys_tags
from packaging.version import Version

from biometeo_frontend import updater
from biometeo_frontend.tui.app import BiometeoTUIApp
from biometeo_frontend.tui.widgets.update_dialog import UpdateDialog


def wheel_file(version: str, tag: str = "", **extra) -> dict:
    tag = tag or str(next(iter(sys_tags())))
    return {
        "filename": f"biometeo-{version}-{tag}.whl",
        "url": f"https://example.invalid/{version}.whl",
        "digests": {"sha256": "0" * 64},
        **extra,
    }


class IsolatedDataDir(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {updater.DATA_DIR_ENV: temp.name})
        env.start()
        self.addCleanup(env.stop)


class SelectReleaseTests(IsolatedDataDir):
    def test_skips_releases_without_a_compatible_wheel(self) -> None:
        releases = {
            "0.5.2": [wheel_file("0.5.2")],
            "0.5.3": [wheel_file("0.5.3", "cp313-cp313-plan9_mips")],
        }
        chosen, latest = updater.select_release(releases)
        self.assertEqual(chosen.version, Version("0.5.2"))
        self.assertEqual(latest, Version("0.5.3"))

    def test_ignores_prereleases_and_yanked_files(self) -> None:
        releases = {
            "0.5.2": [wheel_file("0.5.2")],
            "0.6.0rc1": [wheel_file("0.6.0rc1")],
            "0.6.0": [wheel_file("0.6.0", yanked=True)],
        }
        chosen, latest = updater.select_release(releases)
        self.assertEqual(chosen.version, Version("0.5.2"))
        self.assertEqual(latest, Version("0.5.2"))


class InstallTests(IsolatedDataDir):
    def make_release(self, requirement: str = "packaging", sha256: str = ""):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("biometeo/__init__.py", "")
            archive.writestr("biometeo-9.0.0.dist-info/METADATA", f"Requires-Dist: {requirement}\n")
        data = buffer.getvalue()
        release = updater.ReleaseFile(
            Version("9.0.0"), "x.whl", "https://example.invalid/x.whl",
            sha256 or hashlib.sha256(data).hexdigest(),
        )
        opener = patch.object(updater, "_open_url", return_value=io.BytesIO(data))
        opener.start()
        self.addCleanup(opener.stop)
        return release

    def test_installs_into_the_user_directory(self) -> None:
        target = updater.install(self.make_release())
        self.assertTrue((target / "biometeo" / "__init__.py").is_file())
        self.assertEqual(updater.downloaded_versions(), [(Version("9.0.0"), target)])

    def test_rejects_a_corrupted_download(self) -> None:
        with self.assertRaisesRegex(updater.UpdateError, "SHA-256"):
            updater.install(self.make_release(sha256="0" * 64))
        self.assertEqual(updater.downloaded_versions(), [])

    def test_rejects_unmet_dependencies(self) -> None:
        with self.assertRaisesRegex(updater.UpdateError, "no-such-package"):
            updater.install(self.make_release("no-such-package>=1"))
        self.assertEqual(updater.downloaded_versions(), [])


class TUIUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def test_available_update_asks_before_installing(self) -> None:
        release = updater.ReleaseFile(Version("9.0.0"), "x.whl", "https://example.invalid", "")
        status = updater.UpdateStatus(Version("0.5.2"), None, release, release.version)
        with patch.object(updater, "check_for_update", return_value=status), patch.object(
            updater, "install", return_value=Path(".")
        ) as install:
            app = BiometeoTUIApp()
            async with app.run_test(size=(160, 50)) as pilot:
                for button, calls in (("#update-no-btn", 0), ("#update-yes-btn", 1)):
                    await pilot.press("f5")
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    self.assertIsInstance(app.screen, UpdateDialog)
                    await pilot.click(button)
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    self.assertEqual(install.call_count, calls)


if __name__ == "__main__":
    unittest.main()
