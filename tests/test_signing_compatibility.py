import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from click.testing import CliRunner
from shortcuty_cli.cli import cli
from shortcuty_cli.signing import sign_shortcut, SIGN_URL, COMPATIBILITY_MAX_SIZE
from shortcuty_cli.http import ShortcutyAPIError


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name) / "input.shortcut"
        self.output = Path(self.directory.name) / "output.shortcut"
        self.source.write_bytes(b"unsigned")
        self.signed = b"AEA1signed"

    def response(self):
        response = Mock(status_code=200)
        response.headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(self.signed)),
            "X-Shortcut-Input-SHA256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
            "X-Shortcut-Signed-SHA256": hashlib.sha256(self.signed).hexdigest(),
        }
        response.iter_content.return_value = [self.signed]
        return response

    def run_sign(self, compatibility=False):
        with patch("shortcuty_cli.signing.request", return_value=self.response()) as request:
            sign_shortcut(self.source, output=self.output, compatibility=compatibility)
            self.assertEqual(request.call_count, 1)
            self.assertEqual(request.call_args[0][2], SIGN_URL)
            self.assertEqual(request.call_args[1].get("params"),
                             {"compatibility": "true"} if compatibility else None)
        self.assertEqual(self.output.read_bytes(), self.signed)

    def test_strict_default(self):
        self.run_sign()

    def test_compatibility(self):
        self.run_sign(True)
        self.assertEqual(self.source.read_bytes(), b"unsigned")

    def test_exact_limit(self):
        self.source.write_bytes(b"x" * COMPATIBILITY_MAX_SIZE)
        self.run_sign(True)

    def test_over_limit(self):
        self.source.write_bytes(b"x" * (COMPATIBILITY_MAX_SIZE + 1))
        with patch("shortcuty_cli.signing.request") as request:
            with self.assertRaisesRegex(ShortcutyAPIError, "1 MiB"):
                sign_shortcut(self.source, output=self.output, compatibility=True)
            request.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_strict_over_limit(self):
        self.source.write_bytes(b"x" * (COMPATIBILITY_MAX_SIZE + 1))
        self.run_sign()

    def test_integrity_and_atomicity(self):
        self.output.write_bytes(b"existing")
        for header, value in [
            ("X-Shortcut-Input-SHA256", "0" * 64),
            ("X-Shortcut-Signed-SHA256", "0" * 64),
            ("Content-Length", "999"),
        ]:
            with self.subTest(header=header):
                response = self.response()
                response.headers[header] = value
                with patch("shortcuty_cli.signing.request", return_value=response):
                    with self.assertRaises(ShortcutyAPIError):
                        sign_shortcut(self.source, output=self.output, force=True, compatibility=True)
                self.assertEqual(self.output.read_bytes(), b"existing")
                self.assertEqual(list(self.output.parent.glob(".shortcuty-*")), [])
                response.close.assert_called_once()

    def test_cli_flag_and_json(self):
        with patch("shortcuty_cli.cli.sign_shortcut", return_value={"output": str(self.output)}) as sign:
            result = CliRunner().invoke(cli, ["--json", "sign", str(self.source), "--compatibility"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertTrue(sign.call_args[1]["compatibility"])
            self.assertIn("Runtime compatibility", result.output)
            # Click versions with separate stdout capture expose this property.
            if hasattr(result, "stdout_bytes") and hasattr(result, "stderr_bytes") and result.stderr_bytes:
                self.assertEqual(json.loads(result.stdout)["output"], str(self.output))

    def test_cli_strict_error_no_fallback(self):
        error = ShortcutyAPIError("unsupported version", status_code=422,
                                   code="unsupported_minimum_client_version")
        with patch("shortcuty_cli.cli.sign_shortcut", side_effect=error) as sign:
            result = CliRunner().invoke(cli, ["sign", str(self.source)])
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn("--compatibility", result.output)
            self.assertFalse(sign.call_args[1]["compatibility"])
            sign.assert_called_once()
