import io
import json
import logging
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener
from wsgiref.util import setup_testing_defaults

from dpdp_shield import Policy
from dpdp_shield.provider import OpenAIResponses, RESPONSES_URL
from dpdp_shield.server import MAX_HTTP_BODY, ShieldAPI


TOKEN = "synthetic-internal-gateway-token"


def request(app, body=b"", *, path="/v1/chat", method="POST", token=TOKEN,
            content_type="application/json", length=None):
    environ = {}
    setup_testing_defaults(environ)
    environ.update({
        "REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_TYPE": content_type,
        "CONTENT_LENGTH": str(len(body) if length is None else length),
        "HTTP_AUTHORIZATION": f"Bearer {token}", "wsgi.input": io.BytesIO(body),
    })
    captured = []
    output = b"".join(app(environ, lambda status, headers: captured.append((status, dict(headers)))))
    status, headers = captured[0]
    return int(status.split()[0]), headers, json.loads(output)


def message(text, **fields):
    return json.dumps({"messages": [{"role": "user", "content": text}], **fields}).encode()


class APITests(unittest.TestCase):
    def test_auth_and_schema_rejections_send_zero_requests(self):
        calls = []
        app = ShieldAPI(calls.append, TOKEN, Policy(max_text_bytes=100, max_request_bytes=200))
        for kwargs, expected in (
            ({"token": "bad"}, (401, "UNAUTHORIZED")),
            ({"method": "GET"}, (405, "METHOD_NOT_ALLOWED")),
            ({"path": "/v1/embeddings"}, (404, "NOT_FOUND")),
            ({"path": "/v1/chat/user-private-marker"}, (404, "NOT_FOUND")),
            ({"content_type": "application/octet-stream"}, (415, "UNSUPPORTED_MEDIA")),
            ({"length": MAX_HTTP_BODY + 1}, (413, "INPUT_TOO_LARGE")),
            ({"body": b'{"messages":[],"messages":[]}'}, (400, "INVALID_JSON")),
            ({"body": b"[{\"invalid\":NaN}]"}, (400, "INVALID_JSON")),
            ({"body": message("okay", model="caller-model")}, (422, "UNSUPPORTED_CONTENT")),
            ({"body": message("okay", previous_response_id="old")}, (422, "UNSUPPORTED_CONTENT")),
            ({"body": message({"type": "image", "url": "private"})}, (422, "UNSUPPORTED_CONTENT")),
            ({"body": message(["first", {"image": "private"}])}, (422, "UNSUPPORTED_CONTENT")),
            ({"body": message("😀" * 26)}, (413, "INPUT_TOO_LARGE")),
            ({"body": message("\ud800")}, (422, "INVALID_TEXT")),
            ({"body": message("upi://pay?pa= user@unknown")}, (422, "UNSUPPORTED_CONTENT")),
        ):
            with self.subTest(expected=expected):
                status, headers, result = request(app, **({"body": message("PAN AAAAA0000A")} | kwargs))
                self.assertEqual((status, result["error"]["code"]), expected)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertNotIn("AAAAA0000A", repr(result))
                self.assertNotIn("user-private-marker", repr(result))
        self.assertEqual(calls, [])
        self.assertEqual(request(app, path="/healthz", method="GET", token="bad")[0], 200)
        self.assertEqual(request(app, path="/metrics", method="GET", token="bad")[0], 401)

    def test_filter_and_admission_fail_closed(self):
        calls = []
        app = ShieldAPI(calls.append, TOKEN, concurrency=1)
        with patch("dpdp_shield.filter.monotonic", side_effect=[0.0, 1.0]):
            self.assertEqual(request(app, message("test"))[2]["error"]["code"], "SCAN_TIMEOUT")
        with patch("dpdp_shield.filter.matching_view", side_effect=RuntimeError("private prompt")):
            self.assertEqual(request(app, message("test"))[2]["error"]["code"], "SANITIZATION_FAILED")
        with app._slots:
            self.assertEqual(request(app, message("test"))[2]["error"]["code"], "BUSY")
        self.assertEqual(calls, [])
        counters = request(app, path="/metrics", method="GET")[2]
        self.assertEqual(counters["totals"], {"requests": 3})
        self.assertEqual(counters["rejects"], {"SCAN_TIMEOUT": 1, "SANITIZATION_FAILED": 1, "BUSY": 1})


class ProviderCaptureTests(unittest.TestCase):
    def test_http_capture_retries_and_telemetry(self):
        records = []
        fail = threading.Event()

        class Capture(BaseHTTPRequestHandler):
            def do_POST(self):
                records.append((self.path, self.headers["Authorization"],
                                json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                if fail.is_set():
                    payload = b'{"error":{"message":"private-provider-diagnostics"}}'
                    self.send_response(502)
                else:
                    payload = (b'{"status":"completed","output":[{"type":"message","role":"assistant",'
                               b'"content":[{"type":"output_text","text":"support summary"}]}]}')
                    self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Capture) as provider:
            thread = threading.Thread(target=provider.serve_forever, daemon=True)
            thread.start()
            try:
                self._assert_capture(provider.server_port, records, fail)
            finally:
                provider.shutdown()
                thread.join(timeout=5)

    def _assert_capture(self, provider_port, records, fail):
        try:
            from waitress import create_server
            from waitress import wasyncore
        except ImportError:
            self.skipTest("Install the server extra for the HTTP wire test.")
        opened = build_opener(ProxyHandler({})).open

        def local_provider(request, timeout):
            self.assertEqual(request.full_url, RESPONSES_URL)
            local = Request(f"http://127.0.0.1:{provider_port}/v1/responses", data=request.data,
                            headers=dict(request.header_items()), method=request.method)
            return opened(local, timeout=timeout)

        application = ShieldAPI(OpenAIResponses("synthetic-provider-key", "test-model", open_request=local_provider), TOKEN)
        server = create_server(application, host="127.0.0.1", port=0, threads=3, expose_tracebacks=False)
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        connection = HTTPConnection("127.0.0.1", int(server.effective_port), timeout=5)
        raw = {
            "messages": [
                {"role": "developer", "content": "Summarize a support issue."},
                {"role": "assistant", "content": "பான் எண் AAAAA௦௦௦௦A"},
                {"role": "tool", "content": "యూపీఐ ఐడీ: shield.fixture@newhandle"},
                {"role": "user", "content": ["ಆಧಾರ್ ಸಂಖ್ಯೆ XXXX ", "XXXX ೧೨೩೪, फ़ोन ९XXXX १२३४५"]},
            ],
        }
        headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}

        def send(method, path, data=None):
            connection.request(method, path, json.dumps(data).encode() if data else None, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())

        try:
            with self.assertNoLogs(level=logging.WARNING):
                fail.set()
                status, response = send("POST", "/v1/chat", raw)
                self.assertEqual(status, 502)
                self.assertEqual(response["error"]["code"], "TRANSPORT_FAILED")
                self.assertNotIn("private-provider-diagnostics", repr(response))
                fail.clear()
                self.assertEqual(send("POST", "/v1/chat", raw), (200, {"text": "support summary"}))
                status, metrics = send("GET", "/metrics")
            self.assertEqual(status, 200)
            self.assertEqual(metrics["totals"], {"requests": 2, "successes": 1, "provider_attempts": 2})
            self.assertEqual(metrics["redactions"], {"AADHAAR": 2, "PAN": 2, "UPI_ID": 2, "PHONE": 2})
            self.assertNotIn("newhandle", repr(metrics))
            expected = {
                "model": "test-model", "input": [
                    {"role": "developer", "content": "Summarize a support issue."},
                    {"role": "assistant", "content": "பான் எண் [PAN]"},
                    {"role": "user", "content": "యూపీఐ ఐడీ: [UPI_ID]"},
                    {"role": "user", "content": "ಆಧಾರ್ ಸಂಖ್ಯೆ [AADHAAR], फ़ोन [PHONE]"},
                ],
                "store": False, "stream": False, "max_output_tokens": 512,
            }
            self.assertEqual(records, [("/v1/responses", "Bearer synthetic-provider-key", expected)] * 2)
        finally:
            connection.close()
            server.trigger.pull_trigger(lambda: wasyncore.close_all(map=server._map))
            worker.join(timeout=2)
            server.task_dispatcher.shutdown()
            self.assertFalse(worker.is_alive())
