import hashlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import extract_unlock_exe as ex  # noqa: E402

SCRIPT = SCRIPTS / "extract_unlock_exe.py"


def arm32_elf(total_size=1048576, machine=40, etype=2):
    ident = b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)
    header = struct.pack("<16sHHIIIIIHHHHHH", ident, etype, machine, 1, 0, 0, 0, 0, 52, 0, 0, 0, 0, 0)
    return header + bytes(total_size - len(header))


def empty_apk():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as zf:
        zf.writestr("AndroidManifest.xml", b"dummy")
    return b.getvalue()


def make_pack(path: Path, *, abl=None, ksu=None, shark=None, include_ksu=True, include_shark=True):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("abl_ubl.img", arm32_elf() if abl is None else abl)
        if include_ksu:
            zf.writestr("KernelSU.apk", empty_apk() if ksu is None else ksu)
        if include_shark:
            zf.writestr("base.apk", empty_apk() if shark is None else shark)


def run_cli(*args):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True, text=True, timeout=60, env=env,
    )


class ExtractorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.pack = self.dir / "pack.zip"

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_abl_hash_is_rejected_by_default(self):
        make_pack(self.pack)
        res = run_cli(self.pack, "--out", self.dir / "out1")
        out = res.stdout + res.stderr
        self.assertNotEqual(res.returncode, 0, out)
        self.assertIn("SHA-256 与已知 SM8750", out)
        self.assertNotIn("全部硬性校验通过", out)

    def test_unknown_hash_passes_only_with_explicit_flag_and_reports_custom(self):
        make_pack(self.pack)
        res = run_cli(self.pack, "--out", self.dir / "out2", "--allow-custom-abl-sha256")
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("显式放行", out)
        self.assertNotIn("完全一致", out)

    def test_fake_elf_header_with_zero_body_is_not_a_valid_arm_elf(self):
        make_pack(self.pack, abl=b"\x7fELF" + bytes(1048576 - 4), ksu=empty_apk(), shark=empty_apk())
        res = run_cli(self.pack, "--out", self.dir / "out3", "--allow-custom-abl-sha256")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("不是合法的 32 位小端 ARM ELF", res.stdout)

    def test_wrong_elf_machine_or_size_or_8e5_is_rejected_even_with_custom_flag(self):
        for name, abl in {
            "x86_machine": arm32_elf(machine=3),
            "wrong_size": arm32_elf(total_size=1048575),
            "sm8850_string": arm32_elf()[:-4] + b"SM8850",
        }.items():
            with self.subTest(name=name):
                make_pack(self.pack, abl=abl, ksu=empty_apk(), shark=empty_apk())
                res = run_cli(self.pack, "--out", self.dir / name, "--allow-custom-abl-sha256")
                self.assertNotEqual(res.returncode, 0, res.stdout)
        self.pack8e5 = self.dir / "unlock_8e5.zip"
        make_pack(self.pack8e5, ksu=empty_apk(), shark=empty_apk())
        res = run_cli(self.pack8e5, "--out", self.dir / "blocked")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("致命拦截", res.stderr)

    def test_missing_required_apks_fail_even_with_custom_flag(self):
        make_pack(self.pack, include_ksu=False, shark=empty_apk())
        res = run_cli(self.pack, "--out", self.dir / "missing_ksu", "--allow-custom-abl-sha256")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("缺少必需的 KernelSU.apk", res.stdout)
        make_pack(self.pack, ksu=empty_apk(), include_shark=False)
        res = run_cli(self.pack, "--out", self.dir / "missing_shark", "--allow-custom-abl-sha256")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("缺少必需的 base.apk", res.stdout)

    def test_corrupt_apk_fails_zip_crc_check(self):
        make_pack(self.pack, ksu=b"this is not an apk", shark=empty_apk())
        res = run_cli(self.pack, "--out", self.dir / "bad_apk", "--allow-custom-abl-sha256")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("APK 无法打开", res.stdout)

    def test_bundled_real_payloads_pass_hard_checks(self):
        assets = ROOT / "assets" / "8e-extracted"
        files = [assets / "abl_ubl.img", assets / "KernelSU.apk", assets / "base.apk"]
        for f in files:
            self.assertTrue(f.is_file(), f)
        self.assertEqual(hashlib.sha256(files[0].read_bytes()).hexdigest(), ex.KNOWN_SM8750_ABL_SHA256)
        self.assertTrue(ex.is_arm32_elf_executable(files[0].read_bytes()))
        self.assertEqual(ex.validate_outputs(files, False), 0)

    def test_path_traversal_name_is_confined_to_out_dir(self):
        make_pack(self.pack)
        with zipfile.ZipFile(self.pack, "a") as zf:
            zf.writestr("../../escaped.txt", "should stay inside out dir")
        out = self.dir / "out_safe"
        res = run_cli(self.pack, "--out", out, "--allow-custom-abl-sha256")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse((self.dir / "escaped.txt").exists())
        self.assertTrue((out / "escaped.txt").exists())


if __name__ == "__main__":
    unittest.main()
