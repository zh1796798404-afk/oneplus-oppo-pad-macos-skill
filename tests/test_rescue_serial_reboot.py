import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import rescue_serial_reboot as rescue  # noqa: E402


class SerialConsentTests(unittest.TestCase):
    def test_declining_confirmation_sends_nothing(self):
        sent = []
        argv = ["rescue_serial_reboot.py"]
        with patch.object(sys, "argv", argv), patch.object(
            rescue, "find_serial_ports", return_value=["/dev/cu.usbmodemTEST"]
        ), patch("builtins.input", return_value="n"), patch.object(
            rescue, "send_reboot_posix", side_effect=lambda p: sent.append(p)
        ), patch.object(rescue.platform, "system", return_value="Darwin"), contextlib.redirect_stdout(io.StringIO()):
            rc = rescue.main()
        self.assertEqual(rc, 1)
        self.assertEqual(sent, [])

    def test_explicit_yes_is_required_for_noninteractive_send(self):
        sent = []
        with patch.object(sys, "argv", ["rescue_serial_reboot.py", "--port", "/dev/cu.usbmodemTEST", "--yes", "--no-wait"]), patch.object(
            rescue, "send_reboot_posix", side_effect=lambda p: sent.append(p)
        ), patch.object(rescue.platform, "system", return_value="Darwin"), contextlib.redirect_stdout(io.StringIO()):
            rc = rescue.main()
        self.assertEqual(rc, 0)
        self.assertEqual(sent, ["/dev/cu.usbmodemTEST"])

    def test_eof_during_confirmation_is_treated_as_cancel(self):
        sent = []
        with patch.object(sys, "argv", ["rescue_serial_reboot.py", "--port", "/dev/cu.usbmodemTEST"]), patch.object(
            rescue, "send_reboot_posix", side_effect=lambda p: sent.append(p)
        ), patch("builtins.input", side_effect=EOFError), patch.object(
            rescue.platform, "system", return_value="Darwin"
        ), contextlib.redirect_stdout(io.StringIO()):
            rc = rescue.main()
        self.assertEqual(rc, 1)
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
