import base64
import hashlib
import plistlib
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from shortcuty_cli import compiling as compiler

ID="af"*16


class LargeCompilerTests(TestCase):
    def test_source_larger_than_normal_limit_is_opt_in(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"Main.shortcuty"
            path.write_text("shortcut:\n"+'  comment("fixture")\n'*20000,encoding="utf-8")
            with self.assertRaises(compiler.CompilerError):
                compiler.project_request(path,"compile")
            _,raw,_=compiler.project_request(path,"compile",large=True)
            self.assertGreater(len(raw),compiler.MAX_FILE)

    def test_normal_server_cap_is_twenty_thousand(self):
        meta,data=compiler._decode_compile(
            200,{"ok":True,"action_count":20000},"not-a-key","check")
        self.assertEqual(meta["action_count"],20000)
        self.assertIsNone(data)
        with self.assertRaises(compiler.CompilerError):
            compiler._decode_compile(200,{"ok":True,"action_count":20001},"not-a-key","check")

    def test_background_server_cap_is_one_hundred_thousand(self):
        meta, data = compiler._decode_compile(
            200, {"ok": True, "action_count": 100000}, "not-a-key", "check", large=True)
        self.assertEqual(meta["action_count"], 100000)
        self.assertIsNone(data)
        with self.assertRaises(compiler.CompilerError):
            compiler._decode_compile(
                200, {"ok": True, "action_count": 100001}, "not-a-key", "check", large=True)

    def test_background_retrieval_verifies_full_artifact_and_keeps_poll_requests_small(self):
        rows=[{"WFWorkflowActionIdentifier":"is.workflow.actions.delay","WFWorkflowActionParameters":{}}]*100000
        data=plistlib.dumps({"WFWorkflowActions":rows},fmt=plistlib.FMT_BINARY)
        result={"ok":True,"action_count":len(rows),"artifact":{"content_base64":base64.b64encode(data).decode(),
                  "sha256":hashlib.sha256(data).hexdigest(),"format":"bplist","signed":False}}
        with patch.object(compiler,"_job_request",side_effect=[
            (200,{"id":ID,"status":"queued"}),(200,{"id":ID,"status":"running"}),
            (200,{"id":ID,"status":"complete"}),(200,result)
        ]) as request, patch.object(compiler.time,"sleep"):
            metadata, artifact=compiler.wait_large_compile(ID,"not-a-key",60,"compile")
        self.assertEqual(request.call_count,4)
        self.assertTrue(request.call_args.kwargs["result"])
        self.assertEqual(metadata["action_count"],100000)
        self.assertEqual(artifact,data)
        del result["artifact"]["sha256"]
        with self.assertRaises(compiler.CompilerError):
            compiler._decode_compile(200,result,"not-a-key","compile",large=True)

    def test_job_path_rejects_unknown_ids_before_accessing_network(self):
        with patch.object(compiler.requests,"Session") as session:
            with self.assertRaises(compiler.CompilerError):
                compiler._job_request("GET","unused","../bad")
            session.assert_not_called()

    def test_cancel_does_not_download_a_result(self):
        with patch.object(compiler,"_job_request",return_value=(200,{"id":ID,"status":"cancelling"})) as request:
            self.assertEqual(compiler.cancel_large_compile(ID,"not-a-key",30)["status"],"cancelling")
        self.assertEqual(request.call_args.args[0],"DELETE")
