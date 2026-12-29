import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pad_common  # noqa: E402


class VersionPolicyTests(unittest.TestCase):
    def test_accepts_android_15_16_and_internal_build_counter(self):
        ok, detail = pad_common.check_os_version("16", "V16.0.10.600", "OPD2409_16.0.10.600(CN01)", "")
        self.assertTrue(ok, detail)
        # "11.C.34" is an OPPO internal generation counter, NOT ColorOS 11.
        ok, detail = pad_common.check_os_version("16", "V16.0.0", "OPD2413_11.C.34_20261201", "")
        self.assertTrue(ok, detail)
        ok, detail = pad_common.check_os_version("15", "", "", "")
        self.assertTrue(ok, detail)
        ok, detail = pad_common.check_os_version("16", "ColorOS V16.0.10", "", "")
        self.assertTrue(ok, detail)
        ok, detail = pad_common.check_os_version("16", "OPlusROM 16.0", "", "")
        self.assertTrue(ok, detail)

    def test_blocks_coloros17_android17_and_unknown(self):
        for args in [
            ("17", "V17.0.0", "", ""),
            ("16", "ColorOS 17.0", "", ""),
            ("16", "V16.0.0", "OPD2413_17.0.0.100(CN01)", ""),
            ("16", "V16.0.0", "", "OPD2413_V17.1.0"),
            ("", "", "", ""),
            ("unknown", "", "", ""),
            ("14", "V14.0", "", ""),
            ("16", "V14.0", "", ""),
        ]:
            ok, detail = pad_common.check_os_version(*args)
            self.assertFalse(ok, f"{args} unexpectedly accepted: {detail}")

    def test_plain_dot_f_substring_is_not_used_as_version_signal(self):
        # Build fingerprints sometimes contain ".f."; it must not cause a false ColorOS 17 hit.
        ok, _ = pad_common.check_os_version("16", "V16.0.0", "OPD2413_16.0.0.f.2026(CN01)", "OPD2413_16.0.0.f.2026")
        self.assertTrue(ok)

    def test_manifest_parsing(self):
        text = "# comment\n" + "a" * 64 + "  installer.img\n" + "b" * 64 + " *./sub/file.bin\nbad line\n"
        entries = pad_common.parse_sha256sum_manifest(text)
        self.assertEqual(entries["installer.img"], "a" * 64)
        self.assertEqual(entries["sub/file.bin"], "b" * 64)
        self.assertEqual(len(entries), 2)


class FastbootParserTests(unittest.TestCase):
    def test_parses_stdout_stderr_variants_and_missing(self):
        text = (
            "(bootloader) is-userspace: no\r\n"
            "current-slot: a\n"
            "unlocked: yes\n"
            "Finished. Total time: 0.003s\n"
        )
        values = pad_common.parse_fastboot_vars(text)
        self.assertEqual(values["is-userspace"], "no")
        self.assertEqual(values["current-slot"], "a")
        self.assertEqual(values["unlocked"], "yes")
        self.assertNotIn("is-userspace", pad_common.parse_fastboot_vars("error: no devices"))
        self.assertEqual(pad_common.parse_fastboot_vars("is-userspace:   \n")["is-userspace"], "")


if __name__ == "__main__":
    unittest.main()
