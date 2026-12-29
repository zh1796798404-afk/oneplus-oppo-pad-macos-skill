from __future__ import annotations

import base64
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_ota_payload.py"
DEVICE = "OPD2409"
BUILD = "OPD2409_16.0.10.600(CN01)"
PAYLOAD = b"FAKE-TEST-PAYLOAD-" + bytes(range(256)) * 8


def make_ota(path: Path, *, payload=PAYLOAD, metadata: str | None = None, props: str | None = None):
    digest = hashlib.sha256(payload).digest()
    if metadata is None:
        metadata = f"ota-type=AB\npre-device={DEVICE}\npost-build={BUILD}\n"
    if props is None:
        props = (
            f"FILE_HASH={base64.b64encode(digest).decode()}\n"
            f"FILE_SIZE={len(payload)}\n"
        )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("payload.bin", payload)
        if props != "__OMIT__":
            zf.writestr("payload_properties.txt", props)
        if metadata != "__OMIT__":
            zf.writestr("META-INF/com/android/metadata", metadata)


def run_cli(*args):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True, text=True, timeout=30, env=env,
    )


class VerifyOtaPayloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.zip = self.dir / "ota.zip"

    def tearDown(self):
        self.tmp.cleanup()

    def test_policy_violations_are_hard_failures_even_when_accepted_and_self_consistent(self):
        cases = {
            "non_ab": f"ota-type=BLOCK\npre-device={DEVICE}\npost-build={BUILD}\n",
            "wrong_device": f"ota-type=AB\npre-device=OPD2413\npost-build={BUILD}\n",
            "wrong_build": f"ota-type=AB\npre-device={DEVICE}\npost-build=OPD2409_16.0.9.500(CN01)\n",
            "coloros17": "ota-type=AB\npre-device=OPD2409\npost-build=OPD2409_17.0.0.100(CN01)\n",
            "incremental": f"ota-type=AB\npre-device={DEVICE}\npost-build={BUILD}\nota-incremental=1\n",
            "missing_type": f"pre-device={DEVICE}\npost-build={BUILD}\n",
        }
        for name, metadata in cases.items():
            with self.subTest(name=name):
                make_ota(self.zip, metadata=metadata)
                expect_build = "OPD2409_17.0.0.100(CN01)" if name == "coloros17" else BUILD
                res = run_cli(
                    self.zip, "--device", DEVICE, "--expect-build", expect_build,
                    "--accept-unauthenticated-source",
                )
                self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn("拦截", res.stdout + res.stderr)
                self.assertNotIn("校验通过", res.stdout)

    def test_missing_metadata_or_payload_fields_are_hard_failures(self):
        make_ota(self.zip, metadata="__OMIT__")
        self.assertNotEqual(run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source").returncode, 0)
        make_ota(self.zip, props="__OMIT__")
        self.assertNotEqual(run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source").returncode, 0)

    def test_self_consistent_is_not_called_authenticated_or_successful_by_default(self):
        make_ota(self.zip)
        res = run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD)
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        out = res.stdout + res.stderr
        self.assertIn("未认证来源", out)
        self.assertIn("停止", out)
        self.assertNotIn("✅ 校验通过", out)

    def test_explicit_unauthenticated_acceptance_is_exit0_but_never_claims_official(self):
        make_ota(self.zip)
        res = run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source")
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("未认证来源", out)
        self.assertIn("仅凭包内自洽", out)
        self.assertNotIn("官方清单", out)
        self.assertNotIn("外部可信 SHA-256 全部匹配", out)

    def test_external_trusted_hash_authenticates_and_mismatch_fails(self):
        make_ota(self.zip)
        good = hashlib.sha256(PAYLOAD).hexdigest()
        res = run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--expected-sha256", good)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("来源认证", res.stdout)
        self.assertNotIn("未认证来源", res.stdout)
        res = run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--expected-sha256", "0" * 64)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("外部提供的可信 SHA-256 不一致", res.stderr)

    def test_tampered_or_truncated_payload_fails_self_consistency(self):
        make_ota(self.zip)
        # Rewrite payload.bin with different bytes while keeping the old properties.
        tampered = self.dir / "tampered.zip"
        with zipfile.ZipFile(self.zip, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info)
                if info.filename == "payload.bin":
                    data = b"X" + data[1:]
                zout.writestr(info, data)
        res = run_cli(tampered, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("损坏或被截断", res.stderr)

    def test_bad_hash_encoding_and_zero_size_fail_closed(self):
        make_ota(self.zip, props="FILE_HASH=not-base64!!!\nFILE_SIZE=10\n")
        self.assertNotEqual(run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source").returncode, 0)
        make_ota(self.zip, props="FILE_HASH=" + base64.b64encode(b"short").decode() + "\nFILE_SIZE=10\n")
        self.assertNotEqual(run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source").returncode, 0)

    def test_not_a_zip_fails_cleanly(self):
        self.zip.write_bytes(b"not a zip")
        res = run_cli(self.zip, "--device", DEVICE, "--expect-build", BUILD, "--accept-unauthenticated-source")
        self.assertEqual(res.returncode, 1)
        self.assertIn("无法读取 OTA", res.stderr)


if __name__ == "__main__":
    unittest.main()
