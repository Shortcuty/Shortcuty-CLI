import base64
import hashlib
import json
import plistlib
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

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


    @staticmethod
    def _response(status, body):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        raw = json.dumps(body).encode("utf-8")
        response.iter_content.return_value = (raw[i:i+65536] for i in range(0, len(raw), 65536))
        return response

    @staticmethod
    def _artifact_result(count=1):
        rows = [{"WFWorkflowActionIdentifier": "is.workflow.actions.delay", "WFWorkflowActionParameters": {}}] * count
        data = plistlib.dumps({"WFWorkflowActions": rows}, fmt=plistlib.FMT_BINARY)
        return data, {"ok": True, "action_count": count, "artifact": {
            "content_base64": base64.b64encode(data).decode(),
            "sha256": hashlib.sha256(data).hexdigest(), "format": "bplist", "signed": False}}

    def test_result_get_retries_interrupted_stream_rate_limit_and_unavailability(self):
        data, result = self._artifact_result(100000)
        status = self._response(200, {"id": ID, "status": "complete"})
        interrupted = self._response(200, {})

        def broken_stream():
            yield b'{"ok":true,"artifact":'
            raise compiler.requests.exceptions.ChunkedEncodingError("interrupted")

        interrupted.iter_content.return_value = broken_stream()
        rate_limit = self._response(429, {})
        unavailable = self._response(503, {})
        success = self._response(200, result)
        with patch.object(compiler.requests, "Session") as factory, patch.object(compiler.time, "sleep") as sleep:
            session = factory.return_value.__enter__.return_value
            session.request.side_effect = [status, interrupted, rate_limit, unavailable, success]
            metadata, artifact = compiler.wait_large_compile(ID, "not-a-key", 90)
        self.assertEqual(artifact, data)
        self.assertEqual(metadata["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(metadata["action_count"], 100000)
        headers = {"Authorization": "Bearer not-a-key", "Accept": "application/json", "Accept-Encoding": "identity"}
        url = compiler.JOBS_URL + "/" + ID
        kwargs = dict(data=None, headers=headers, timeout=(10, 60), allow_redirects=False, stream=True)
        self.assertEqual(session.request.call_args_list,
                         [call("GET", url, **kwargs)] + [call("GET", url + "/result", **kwargs)] * 4)
        self.assertEqual(sleep.call_args_list, [call(3), call(6), call(9)])
        self.assertFalse(session.trust_env)
        self.assertEqual(factory.call_count, 5)
        self.assertEqual(factory.return_value.__exit__.call_count, 5)
        for response in (status, interrupted, rate_limit, unavailable, success):
            response.__exit__.assert_called_once()

    def test_result_get_retries_request_timeout_and_connection_error(self):
        with patch.object(compiler.requests, "Session") as factory, patch.object(compiler.time, "sleep") as sleep:
            session = factory.return_value.__enter__.return_value
            session.request.side_effect = [
                self._response(200, {"id": ID, "status": "complete"}),
                compiler.requests.exceptions.ReadTimeout("timed out"),
                compiler.requests.exceptions.ConnectionError("connection reset"),
                self._response(200, {"ok": True, "action_count": 1}),
            ]
            metadata, artifact = compiler.wait_large_compile(ID, "not-a-key", 30, "check")
        self.assertEqual(metadata["action_count"], 1)
        self.assertIsNone(artifact)
        self.assertEqual([item.args[:2] for item in session.request.call_args_list],
                         [("GET", compiler.JOBS_URL + "/" + ID)] +
                         [("GET", compiler.JOBS_URL + "/" + ID + "/result")] * 3)
        self.assertEqual(sleep.call_args_list, [call(3), call(6)])

    def test_result_retry_budget_is_independent_of_status_poll_retries(self):
        transient = compiler.CompilerError("temporary", "connection_error")
        with patch.object(compiler, "_job_request", side_effect=[
            transient, transient, transient, (200, {"id": ID, "status": "complete"}),
            transient, transient, transient, (200, {"ok": True, "action_count": 100000}),
        ]) as request, patch.object(compiler.time, "sleep") as sleep:
            metadata, artifact = compiler.wait_large_compile(ID, "not-a-key", 30, "check")
        self.assertEqual(metadata["action_count"], 100000)
        self.assertIsNone(artifact)
        poll = call("GET", "not-a-key", ID, timeout=30)
        download = call("GET", "not-a-key", ID, result=True, timeout=30)
        self.assertEqual(request.call_args_list, [poll] * 4 + [download] * 4)
        self.assertEqual(sleep.call_args_list, [call(3), call(6), call(9)] * 2)

    def test_result_retries_stop_after_four_attempts(self):
        for code in ("connection_error", "rate_limited", "unavailable"):
            with self.subTest(code=code):
                transient = compiler.CompilerError("temporary", code)
                last = compiler.CompilerError("last failure", code)
                with patch.object(compiler, "_job_request", side_effect=[
                    (200, {"id": ID, "status": "complete"}), transient, transient, transient, last,
                ]) as request, patch.object(compiler.time, "sleep") as sleep:
                    with self.assertRaises(compiler.CompilerError) as caught:
                        compiler.wait_large_compile(ID, "not-a-key", 30, "compile")
                self.assertIs(caught.exception, last)
                self.assertEqual(request.call_args_list, [call("GET", "not-a-key", ID, timeout=30)] +
                                 [call("GET", "not-a-key", ID, result=True, timeout=30)] * 4)
                self.assertEqual(sleep.call_args_list, [call(3), call(6), call(9)])

    def test_result_nonretryable_http_errors_fail_immediately(self):
        for http_status, code in ((401, "unauthorized"), (403, "forbidden"), (404, "job_not_found"),
                                  (413, "request_too_large"), (302, "http_error"), (409, "invalid_request")):
            with self.subTest(http_status=http_status):
                with patch.object(compiler.requests, "Session") as factory, patch.object(compiler.time, "sleep") as sleep:
                    session = factory.return_value.__enter__.return_value
                    session.request.side_effect = [self._response(200, {"id": ID, "status": "complete"}),
                                                   self._response(http_status, {})]
                    with self.assertRaises(compiler.CompilerError) as caught:
                        compiler.wait_large_compile(ID, "not-a-key", 30, "compile")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(session.request.call_count, 2)
                sleep.assert_not_called()

    def test_failed_job_result_retries_transport_but_not_compiler_diagnostics(self):
        # A compiler's own diagnostic code may overlap the transport retry codes.
        # Decode outside the retry loop so a real compile failure is never retried.
        result = {"ok": False, "code": "unavailable", "diagnostics": [{
            "code": "SS1306", "severity": "error", "message": "Expansion limit"}]}
        with patch.object(compiler, "_job_request", side_effect=[
            (200, {"id": ID, "status": "failed"}),
            compiler.CompilerError("temporary", "connection_error"), (422, result),
        ]) as request, patch.object(compiler.time, "sleep") as sleep:
            with self.assertRaises(compiler.CompilerError) as caught:
                compiler.wait_large_compile(ID, "not-a-key", 30, "compile")
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertEqual(caught.exception.diagnostics[0]["code"], "SS1306")
        self.assertEqual(request.call_args_list, [call("GET", "not-a-key", ID, timeout=30)] +
                         [call("GET", "not-a-key", ID, result=True, timeout=30)] * 2)
        sleep.assert_called_once_with(3)

    def test_result_integrity_errors_are_not_retried_after_transport_failure(self):
        for defect in ("missing_hash", "wrong_hash", "wrong_count", "invalid_base64", "invalid_plist", "signed"):
            with self.subTest(defect=defect):
                _, result = self._artifact_result()
                if defect == "missing_hash":
                    del result["artifact"]["sha256"]
                elif defect == "wrong_hash":
                    result["artifact"]["sha256"] = "0" * 64
                elif defect == "wrong_count":
                    result["action_count"] += 1
                elif defect == "invalid_base64":
                    result["artifact"]["content_base64"] = "!"
                elif defect == "invalid_plist":
                    malformed = b"bplist00broken"
                    result["artifact"]["content_base64"] = base64.b64encode(malformed).decode()
                    result["artifact"]["sha256"] = hashlib.sha256(malformed).hexdigest()
                else:
                    result["artifact"]["signed"] = True
                with patch.object(compiler, "_job_request", side_effect=[
                    (200, {"id": ID, "status": "complete"}),
                    compiler.CompilerError("temporary", "connection_error"), (200, result),
                ]) as request, patch.object(compiler.time, "sleep") as sleep:
                    with self.assertRaises(compiler.CompilerError) as caught:
                        compiler.wait_large_compile(ID, "not-a-key", 30, "compile")
                self.assertEqual(caught.exception.code, "invalid_response" if defect == "signed" else "invalid_artifact")
                self.assertEqual(request.call_count, 3)
                sleep.assert_called_once_with(3)

    def test_result_invalid_json_and_oversized_response_are_not_retried(self):
        for raw in (b'{"ok":true,"ok":false}', b'{"ok":', b'x' * 257):
            with self.subTest(raw=raw[:30]):
                status = self._response(200, {"id": ID, "status": "complete"})
                invalid = self._response(200, {})
                invalid.iter_content.return_value = iter([raw])
                with patch.object(compiler, "LARGE_REPLY", 256), patch.object(compiler.requests, "Session") as factory, patch.object(compiler.time, "sleep") as sleep:
                    session = factory.return_value.__enter__.return_value
                    session.request.side_effect = [status, invalid]
                    with self.assertRaises(compiler.CompilerError) as caught:
                        compiler.wait_large_compile(ID, "not-a-key", 30, "compile")
                self.assertEqual(caught.exception.code, "invalid_response")
                self.assertEqual(session.request.call_count, 2)
                sleep.assert_not_called()

    def test_recovered_artifact_preserves_atomic_no_overwrite_and_force(self):
        data, result = self._artifact_result()
        with patch.object(compiler, "_job_request", side_effect=[
            (200, {"id": ID, "status": "complete"}),
            compiler.CompilerError("temporary", "connection_error"), (200, result),
        ]), patch.object(compiler.time, "sleep"):
            _, artifact = compiler.wait_large_compile(ID, "not-a-key", 30, "compile")
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / "result.shortcut"
            # Simulate a file created after output_path validates the destination.
            compiler.output_path(dest, "Main.shortcuty", set(), False)
            dest.write_bytes(b"existing output")
            with self.assertRaises(compiler.CompilerError) as caught:
                compiler.write_artifact(dest, artifact, False)
            self.assertEqual(caught.exception.code, "output_exists")
            self.assertEqual(dest.read_bytes(), b"existing output")
            self.assertEqual(list(Path(root).iterdir()), [dest])
            compiler.write_artifact(dest, artifact, True)
            self.assertEqual(dest.read_bytes(), data)
            self.assertEqual(list(Path(root).iterdir()), [dest])
