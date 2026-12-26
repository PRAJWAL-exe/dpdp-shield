"""Serve the interactive DPDP Shield walkthrough on loopback."""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter

from .filter import redact_text
from .gateway import ShieldedModel, TextMessage
from .normalize import matching_view
from .policy import DEFAULT_POLICY, ShieldError, text_size
from .server import ERRORS, ShieldAPI, _json_object, _request_body, _response, serve_http


ASSET_DIRECTORY = Path(__file__).with_name("demo_assets")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/demo.css": ("demo.css", "text/css; charset=utf-8"),
    "/demo.js": ("demo.js", "text/javascript; charset=utf-8"),
}
SECURITY_HEADERS = [
    ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
     "img-src data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"),
    ("Referrer-Policy", "no-referrer"),
]


def trace(text: str) -> tuple[int, dict]:
    attempted = 0
    rejected_at = "receive"
    normalized = None
    started = perf_counter()

    def model_stub(request):
        nonlocal attempted
        attempted += 1
        return request.messages[0].content

    try:
        size = text_size(text, DEFAULT_POLICY.max_text_bytes)
        rejected_at = "normalize"
        normalized = matching_view(text).text
        rejected_at = "detect"
        reading = redact_text(text)
        rejected_at = "dispatch"
        # The explanatory trace and the actual send use the same filter.
        payload = ShieldedModel(model_stub).send([TextMessage("user", text)])
    except ShieldError as rejection:
        code = rejection.args[0]
        status, message = ERRORS.get(code, ERRORS["SANITIZATION_FAILED"])
        return status, {
            "status": "blocked", "stage": rejected_at, "normalized": normalized,
            "error": {"code": code, "message": message}, "model_calls": attempted,
        }

    return 200, {
        "status": "sent", "normalized": normalized, "redacted": reading.text,
        "payload": {"messages": [{"role": "user", "content": payload}]},
        "spans": [{"start": item.start, "end": item.end, "type": item.entity.value} for item in reading.spans],
        "counts": dict(reading.counts), "input_bytes": size, "model_calls": attempted,
        "elapsed_ms": round((perf_counter() - started) * 1000, 2),
        "policy_version": reading.policy_version,
    }


class DemoAPI:
    def __init__(self, port: int):
        self._hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        method = environ.get("REQUEST_METHOD", "")
        if environ.get("HTTP_HOST") not in self._hosts:
            return ShieldAPI._error(start_response, "NOT_FOUND")
        if path in ASSETS and method == "GET":
            filename, content_type = ASSETS[path]
            content = (ASSET_DIRECTORY / filename).read_bytes()
            start_response("200 OK", [
                ("Content-Type", content_type), ("Content-Length", str(len(content))),
                ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), *SECURITY_HEADERS,
            ])
            return [content]
        if path != "/api/trace":
            return ShieldAPI._error(start_response, "NOT_FOUND")
        if method != "POST":
            return ShieldAPI._error(start_response, "METHOD_NOT_ALLOWED", [("Allow", "POST")])
        origin = environ.get("HTTP_ORIGIN")
        if origin and origin != f"http://{environ['HTTP_HOST']}":
            return ShieldAPI._error(start_response, "UNAUTHORIZED")
        try:
            request = json.loads(_request_body(environ).decode("utf-8"), object_pairs_hook=_json_object)
        except ShieldError as rejection:
            return ShieldAPI._error(start_response, rejection.args[0])
        except (ValueError, RecursionError):
            return ShieldAPI._error(start_response, "INVALID_JSON")
        if type(request) is not dict or request.keys() != {"text"} or type(request["text"]) is not str:
            return ShieldAPI._error(start_response, "UNSUPPORTED_CONTENT")
        status, result = trace(request["text"])
        return _response(start_response, status, result, SECURITY_HEADERS)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8876)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port from 1 to 65535.")
    try:
        serve_http(DemoAPI(args.port), "127.0.0.1", args.port)
    except ImportError:
        print("Install dpdp-shield[server] to run the demo.", file=sys.stderr)
        return 2
    except OSError:
        print(f"Cannot listen on 127.0.0.1:{args.port}. Choose a free port with --port.", file=sys.stderr)
        return 2
    return 0
