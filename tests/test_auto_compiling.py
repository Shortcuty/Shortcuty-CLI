from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from click.testing import CliRunner

from shortcuty_cli.cli import cli
from shortcuty_cli.compiling import CompilerError

JOB = "af" * 16
META = {"ok": True, "action_count": 1, "diagnostics": []}
ENV = {"SHORTCUTY_COMPILER_TOKEN": "test-key"}
VALID = 'shortcut:\n  comment("test")\n'


class AutomaticCompilerTests(TestCase):
    def invoke(self, args, source=VALID):
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path("Main.shortcuty").write_text(source, encoding="utf-8")
            return runner.invoke(cli, args, env=ENV)

    @patch("shortcuty_cli.cli.submit_large_compile")
    @patch("shortcuty_cli.cli.request_compile", return_value=(META, None))
    def test_small_check_stays_synchronous(self, normal, queue):
        r = self.invoke(["check", "Main.shortcuty"])
        self.assertEqual(r.exit_code, 0, r.output)
        normal.assert_called_once()
        queue.assert_not_called()

    @patch("shortcuty_cli.cli.wait_large_compile", return_value=(META, b"test"))
    @patch("shortcuty_cli.cli.submit_large_compile", return_value=JOB)
    @patch("shortcuty_cli.cli.request_compile")
    @patch("shortcuty_cli.cli.write_artifact")
    def test_large_source_queues_without_trying_normal_compile(self, write, normal, queue, wait):
        r = self.invoke(["compile", "Main.shortcuty"], "shortcut:\n" + '  comment("a large source fixture")\n' * 9500)
        self.assertEqual(r.exit_code, 0, r.output)
        self.assertIn(JOB, r.stderr)
        normal.assert_not_called()
        queue.assert_called_once()
        wait.assert_called_once()
        write.assert_called_once()

    def test_confirmed_server_limits_retry_once_with_same_source(self):
        for error_code, diag in [("project_limit","SS2601"),("project_limit","SS2602"),
                                 ("project_limit","SS2603"),("project_limit","SS2604"),
                                 ("compile_failed","SS1306")]:
            with self.subTest(diag=diag), patch(
                "shortcuty_cli.cli.request_compile",
                side_effect=CompilerError("limit", error_code, [{"code": diag}])
            ) as normal, patch(
                "shortcuty_cli.cli.submit_large_compile", return_value=JOB
            ) as queue, patch(
                "shortcuty_cli.cli.wait_large_compile", return_value=(META, None)
            ) as wait:
                r = self.invoke(["check", "Main.shortcuty"])
                self.assertEqual(r.exit_code, 0, r.output)
                normal.assert_called_once()
                queue.assert_called_once()
                self.assertEqual(normal.call_args.args[0], queue.call_args.args[0])
                wait.assert_called_once()

    def test_other_failures_never_resubmit(self):
        for error in (CompilerError("timeout","timeout"), CompilerError("auth","unauthorized"),
                      CompilerError("syntax","compile_failed",[{"code":"SS1201","severity":"error",
                                                                "message":"syntax","range":{}}]),
                      CompilerError("structure","project_limit",[{"code":"SS2605","severity":"error",
                                                                   "message":"structure","range":{}}])):
            with self.subTest(code=error.code), patch(
                "shortcuty_cli.cli.request_compile", side_effect=error
            ), patch("shortcuty_cli.cli.submit_large_compile") as queue:
                r = self.invoke(["check", "Main.shortcuty"])
                self.assertEqual(r.exit_code, 1, r.output)
                queue.assert_not_called()

    def test_no_separate_large_flag(self):
        for command in ("compile", "check"):
            r = self.invoke([command, "--help"])
            self.assertEqual(r.exit_code, 0, r.output)
            self.assertNotIn("--large", r.output)
