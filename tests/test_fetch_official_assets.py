import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_official_assets as fetch  # noqa: E402
import cold_backup_and_flash_abl as cold  # noqa: E402


class PinConsistencyTests(unittest.TestCase):
    def test_every_pinned_apk_is_also_accepted_by_cold_backup_script(self):
        for repo, pin in fetch.PINNED_APKS.items():
            local = pin["local_name"].lower()
            self.assertIn(local, cold.PINNED_APK_SHA256, repo)
            self.assertIn(pin["sha256"], cold.PINNED_APK_SHA256[local], repo)
            self.assertRegex(pin["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(pin["size"], 1_000_000)

    def test_installer_pin_has_full_sha256(self):
        self.assertRegex(fetch.PINNED_INSTALLER["sha256"], r"^[0-9a-f]{64}$")
        self.assertGreater(fetch.PINNED_INSTALLER["size"], 50 * 1024 * 1024)


class UnpinnedReleasePolicyTests(unittest.TestCase):
    def _release(self, tag, include_sums=True, include_apk=True):
        assets = [
            {"name": "installer.img", "size": 100, "browser_download_url": "https://example.invalid/i"},
        ]
        if include_sums:
            assets.append(
                {"name": "PREBUILT-SHA256SUMS", "size": 10, "browser_download_url": "https://example.invalid/s"}
            )
        if include_apk:
            assets.append({"name": "some.apk", "size": 20, "browser_download_url": "https://example.invalid/a"})
        return {"tag_name": tag, "published_at": "2026-01-01T00:00:00Z", "assets": assets}

    def test_unpinned_installer_release_is_refused_without_explicit_flag(self):
        with patch.object(fetch, "fetch_json", return_value=self._release("v9.9.9")):
            with self.assertRaises(RuntimeError) as ctx:
                fetch.fetch_installer(Path("/tmp/not-used"), None, dry_run=False, allow_unpinned=False)
        self.assertIn("不在仓库钉住", str(ctx.exception))

    def test_missing_sums_is_refused_for_real_run(self):
        with patch.object(fetch, "fetch_json", return_value=self._release(fetch.PINNED_INSTALLER["tag"], include_sums=False)):
            with self.assertRaises(RuntimeError) as ctx:
                fetch.fetch_installer(Path("/tmp/not-used"), None, dry_run=False, allow_unpinned=True)
        self.assertIn("PREBUILT-SHA256SUMS", str(ctx.exception))

    def test_dry_run_never_downloads_even_for_pinned(self):
        with patch.object(fetch, "fetch_json", return_value=self._release(fetch.PINNED_INSTALLER["tag"])), patch.object(
            fetch, "download_file", side_effect=AssertionError("must not download")
        ):
            self.assertIsNone(fetch.fetch_installer(Path("/tmp/not-used"), None, dry_run=True, allow_unpinned=False))

    def test_unpinned_apk_release_is_refused_without_explicit_flag(self):
        with patch.object(fetch, "fetch_json", return_value=self._release("v9.9.9")):
            entries, errors = fetch.fetch_backup_apks(Path("/tmp/not-used"), None, dry_run=False, allow_unpinned=False)
        self.assertEqual(entries, [])
        self.assertEqual(len(errors), len(fetch.PINNED_APKS))
        self.assertTrue(all("不在仓库钉住" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
