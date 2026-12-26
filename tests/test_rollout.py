import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

from dpdp_shield.rollout import RolloutAPI, advance, read_stage

from test_api import TOKEN, message, request


class BackendResponse(io.BytesIO):
    def __init__(self, body, code=200):
        super().__init__(json.dumps(body).encode())
        self.code = code


class RolloutTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name) / "stage"
        self.api = RolloutAPI(self.state, TOKEN, draw=lambda _: 0)
        self.transport = Mock(side_effect=lambda *_args, **_options: BackendResponse({"text": "checked"}))
        self.api._open = self.transport

    def test_missing_or_invalid_state_blocks_without_opening_backend(self):
        for content in (None, "60", "100" + " " * 200, "indefinite"):
            if content is not None:
                self.state.write_text(content)
            status, _, reply = request(self.api, message("okay"))
            self.assertEqual((status, reply["error"]["code"]), (503, "ROLLOUT_BLOCKED"))
        self.transport.assert_not_called()

    def test_guarded_order_and_atomic_rollback(self):
        with self.assertRaisesRegex(ValueError, "INVALID_ROLLOUT_TRANSITION"):
            advance(self.state, "25")
        for stage in ("stable", "5", "25", "100"):
            advance(self.state, stage)
            self.assertEqual(read_stage(self.state), stage)
        advance(self.state, "stable")
        self.assertEqual(request(self.api, message("okay"))[1]["X-DPDP-Release"], "stable")
        advance(self.state, "blocked")
        self.assertEqual(request(self.api, message("okay"))[0], 503)
        self.assertEqual(self.transport.call_count, 1)

    def test_candidate_errors_do_not_escape_or_fall_back(self):
        advance(self.state, "stable")
        advance(self.state, "5")
        self.transport.side_effect = HTTPError(
            "http://candidate:8080/v1/chat", 502, "private", {}, io.BytesIO(b"private upstream details"),
        )
        status, headers, body = request(self.api, message("synthetic"))
        self.assertEqual((status, headers["X-DPDP-Release"], body["error"]["code"]),
                         (502, "candidate", "TRANSPORT_FAILED"))
        self.assertNotIn("private", repr(body))
        self.transport.assert_called_once()
        outbound = self.transport.call_args.args[0]
        self.assertEqual(outbound.full_url, "http://candidate:8080/v1/chat")
        self.assertEqual(outbound.data, message("synthetic"))
        status, _, snapshot = request(self.api, path="/release/status", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot, {"stage": "5", "routes": {"stable": {}, "candidate": {"502": 1}}, "rejects": {}})

    def test_routes_and_auth_are_allowlisted(self):
        advance(self.state, "stable")
        self.assertEqual(request(self.api, message("okay"), token="bad")[0], 401)
        self.assertEqual(request(self.api, path="/release/status", method="GET", token="bad")[0], 401)
        self.assertEqual(request(self.api, message("okay"), path="/v1/responses")[0], 404)
        self.assertEqual(request(self.api, message("okay"), content_type="text/plain")[0], 415)
        self.transport.assert_not_called()
        _, _, snapshot = request(self.api, path="/release/status", method="GET")
        self.assertEqual(snapshot["rejects"], {"UNAUTHORIZED": 2, "UNSUPPORTED_MEDIA": 1})
