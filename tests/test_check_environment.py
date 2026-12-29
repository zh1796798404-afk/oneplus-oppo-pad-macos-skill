import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_environment_and_device as chk  # noqa: E402


class InstallerVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.img = self.dir / "installer.img"
        with self.img.open("wb") as f:
            f.truncate(60 * 1024 * 1024)  # sparse 60 MiB, above minimum size gate
        self.digest = chk.sha256_file(self.img)
        chk.ISSUES.clear()
        chk.WARNINGS.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def write_sums(self, digest=None, name="PREBUILT-SHA256SUMS", entry="installer.img"):
        (self.dir / name).write_text(f"{digest or self.digest}  {entry}\n", encoding="utf-8")

    def test_sibling_official_manifest_is_verified(self):
        self.write_sums()
        self.assertTrue(chk.check_installer(self.img))
        self.assertEqual(chk.ISSUES, [])

    def test_missing_or_mismatched_manifest_is_blocking(self):
        self.assertFalse(chk.check_installer(self.img))
        self.assertTrue(chk.ISSUES)
        self.write_sums(digest="0" * 64)
        self.assertFalse(chk.check_installer(self.img))
        self.assertIn("SHA-256 不匹配", "\n".join(chk.ISSUES))

    def test_explicit_expected_hash_must_be_valid_and_match(self):
        self.assertTrue(chk.check_installer(self.img, expected_arg=self.digest))
        self.assertFalse(chk.check_installer(self.img, expected_arg="not-a-hash"))
        self.assertFalse(chk.check_installer(self.img, expected_arg="1" * 64))

    def test_missing_or_tiny_file_is_blocking(self):
        self.assertFalse(chk.check_installer(self.dir / "nope.img"))
        tiny = self.dir / "tiny.img"
        tiny.write_bytes(b"x" * 10)
        self.assertFalse(chk.check_installer(tiny, expected_arg=hashlib.sha256(b"x" * 10).hexdigest()))

    def test_explicit_sums_path_is_honoured(self):
        sums = self.dir / "custom.sums"
        sums.write_text(f"{self.digest}  installer.img\n")
        self.assertTrue(chk.check_installer(self.img, sums_arg=sums))
        self.assertFalse(chk.check_installer(self.img, sums_arg=self.dir / "missing.sums"))

    def test_pinned_digest_is_accepted_even_without_sibling_manifest(self):
        with patch.dict(chk.PINNED_INSTALLER_SHA256, {self.digest: "test-pinned"}, clear=False):
            self.assertTrue(chk.check_installer(self.img))
        self.assertEqual(chk.ISSUES, [])


class AdbGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        chk.ISSUES.clear()
        chk.WARNINGS.clear()
        self.props = {
            "ro.product.model": "OPD2409",
            "ro.product.marketname": "OPPO Pad 4 Pro",
            "ro.build.version.release": "16",
            "ro.build.version.oplusrom": "V16.0.10.600",
            "ro.build.display.id": "OPD2409_16.0.10.600(CN01)",
            "ro.build.version.ota": "OPD2409_16.0.10.600(CN01)",
            "ro.boot.slot_suffix": "_a",
            "ro.boot.prjname": "2409",
            "sys.oem_unlock_allowed": "1",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _run_adb_check(self, props):
        def fake_run(cmd, timeout=15):
            import subprocess
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nSER\tdevice\n", "")

        def fake_prop_cmd(cmd, timeout=15):
            import subprocess
            return subprocess.CompletedProcess(cmd, 0, props.get(cmd[-1], ""), "")

        with patch.object(chk.shutil, "which", return_value="/usr/bin/adb"), patch.object(
            chk, "run_cmd", side_effect=lambda cmd, timeout=15: (
                fake_run(cmd, timeout) if cmd == ["adb", "devices"] else fake_prop_cmd(cmd, timeout)
            )
        ):
            chk.check_adb()

    def test_valid_android16_a_slot_passes(self):
        self._run_adb_check(self.props)
        self.assertEqual(chk.ISSUES, [], chk.ISSUES)

    def test_coloros17_or_empty_slot_or_unknown_model_blocks(self):
        for key, value in [
            ("ro.build.version.release", "17"),
            ("ro.build.version.oplusrom", "ColorOS 17.0"),
            ("ro.boot.slot_suffix", ""),
            ("ro.boot.slot_suffix", "_b"),
            ("ro.product.model", "OPD2415"),
            ("ro.product.model", "UNKNOWN"),
            ("ro.build.version.release", ""),
        ]:
            with self.subTest(key=key, value=value):
                chk.ISSUES.clear()
                props = dict(self.props)
                props[key] = value
                self._run_adb_check(props)
                self.assertTrue(chk.ISSUES, f"{key}={value!r} should be blocking")


if __name__ == "__main__":
    unittest.main()
