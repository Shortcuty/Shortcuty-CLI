import base64
import hashlib
import inspect
import json
from pathlib import Path
import plistlib
from unittest.mock import Mock, patch

import requests
from click.testing import CliRunner

from shortcuty_cli.cli import cli
from shortcuty_cli.compiling import (
    COMPILER_URL, CompilerError, project_request, request_compile, write_artifact,
)
from tests.support import OfflineTest

KEY = "e0c296d8-9cf8-4e92-9601-98932c52b192"
SOURCE = 'shortcut "Hello":\n    alert("Hello")\n'
ARTIFACT = plistlib.dumps({"WFWorkflowActions": [{"WFWorkflowActionIdentifier": "is.workflow.actions.alert"}]},
                          fmt=plistlib.FMT_BINARY)


def compiled():
    return {"ok": True, "compiler_version": "1.0", "action_count": 1, "diagnostics": [],
            "artifact": {"format": "bplist", "signed": False, "sha256": hashlib.sha256(ARTIFACT).hexdigest(),
                         "content_base64": base64.b64encode(ARTIFACT).decode("ascii")}}


def mock_session(status=200, body=None, headers=None, content=None):
    response = Mock()
    response.headers = headers or {}
    response.status_code = status
    response.iter_content.return_value = [content if content is not None else json.dumps(body).encode()]
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    session = Mock()
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    session.post.return_value = response
    return session


class CompileTests(OfflineTest):
    def setUp(self):
        super().setUp()
        kwargs = {"mix_stderr": False} if "mix_stderr" in inspect.signature(CliRunner).parameters else {}
        self.runner = CliRunner(**kwargs)
        filesystem = self.runner.isolated_filesystem()
        filesystem.__enter__()
        self.addCleanup(filesystem.__exit__, None, None, None)
        Path("Main.shortcuty").write_text(SOURCE, encoding="utf-8")

    def test_only_recursive_imports_are_uploaded_and_payload_has_no_local_paths(self):
        Path("nested").mkdir()
        Path("Main.shortcuty").write_text('import "nested/math" as calc # true dependency\n' + SOURCE)
        Path("nested/math.shortcuty").write_text('import "../shared.shortcuty" as util\n')
        Path("shared.shortcuty").write_text('def passthrough(arg: Text) -> Text:\n    return arg\n')
        Path("secret.shortcuty").write_text("unrelated")
        Path(".env").write_text("secret")
        entry, raw, inputs = project_request(Path("Main.shortcuty"), "compile")
        self.assertEqual(entry, "Main.shortcuty")
        self.assertEqual(set(json.loads(raw)["files"]), {"Main.shortcuty", "nested/math.shortcuty", "shared.shortcuty"})
        self.assertNotIn(str(Path.cwd()).encode(), raw)
        self.assertEqual(len(inputs), 3)

    def test_imports_in_multiline_text_comments_and_expressions_are_not_uploaded(self):
        Path("Main.shortcuty").write_text('''# import "secret"
shortcut "Hello":
    alert("""
import "secret"
""")
    alert("
import "secret"
")
    text = [
import "secret"
    ]
''')
        Path("secret.shortcuty").write_text("unrelated")
        _, raw, _ = project_request("Main.shortcuty", "check")
        self.assertEqual(set(json.loads(raw)["files"]), {"Main.shortcuty"})

    def test_rejects_traversal_both_file_and_manifest(self):
        Path("Main.shortcuty").write_text('import "../secret.shortcuty"\n' + SOURCE)
        with self.assertRaisesRegex(CompilerError, "inside the project"):
            project_request("Main.shortcuty", "check")
        manifest = {"project": {"entryFileID": "a", "files": [
            {"id": "a", "kind": "script", "name": "../secret.shortcuty", "contents": SOURCE}]}}
        Path("Shortcuty.shortcutyproj").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(CompilerError, "inside the project"):
            project_request(".", "check")
        Path("Main.shortcuty").write_text('import "/var/tmp/secret.shortcuty"\n' + SOURCE)
        with self.assertRaisesRegex(CompilerError, "relative"):
            project_request("Main.shortcuty", "check")

    def test_rejects_symlink_file_and_directory_imports(self):
        Path("Main.shortcuty").write_text('import "module/secret"\n' + SOURCE)
        Path("real").mkdir()
        Path("real/secret.shortcuty").write_text("unrelated")
        try:
            Path("module").symlink_to("real", target_is_directory=True)
            Path("linked.shortcuty").symlink_to("Main.shortcuty")
        except OSError:
            self.skipTest("symlinks unavailable")
        for path in ("Main.shortcuty", "linked.shortcuty"):
            with self.assertRaisesRegex(CompilerError, "[Ss]ymbolic links"):
                project_request(path, "compile")

    def test_manifest_uses_embedded_source_and_assets_only(self):
        Path("secret.shortcuty").write_text("unlisted file")
        manifest = {"project": {"entryFileID": "a", "files": [
            {"id": "a", "kind": "script", "name": "Main.shortcuty", "contents": SOURCE},
            {"kind": "asset", "name": "data/sample.txt", "contents": "embedded"},
            {"kind": "metadata", "contents": "do not send"}]}}
        Path("Shortcuty.shortcutyproj").write_text(json.dumps(manifest))
        entry, raw, inputs = project_request(".", "check")
        self.assertEqual(entry, "Main.shortcuty")
        self.assertEqual(json.loads(raw), {"entry": entry, "mode": "check", "files": {entry: SOURCE},
                                           "assets": {"data/sample.txt": "embedded"}})
        self.assertEqual(inputs, {Path("Shortcuty.shortcutyproj").resolve()})

    def test_oversized_project_fails_before_network(self):
        Path("Main.shortcuty").write_bytes(b"x" * (4 * 1024 * 1024 + 1))
        with patch("shortcuty_cli.compiling.requests.Session") as session:
            run = self.runner.invoke(cli, ["--json", "compile", "Main.shortcuty"],
                                     env={"SHORTCUTY_COMPILER_TOKEN": KEY})
        self.assertEqual(run.exit_code, 1, run.output)
        self.assertEqual(json.loads(run.stdout)["code"], "request_too_large")
        session.assert_not_called()

    def test_cli_compiles_and_verifies_an_unsigned_output_using_account_key(self):
        session = mock_session(body=compiled())
        with patch("shortcuty_cli.compiling.requests.Session", return_value=session), \
                patch("shortcuty_cli.cli.check_for_updates") as updates:
            run = self.runner.invoke(cli, ["--json", "compile", "Main.shortcuty", "-o", "Saved.shortcut"],
                                     env={"SHORTCUTY_API_KEY": KEY, "SHORTCUTY_COMPILER_TOKEN": None})
        self.assertEqual(run.exit_code, 0, run.output)
        self.assertEqual(json.loads(run.stdout)["output"], "Saved.shortcut")
        self.assertFalse(json.loads(run.stdout)["signed"])
        self.assertEqual(Path("Saved.shortcut").read_bytes(), ARTIFACT)
        self.assertEqual(session.post.call_args.args[0], COMPILER_URL)
        self.assertEqual(session.post.call_args.kwargs["headers"]["Authorization"], "Bearer " + KEY)
        self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
        self.assertFalse(session.trust_env)
        updates.assert_not_called()

    def test_diagnostics_have_local_style_location_and_no_token_or_escape_sequences(self):
        span = {"file": "Main.shortcuty", "start": {"line": 2, "column": 5}}
        body = {"ok": False, "code": "compile_failed", "error": "compile error",
                "diagnostics": [{"code": "SS1100", "severity": "error",
                                 "message": "Unknown action " + KEY + "\x1b[31m",
                                 "range": span, "related": [{"message": "Called from here.", "range": span}]}]}
        session = mock_session(422, body)
        with patch("shortcuty_cli.compiling.requests.Session", return_value=session):
            run = self.runner.invoke(cli, ["compile", "Main.shortcuty"], env={"SHORTCUTY_COMPILER_TOKEN": KEY})
        self.assertEqual(run.exit_code, 1)
        self.assertIn("Main.shortcuty:2:5: error: Unknown action", run.stderr)
        self.assertIn("note: Called from here.", run.stderr)
        self.assertNotIn(KEY, run.output)
        self.assertNotIn("\x1b", run.output)
        self.assertFalse(Path("Main.shortcut").exists())

    def test_check_does_not_write_and_skips_update_requests(self):
        body = compiled()
        body.pop("artifact")
        session = mock_session(body=body)
        with patch("shortcuty_cli.compiling.requests.Session", return_value=session), \
                patch("shortcuty_cli.cli.check_for_updates") as updates:
            run = self.runner.invoke(cli, ["check", "Main.shortcuty"], env={"SHORTCUTY_COMPILER_TOKEN": KEY})
        self.assertEqual(run.exit_code, 0, run.output)
        self.assertEqual(json.loads(session.post.call_args.kwargs["data"])["mode"], "check")
        self.assertFalse(Path("Main.shortcut").exists())
        updates.assert_not_called()

    def test_redirect_and_common_api_failures_do_not_follow_or_leak(self):
        for status, code in ((302, "http_error"), (401, "unauthorized"), (403, "forbidden"),
                             (413, "request_too_large"), (429, "rate_limited"), (503, "unavailable")):
            with self.subTest(status=status):
                session = mock_session(status, {"error": KEY}, {"Location": "https://invalid.example/",
                                                               "Retry-After": "10"})
                with patch("shortcuty_cli.compiling.requests.Session", return_value=session):
                    with self.assertRaises(CompilerError) as error:
                        request_compile(b"{}", KEY, "compile")
                self.assertEqual(error.exception.code, code)
                self.assertNotIn(KEY, str(error.exception))
                self.assertNotIn("invalid.example", str(error.exception))
                self.assertEqual(session.post.call_count, 1)
                if status == 429:
                    self.assertIn("10 seconds", str(error.exception))

    def test_timeout_does_not_expose_raw_exception(self):
        session = mock_session()
        session.post.side_effect = requests.ReadTimeout(KEY)
        with patch("shortcuty_cli.compiling.requests.Session", return_value=session):
            with self.assertRaisesRegex(CompilerError, "timed out") as error:
                request_compile(b"{}", KEY, "compile")
        self.assertNotIn(KEY, str(error.exception))

    def test_invalid_checksum_malformed_response_or_signed_result_is_rejected(self):
        bad_checksum = compiled()
        bad_checksum["artifact"]["sha256"] = "0" * 64
        signed = compiled()
        signed["artifact"]["signed"] = True
        for session in (mock_session(body=bad_checksum), mock_session(body=signed),
                        mock_session(content=b"<html>not a shortcut</html>")):
            with patch("shortcuty_cli.compiling.requests.Session", return_value=session):
                run = self.runner.invoke(cli, ["compile", "Main.shortcuty"],
                                         env={"SHORTCUTY_COMPILER_TOKEN": KEY})
            self.assertEqual(run.exit_code, 1)
            self.assertFalse(Path("Main.shortcut").exists())

    def test_atomic_write_preserves_existing_destination_without_force(self):
        path = Path("artifact.shortcut")
        path.write_bytes(b"original")
        with self.assertRaisesRegex(CompilerError, "already exists"):
            write_artifact(path, ARTIFACT, False)
        self.assertEqual(path.read_bytes(), b"original")
        write_artifact(path, ARTIFACT, True)
        self.assertEqual(path.read_bytes(), ARTIFACT)
        self.assertEqual(list(path.parent.glob(".shortcuty-*")), [])

    def test_offline_docs_and_examples_require_no_key_or_update_call(self):
        with patch("shortcuty_cli.compiling.requests.Session") as session, \
                patch("shortcuty_cli.cli.check_for_updates") as updates:
            for args, expected in ((["docs"], "# Shortcuty Script"), (["docs", "--list-examples"], "recipe/math"),
                                   (["docs", "--example", "recipe/Main"], 'import "math.shortcuty"')):
                run = self.runner.invoke(cli, args, env={"SHORTCUTY_COMPILER_TOKEN": None,
                                                         "SHORTCUTY_API_KEY": None})
                self.assertEqual(run.exit_code, 0, run.output)
                self.assertIn(expected, run.stdout)
            self.assertEqual(self.runner.invoke(cli, ["docs", "--example", "../secret"]).exit_code, 2)
            session.assert_not_called()
            updates.assert_not_called()

    def test_expanded_guide_topics_and_examples_are_available_offline(self):
        examples = {
            "text-actions": ("text.split(", "text.replace(", "text.change_case("),
            "date-actions": ("now()", "dates.between("),
            "json-lookup": ("data.decode_json(", "if let city"),
            "guarded-flow": ("repeat up to 5", "match state"),
            "save-to-shortcuts": ("files.save(", "location: .shortcuts"),
        }
        no_key = {"SHORTCUTY_COMPILER_TOKEN": None, "SHORTCUTY_API_KEY": None}
        with patch("shortcuty_cli.compiling.requests.Session") as session:
            guide = self.runner.invoke(cli, ["docs"], env=no_key)
            listed = self.runner.invoke(cli, ["docs", "--list-examples"], env=no_key)
            self.assertEqual(guide.exit_code, 0, guide.output)
            self.assertEqual(listed.exit_code, 0, listed.output)
            for name, markers in examples.items():
                with self.subTest(name=name):
                    self.assertIn(name, guide.stdout)
                    self.assertIn(name, listed.stdout.splitlines())
                    result = self.runner.invoke(cli, ["docs", "--example", name], env=no_key)
                    self.assertEqual(result.exit_code, 0, result.output)
                    for marker in markers:
                        self.assertIn(marker, result.stdout)
            session.assert_not_called()
