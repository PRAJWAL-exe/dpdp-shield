"""Authenticated HTTP entry point for the checked model adapter."""

import argparse
import hmac
import json
import os
import re
import sys
from collections import Counter
from http import HTTPStatus
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import monotonic

from .gateway import MAX_CHUNKS, MAX_MESSAGES, ShieldedModel, TextMessage
from .policy import DEFAULT_POLICY, Policy, ShieldError
from .provider import OpenAIResponses


MAX_HTTP_BODY = 2 * 1024 * 1024  # Allow JSON escaping overhead within the logical limit.
ERRORS = {
    "INVALID_JSON": (400, "Send a valid JSON request."),
    "INVALID_TEXT": (422, "Send text with valid Unicode."),
    "UNAUTHORIZED": (401, "Supply a valid gateway credential."),
    "NOT_FOUND": (404, "Unknown endpoint."),
    "METHOD_NOT_ALLOWED": (405, "Use the documented request method."),
    "INPUT_TOO_LARGE": (413, "Reduce the amount of text and retry."),
    "UNSUPPORTED_MEDIA": (415, "Send uncompressed application/json."),
    "UNSUPPORTED_CONTENT": (422, "Send supported text messages only."),
    "CANDIDATE_LIMIT": (422, "Split the text into smaller requests and retry."),
    "SCAN_TIMEOUT": (503, "Text could not be checked in time. Retry with less text."),
    "BUSY": (503, "The gateway is busy. Retry shortly."),
    "ROLLOUT_BLOCKED": (503, "Model access is paused."),
    "TRANSPORT_FAILED": (502, "The model provider is temporarily unavailable."),
    "SANITIZATION_FAILED": (503, "Text could not be checked. Retry shortly."),
}


class Metrics:
    """Process-wide counters with only fixed labels and aggregate values."""

    def __init__(self, version: str):
        self._version = version
        self._lock = Lock()
        self._counts: Counter = Counter()
        self._rejects: Counter = Counter()
        self._redactions: Counter = Counter()
        self._latency_ms: Counter = Counter()

    def redactions(self, counts):
        with self._lock:
            self._redactions.update(counts)

    def provider_call(self):
        with self._lock:
            self._counts["provider_attempts"] += 1

    def request(self, error: str | None, elapsed_ms: float):
        with self._lock:
            self._counts["requests"] += 1
            if error is not None:
                self._rejects[error] += 1
            else:
                self._counts["successes"] += 1
            bucket = next((str(bound) for bound in (10, 50, 250, 1000, 5000) if elapsed_ms <= bound), "overflow")
            self._latency_ms[bucket] += 1

    def snapshot(self):
        with self._lock:
            return {
                "policy_version": self._version,
                "totals": dict(self._counts),
                "rejects": dict(self._rejects),
                "redactions": dict(self._redactions),
                "request_latency_ms_buckets": dict(self._latency_ms),
            }


def _json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _invalid_constant(_value):
    raise ValueError("invalid JSON constant")


def _request_body(environ) -> bytes:
    content_type = environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json" or environ.get("HTTP_CONTENT_ENCODING", "identity") != "identity":
        raise ShieldError("UNSUPPORTED_MEDIA")
    length = environ.get("CONTENT_LENGTH", "")
    if not re.fullmatch(r"[0-9]{1,12}", length) or int(length) == 0:
        raise ShieldError("INVALID_JSON")
    if int(length) > MAX_HTTP_BODY:
        raise ShieldError("INPUT_TOO_LARGE")
    raw = environ["wsgi.input"].read(int(length))
    if len(raw) != int(length):
        raise ShieldError("INVALID_JSON")
    return raw


def _messages(environ) -> list[TextMessage]:
    raw = _request_body(environ)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        document = None
    if document is None:
        raise ShieldError("INVALID_JSON")
    if type(document) is not dict or document.keys() != {"messages"}:
        raise ShieldError("UNSUPPORTED_CONTENT")
    messages = document["messages"]
    if type(messages) is not list or not 0 < len(messages) <= MAX_MESSAGES:
        raise ShieldError("UNSUPPORTED_CONTENT")
    result = []
    for item in messages:
        if type(item) is not dict or item.keys() != {"role", "content"}:
            raise ShieldError("UNSUPPORTED_CONTENT")
        content = item["content"]
        if type(content) is list and 0 < len(content) <= MAX_CHUNKS:
            content = tuple(content)
        if type(content) not in (str, tuple):
            raise ShieldError("UNSUPPORTED_CONTENT")
        result.append(TextMessage(item["role"], content))
    return result


def _response(start_response, status: int, body: dict, headers=()):
    content = json.dumps(body, ensure_ascii=True).encode("utf-8")
    start_response(f"{status} {HTTPStatus(status).phrase}", [
        ("Content-Type", "application/json"), ("Content-Length", str(len(content))),
        ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), *headers,
    ])
    return [content]


class ShieldAPI:
    def __init__(self, transport, token: str, policy: Policy = DEFAULT_POLICY, *, concurrency: int = 6):
        self._authorization = authorization_header(token)
        self._slots = BoundedSemaphore(concurrency)
        self.metrics = Metrics(policy.version)

        def dispatch(request):
            self.metrics.provider_call()
            return transport(request)

        self._gateway = ShieldedModel(dispatch, policy, observe_redactions=self.metrics.redactions)

    def __call__(self, environ, start_response):
        route = environ.get("PATH_INFO", "")
        method = environ.get("REQUEST_METHOD", "")
        if route not in {"/healthz", "/metrics", "/v1/chat"}:
            return self._error(start_response, "NOT_FOUND")
        supported = "POST" if route == "/v1/chat" else "GET"
        if supported != method:
            return self._error(start_response, "METHOD_NOT_ALLOWED", [("Allow", supported)])
        if route == "/healthz":
            return _response(start_response, 200, {"status": "ok"})

        supplied = environ.get("HTTP_AUTHORIZATION", "").encode("utf-8")
        authorized = hmac.compare_digest(supplied, self._authorization)
        if route == "/metrics":
            if authorized:
                return _response(start_response, 200, self.metrics.snapshot())
            return self._error(start_response, "UNAUTHORIZED")

        then = monotonic()
        error = "UNAUTHORIZED"
        if authorized:
            error = "BUSY"
            if self._slots.acquire(blocking=False):
                try:
                    output = self._gateway.send(_messages(environ))
                    error = None if type(output) is str else "TRANSPORT_FAILED"
                except ShieldError as rejection:
                    code = rejection.args[0] if rejection.args else None
                    error = code if type(code) is str and code in ERRORS else "SANITIZATION_FAILED"
                except Exception:
                    error = "SANITIZATION_FAILED"
                finally:
                    self._slots.release()

        self.metrics.request(error, (monotonic() - then) * 1000)
        if error is not None:
            return self._error(start_response, error)
        return _response(start_response, 200, {"text": output})

    @staticmethod
    def _error(start_response, code, headers=()):
        status, message = ERRORS[code]
        if code == "UNAUTHORIZED":
            headers = [*headers, ("WWW-Authenticate", "Bearer")]
        return _response(start_response, status, {"error": {"code": code, "message": message}}, headers)


def _credential(name: str) -> str:
    path = os.environ.get(f"{name}_FILE")
    value = os.environ.get(name)
    if path and value:
        raise ValueError("AMBIGUOUS_CREDENTIAL_CONFIGURATION")
    if path:
        with Path(path).open("r", encoding="utf-8") as source:
            content = source.read(1025)
        if len(content) > 1024:
            raise ValueError("INVALID_CREDENTIAL_CONFIGURATION")
        return content.strip()
    return value or ""


def authorization_header(token: str) -> bytes:
    if not re.fullmatch(r"[a-zA-Z0-9._~+/=-]{24,256}", token):
        raise ValueError("INVALID_GATEWAY_TOKEN")
    return f"Bearer {token}".encode("ascii")


HTTP_SERVER_OPTIONS = {
    "threads": 8, "connection_limit": 32, "backlog": 64, "channel_timeout": 30,
    "max_request_header_size": 8192, "max_request_body_size": MAX_HTTP_BODY,
    # The HTTP server keeps request bodies within a bounded in-memory buffer.
    "inbuf_overflow": MAX_HTTP_BODY + 1, "outbuf_overflow": MAX_HTTP_BODY * 2,
    "expose_tracebacks": False, "log_socket_errors": False, "ident": "dpdp-shield",
}


def serve_http(app, host: str, port: int):
    from waitress import serve

    serve(app, host=host, port=port, **HTTP_SERVER_OPTIONS)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--demo", action="store_true", help="echo checked text locally without a model call")
    args = parser.parse_args()
    try:
        token = _credential("DPDP_GATEWAY_TOKEN")
        if args.demo:
            def transport(request):
                return "\n".join(message.content for message in request.messages)
        else:
            transport = OpenAIResponses(_credential("OPENAI_API_KEY"), os.environ.get("DPDP_MODEL", ""))
        app = ShieldAPI(transport, token)
    except (ValueError, OSError):
        print("INVALID_GATEWAY_CONFIGURATION", file=sys.stderr)
        return 2
    try:
        serve_http(app, args.host, args.port)
    except ImportError:
        print("Install dpdp-shield[server] to run the gateway.", file=sys.stderr)
        return 2
    return 0
