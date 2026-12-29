import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import cold_backup_and_flash_abl as cold  # noqa: E402


def cp(stdout="", stderr="", rc=0):
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


class SafetyPrimitiveTests(unittest.TestCase):
    def test_su_dd_requires_echoed_zero_exit(self):
        with patch.object(cold, "su_shell", return_value=cp(stdout="1024+0 records in\nDD_EXIT=0\n")):
            self.assertTrue(cold.su_dd("SER", "/a", "/b"))
        with patch.object(cold, "su_shell", return_value=cp(stdout="dd: read error\nDD_EXIT=1\n")):
            self.assertFalse(cold.su_dd("SER", "/a", "/b"))
        with patch.object(cold, "su_shell", return_value=cp(stdout="dd: permission denied\n")):
            self.assertFalse(cold.su_dd("SER", "/a", "/b"))
        with patch.object(cold, "su_shell", return_value=cp(stdout="DD_EXIT=0 trailing-garbage\n")):
            self.assertFalse(cold.su_dd("SER", "/a", "/b"))

    def test_read_device_sha_rejects_empty_or_malformed_output(self):
        with patch.object(cold, "su_shell", return_value=cp(stdout="not a sha\n")):
            self.assertIsNone(cold.read_device_sha("SER", "/dev/block/by-name/abl_a", count_blocks=256))
        digest = "a" * 64
        with patch.object(cold, "su_shell", return_value=cp(stdout=f"{digest}  /data/local/tmp/x\n")):
            self.assertEqual(cold.read_device_sha("SER", "/data/local/tmp/x"), digest)
        with patch.object(cold, "su_shell", side_effect=subprocess.TimeoutExpired(["adb"], 120)):
            self.assertIsNone(cold.read_device_sha("SER", "/data/local/tmp/x"))

    def test_get_partition_size_parses_and_rejects_unknown(self):
        with patch.object(cold, "su_shell", return_value=cp(stdout="PART_SIZE_BYTES=1048576\n")):
            self.assertEqual(cold.get_partition_size("SER", "abl_a"), 1048576)
        with patch.object(cold, "su_shell", return_value=cp(stdout="PART_SIZE_BYTES=0\n")):
            self.assertIsNone(cold.get_partition_size("SER", "abl_a"))
        with patch.object(cold, "su_shell", return_value=cp(stdout="garbage\n")):
            self.assertIsNone(cold.get_partition_size("SER", "abl_a"))


class BackupVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_pull_must_match_device_side_backup_sha(self):
        local = self.dir / "stock_abl_a.img"
        commands = []

        def fake_su(serial, command, timeout=120, echo=True):
            commands.append(command)
            return cp()

        def fake_adb(serial, *args, timeout=120, echo=True):
            if args[0] == "pull":
                Path(args[2]).write_bytes(b"pulled-backup-bytes")
                return cp()
            raise AssertionError(args)

        with patch.object(cold, "su_shell", side_effect=fake_su), patch.object(
            cold, "su_dd", return_value=True
        ), patch.object(cold, "adb", side_effect=fake_adb), patch.object(
            cold, "read_device_sha", return_value="0" * 64
        ):
            with self.assertRaises(cold.BackupFailure) as ctx:
                cold.backup_one_partition("SER", "abl_a", local, "/data/local/tmp/abl_a.bak", keep_remote=True)
        self.assertIn("不一致", str(ctx.exception))
        self.assertTrue(any("rm -f /data/local/tmp/abl_a.bak" in c for c in commands))
        if os.name == "posix":
            self.assertEqual(local.stat().st_mode & 0o777, 0o600)

    def test_successful_backup_requires_remote_hash_and_tightens_permissions(self):
        local = self.dir / "stock_abl_a.img"
        expected = hashlib.sha256(b"pulled-backup-bytes").hexdigest()
        commands = []

        def fake_su(serial, command, timeout=120, echo=True):
            commands.append(command)
            return cp()

        def fake_adb(serial, *args, timeout=120, echo=True):
            Path(args[2]).write_bytes(b"pulled-backup-bytes")
            return cp()

        with patch.object(cold, "su_shell", side_effect=fake_su), patch.object(
            cold, "su_dd", return_value=True
        ), patch.object(cold, "adb", side_effect=fake_adb), patch.object(
            cold, "read_device_sha", return_value=expected
        ):
            got = cold.backup_one_partition("SER", "abl_a", local, "/data/local/tmp/abl_a.bak", keep_remote=True)
        self.assertEqual(got, expected)
        if os.name == "posix":
            self.assertEqual(local.stat().st_mode & 0o777, 0o600)
        self.assertTrue(any("chmod 600 /data/local/tmp/abl_a.bak" in c for c in commands))


class FlashTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.backup_files = {}
        self.stock_hashes = {}
        for part in cold.ABL_PARTITIONS:
            p = self.dir / f"stock_{part}.img"
            data = (part[3].upper().encode() * cold.EXPECTED_ABL_SIZE)[: cold.EXPECTED_ABL_SIZE]
            p.write_bytes(data)
            self.backup_files[part] = p
            self.stock_hashes[part] = hashlib.sha256(data).hexdigest()
        self.abl_sha = "a" * 64

    def tearDown(self):
        self.tmp.cleanup()

    def test_success_writes_and_verifies_both_slots(self):
        with patch.object(cold, "su_dd", return_value=True) as dd, patch.object(
            cold, "read_device_sha", return_value=self.abl_sha
        ) as sha, patch.object(cold, "restore_abl_pair") as restore:
            cold.flash_abl_pair("SER", "/data/local/tmp/ready.img", self.abl_sha, self.backup_files, self.stock_hashes)
        self.assertEqual([c.args[2] for c in dd.call_args_list], ["/dev/block/by-name/abl_a", "/dev/block/by-name/abl_b"])
        self.assertEqual(sha.call_count, 2)
        restore.assert_not_called()

    def test_missing_hash_on_first_or_second_slot_triggers_full_rollback(self):
        for side_effect in ([None, self.abl_sha], [self.abl_sha, None], ["f" * 64, self.abl_sha]):
            with self.subTest(side_effect=side_effect):
                with patch.object(cold, "su_dd", return_value=True) as dd, patch.object(
                    cold, "read_device_sha", side_effect=side_effect
                ), patch.object(cold, "restore_abl_pair", return_value=True) as restore:
                    with self.assertRaises(cold.FlashFailure) as ctx:
                        cold.flash_abl_pair("SER", "/data/local/tmp/ready.img", self.abl_sha, self.backup_files, self.stock_hashes)
                self.assertTrue(ctx.exception.rollback_ok)
                restore.assert_called_once()
                # Every hash problem aborts instead of merely warning and continuing.
                # (restore_abl_pair is mocked here and covered separately below.)
                expected_writes = 1 if side_effect[0] != self.abl_sha else 2
                self.assertEqual(dd.call_count, expected_writes)

    def test_write_failure_also_rolls_back(self):
        with patch.object(cold, "su_dd", return_value=False), patch.object(
            cold, "restore_abl_pair", return_value=True
        ) as restore:
            with self.assertRaises(cold.FlashFailure) as ctx:
                cold.flash_abl_pair("SER", "/data/local/tmp/ready.img", self.abl_sha, self.backup_files, self.stock_hashes)
        self.assertTrue(ctx.exception.rollback_ok)
        restore.assert_called_once()

    def test_failed_rollback_is_reported_not_hidden(self):
        with patch.object(cold, "su_dd", return_value=True), patch.object(
            cold, "read_device_sha", return_value=None
        ), patch.object(cold, "restore_abl_pair", return_value=False):
            with self.assertRaises(cold.FlashFailure) as ctx:
                cold.flash_abl_pair("SER", "/data/local/tmp/ready.img", self.abl_sha, self.backup_files, self.stock_hashes)
        self.assertFalse(ctx.exception.rollback_ok)

    def test_restore_both_slots_and_verify_whole_partition(self):
        with patch.object(cold, "su_dd", return_value=True) as dd, patch.object(
            cold, "read_device_sha", side_effect=[self.stock_hashes["abl_a"], self.stock_hashes["abl_b"]]
        ):
            self.assertTrue(cold.restore_abl_pair("SER", self.backup_files, self.stock_hashes))
        self.assertEqual(
            [(c.args[1], c.args[2]) for c in dd.call_args_list],
            [
                ("/data/local/tmp/abl_a.bak", "/dev/block/by-name/abl_a"),
                ("/data/local/tmp/abl_b.bak", "/dev/block/by-name/abl_b"),
            ],
        )
        # One slot restoring to the wrong bytes makes the whole rollback fail.
        with patch.object(cold, "su_dd", return_value=True), patch.object(
            cold, "read_device_sha", side_effect=[self.stock_hashes["abl_a"], "e" * 64]
        ):
            self.assertFalse(cold.restore_abl_pair("SER", self.backup_files, self.stock_hashes))

    def test_restore_dd_failure_is_not_reported_as_restored(self):
        with patch.object(cold, "su_dd", return_value=False), patch.object(cold, "read_device_sha") as sha:
            self.assertFalse(cold.restore_abl_pair("SER", self.backup_files, self.stock_hashes))
        sha.assert_not_called()


class BackupGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.full_names = [
            "abl_a", "abl_b", "persist", "ocdt", "engineering_cdt_a", "engineering_cdt_b",
            "boot_a", "boot_b", "init_boot_a", "init_boot_b", "vendor_boot_a", "vendor_boot_b",
            "dtbo_a", "dtbo_b", "vbmeta_a", "vbmeta_b", "vbmeta_system_a", "vbmeta_vendor_b",
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_mandatory_partition_aborts_before_any_backup(self):
        names = [n for n in self.full_names if n != "persist"]
        with patch.object(cold, "list_block_names", return_value=names), patch.object(
            cold, "backup_one_partition"
        ) as backup, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(cold.BackupFailure) as ctx:
                cold.backup_and_optionally_flash("SER", self.dir, None, "", True)
        self.assertIn("persist", str(ctx.exception))
        backup.assert_not_called()

    def test_failure_of_any_extra_backup_aborts_and_never_prompts_to_flash(self):
        calls = []

        def fake_backup(serial, part, local_path, remote_path, keep_remote):
            calls.append(part)
            if part in cold.ABL_PARTITIONS:
                local_path.write_bytes(b"\x00" * cold.EXPECTED_ABL_SIZE)
                return hashlib.sha256(local_path.read_bytes()).hexdigest()
            raise cold.BackupFailure(f"simulated failure on {part}")

        fake_abl = self.dir / "abl_ubl.img"
        fake_abl.write_bytes(b"x")
        with patch.object(cold, "list_block_names", return_value=self.full_names), patch.object(
            cold, "backup_one_partition", side_effect=fake_backup
        ), patch.object(cold, "su_shell", return_value=cp()), patch.object(
            cold, "ask_yes", side_effect=AssertionError("must not prompt to flash")
        ) as ask, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(cold.BackupFailure) as ctx:
                cold.backup_and_optionally_flash("SER", self.dir, fake_abl, "a" * 64, False)
        self.assertIn("persist", str(ctx.exception))
        self.assertEqual(calls, ["abl_a", "abl_b", "persist"])
        ask.assert_not_called()
        manifests = list(self.dir.glob("SER_*/backup-manifest.json"))
        self.assertEqual(len(manifests), 1)
        manifest = json.loads(manifests[0].read_text())
        self.assertEqual(manifest["status"], "failed")


class DeviceGateTests(unittest.TestCase):
    def setUp(self):
        self.props = {
            "ro.product.model": "OPD2409",
            "ro.product.vendor.model": "OPD2409",
            "ro.product.odm.model": "OPD2409",
            "ro.product.system.model": "OPD2409",
            "ro.product.marketname": "OPPO Pad 4 Pro",
            "ro.build.version.release": "16",
            "ro.build.version.oplusrom": "V16.0.10.600",
            "ro.build.display.id": "OPD2409_16.0.10.600(CN01)",
            "ro.build.version.ota": "OPD2409_16.0.10.600(CN01)",
            "ro.boot.slot_suffix": "_a",
            "sys.oem_unlock_allowed": "1",
        }

    def _detect(self, props, args=None):
        def fake_run(cmd, timeout=120, echo=True):
            return cp(stdout="List of devices attached\nSER\tdevice\n")

        def fake_adb(serial, *a, timeout=120, echo=True):
            if a[:2] == ("shell", "getprop"):
                return cp(stdout=props.get(a[2], ""))
            if a[:2] == ("shell", "uname"):
                return cp(stdout="6.6.118-android15")
            return cp()

        args = args or Namespace(serial=None, backup_only=False, allow_slot_b=False)
        with patch.object(cold, "run_cmd", side_effect=fake_run), patch.object(
            cold, "adb", side_effect=fake_adb
        ), patch.object(cold, "ask_yes", return_value=False), contextlib.redirect_stdout(io.StringIO()):
            return cold.detect_adb_device(args)

    def test_valid_stock_android16_on_a_slot_passes(self):
        self.assertEqual(self._detect(self.props), "SER")

    def test_empty_or_b_slot_is_rejected(self):
        with self.assertRaises(cold.BackupFailure):
            self._detect({**self.props, "ro.boot.slot_suffix": ""})
        with self.assertRaises(cold.BackupFailure):
            self._detect({**self.props, "ro.boot.slot_suffix": "_b"})

    def test_coloros17_or_unknown_or_empty_version_rejected(self):
        for overrides in (
            {"ro.build.version.release": "17"},
            {"ro.build.version.oplusrom": "ColorOS 17.0"},
            {"ro.build.display.id": "OPD2409_17.0.0.1(CN01)"},
            {"ro.build.version.release": ""},
            {"ro.build.version.oplusrom": "V14.0"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(cold.BackupFailure):
                    self._detect({**self.props, **overrides})

    def test_wrong_or_conflicting_models_rejected(self):
        with self.assertRaises(cold.BackupFailure):
            self._detect({**self.props, "ro.product.model": "OPD2415"})
        with self.assertRaises(cold.BackupFailure):
            self._detect({**self.props, "ro.product.vendor.model": "OTHER"})
        # Primary missing must fail even if another property looks allowed.
        with self.assertRaises(cold.BackupFailure):
            self._detect({**self.props, "ro.product.model": ""})


class RebootUnlockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, state, devices="SER\tfastboot\n", unlock_rc=0, confirm_unlock=False):
        calls = []

        def fake_run(cmd, timeout=120, echo=True):
            return cp(stdout=devices)

        def fake_fb(serial, *a, timeout=120, echo=True):
            calls.append(a)
            if a[0] == "getvar":
                return cp(stderr=f"{a[1]}: {state.get(a[1], '')}\nFinished. Total time: 0.001s\n")
            if a[:2] == ("flashing", "unlock"):
                if unlock_rc == 0 and confirm_unlock:
                    state["unlocked"] = "yes"
                return cp(stdout="OKAY", rc=unlock_rc)
            raise AssertionError(a)

        out = io.StringIO()
        with patch.object(cold, "ask_yes", return_value=True), patch.object(
            cold, "adb", return_value=cp()
        ), patch.object(cold, "time") as fake_time, patch.object(
            cold, "run_cmd", side_effect=fake_run
        ), patch.object(cold, "fastboot", side_effect=fake_fb), contextlib.redirect_stdout(out):
            fake_time.sleep.return_value = None
            try:
                result = cold.reboot_and_unlock("SER", Path(self.tmp.name))
            except cold.BackupFailure as exc:
                result = ("RAISED", str(exc))
        return result, out.getvalue(), calls

    def test_refuses_other_serial_devices_without_touching_them(self):
        state = {"is-userspace": "no", "current-slot": "a", "unlocked": "no"}
        result, out, calls = self._call(state, devices="OTHER\tfastboot\n", confirm_unlock=True)
        self.assertIsInstance(result, tuple)
        self.assertEqual(result[0], "RAISED")
        self.assertEqual(calls, [])

    def test_empty_or_malformed_fastboot_vars_are_blocking(self):
        for overrides in (
            {"is-userspace": ""},
            {"is-userspace": "maybe"},
            {"current-slot": ""},
            {"current-slot": "b"},
            {"unlocked": ""},
        ):
            with self.subTest(overrides=overrides):
                state = {"is-userspace": "no", "current-slot": "a", "unlocked": "no", **overrides}
                result, out, calls = self._call(state)
                self.assertIsInstance(result, tuple, out)
                self.assertEqual(result[0], "RAISED")
                self.assertFalse(any(c[0] == "flashing" for c in calls))

    def test_command_returning_zero_without_confirmed_unlocked_is_not_success(self):
        state = {"is-userspace": "no", "current-slot": "a", "unlocked": "no"}
        result, out, calls = self._call(state, confirm_unlock=False)
        self.assertIs(result, False)
        self.assertIn("等待超时", out)
        self.assertNotIn("解锁已由设备回读确认", out)

    def test_nonzero_unlock_command_is_not_success(self):
        state = {"is-userspace": "no", "current-slot": "a", "unlocked": "no"}
        result, out, calls = self._call(state, unlock_rc=1, confirm_unlock=True)
        self.assertIs(result, False)
        self.assertNotIn("解锁已由设备回读确认", out)

    def test_only_device_confirmed_yes_is_reported_as_success(self):
        state = {"is-userspace": "no", "current-slot": "a", "unlocked": "no"}
        result, out, calls = self._call(state, confirm_unlock=True)
        self.assertIs(result, True)
        self.assertIn("解锁已由设备回读确认", out)
        self.assertTrue(any(c[0] == "flashing" and c[1] == "unlock" for c in calls))


if __name__ == "__main__":
    unittest.main()
