import io
import json
import unittest
from wsgiref.util import setup_testing_defaults

from dpdp_shield.demo import DemoAPI, trace
from dpdp_shield.policy import DEFAULT_POLICY


class DemoTests(unittest.TestCase):
    def test_trace_has_original_offsets_and_actual_checked_payload(self):
        source = "🔒 आधार XXXX XXXX १२३४, பான் AAAAA௦௦௦௦A; UPI shield.demo@fixturebank; ఫోన్ ౯XXXX ౧౨౩౪౫"
        code, report = trace(source)
        self.assertEqual(code, 200)
        self.assertIn("1234", report["normalized"])
        self.assertEqual(report["model_calls"], 1)
        self.assertEqual(report["payload"]["messages"][0]["content"], report["redacted"])
        self.assertEqual(report["counts"], {"AADHAAR": 1, "PAN": 1, "UPI_ID": 1, "PHONE": 1})
        first = report["spans"][0]
        self.assertEqual(source[first["start"]:first["end"]], "XXXX XXXX १२३४")
        self.assertNotIn("fixturebank", report["redacted"])

    def test_trace_distinguishes_early_and_scan_failures(self):
        cases = (
            ("A" * (DEFAULT_POLICY.max_text_bytes + 1), 413, "receive", "INPUT_TOO_LARGE"),
            ("upi://pay?pa= shield.demo@fixturebank", 422, "detect", "UNSUPPORTED_CONTENT"),
        )
        for text, status, stage, code in cases:
            with self.subTest(stage=stage):
                http_status, report = trace(text)
                self.assertEqual((http_status, report["stage"], report["error"]["code"]), (status, stage, code))
                self.assertEqual(report["model_calls"], 0)
                self.assertNotIn("payload", report)

    def test_short_explicit_aadhaar_is_redacted_in_the_model_stub(self):
        status, report = trace("nanna aadhaar 2012345678")
        self.assertEqual(status, 200)
        self.assertEqual(report["payload"]["messages"][0]["content"], "nanna aadhaar [AADHAAR]")
        self.assertEqual(report["counts"], {"AADHAAR": 1})

    def test_demo_routes_and_cross_origin_guard(self):
        app = DemoAPI(8765)

        def request(path, method="GET", *, origin=None, host="127.0.0.1:8765"):
            environ = {}
            setup_testing_defaults(environ)
            data = b'{"text":"PAN AAAAA0000A"}'
            environ.update({
                "HTTP_HOST": host, "PATH_INFO": path, "REQUEST_METHOD": method,
                "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
                "wsgi.input": io.BytesIO(data),
            })
            if origin is not None:
                environ["HTTP_ORIGIN"] = origin
            info = []
            response = b"".join(app(environ, lambda status, headers: info.append((status, dict(headers)))))
            status, headers = info[0]
            return int(status.split()[0]), headers, response

        status, headers, page = request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Request trace", page)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(request("/demo.js")[0], 200)
        self.assertEqual(request("/demo.css")[0], 200)
        self.assertEqual(request("/api/trace", "POST", origin="https://elsewhere.test")[0], 401)
        self.assertEqual(request("/api/trace", "POST", host="elsewhere.test:8765")[0], 404)
        status, headers, payload = request("/api/trace", "POST", origin="http://127.0.0.1:8765")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(payload)["redacted"], "PAN [PAN]")
