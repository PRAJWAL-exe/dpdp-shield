"""Operate a two-gateway release with staged traffic and fail-closed rollback."""

import argparse
import hmac
import json
import os
import secrets
import stat
import sys
import tempfile
from collections import Counter
from http.client import HTTPException
from pathlib import Path
from threading import BoundedSemaphore, Lock
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from .policy import ShieldError
from .provider import NoRedirect
from .server import (
    ERRORS, MAX_HTTP_BODY, ShieldAPI, _credential, _request_body, _response, authorization_header, serve_http,
)


STAGES = ("blocked", "stable", "5", "25", "100")
PERCENTAGES = {"stable": 0, "5": 5, "25": 25, "100": 100}
MAX_STAGE_BYTES = 128
DEFAULT_STATE = Path("/run/dpdp-rollout/stage")


def read_stage(path: Path) -> str:
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return "blocked"
        with path.open("rb") as source:
            raw = source.read(MAX_STAGE_BYTES + 1)
        stage = raw.decode("ascii").strip()
    except (OSError, UnicodeError):
        return "blocked"
    return stage if len(raw) <= MAX_STAGE_BYTES and stage in STAGES else "blocked"


def advance(path: Path, desired: str):
    """An operator advances one stage or returns to stable or blocked."""
    import fcntl

    if desired not in STAGES:
        raise ValueError("UNKNOWN_ROLLOUT_STAGE")
    with path.with_name(f".{path.name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_stage(path)
        if desired not in {current, "stable", "blocked"} and STAGES.index(desired) != STAGES.index(current) + 1:
            raise ValueError("INVALID_ROLLOUT_TRANSITION")
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".stage-", delete=False) as destination:
            temporary = Path(destination.name)
            try:
                destination.write(f"{desired}\n".encode("ascii"))
                destination.flush()
                os.fchmod(destination.fileno(), 0o644)
                os.fsync(destination.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)


class RolloutAPI:
    def __init__(self, state: Path, token: str, *, stable="http://stable:8080",
                 candidate="http://candidate:8080", draw=secrets.randbelow):
        self._state = state
        self._authorization = authorization_header(token)
        self._routes = {"stable": stable, "candidate": candidate}
        self._draw = draw
        self._open = build_opener(ProxyHandler({}), NoRedirect()).open
        self._slots = BoundedSemaphore(6)
        self._lock = Lock()
        self._counts = {name: Counter() for name in self._routes}
        self._rejects: Counter[str] = Counter()

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO")
        method = environ.get("REQUEST_METHOD")
        if path not in {"/healthz", "/release/status", "/v1/chat"}:
            return ShieldAPI._error(start_response, "NOT_FOUND")
        supported = "POST" if path == "/v1/chat" else "GET"
        if method != supported:
            return ShieldAPI._error(start_response, "METHOD_NOT_ALLOWED", [("Allow", supported)])
        if path == "/healthz":
            return _response(start_response, 200, {"status": "ok"})
        supplied = environ.get("HTTP_AUTHORIZATION", "").encode("utf-8")
        if not hmac.compare_digest(supplied, self._authorization):
            return self._reject(start_response, "UNAUTHORIZED")
        if path == "/release/status":
            with self._lock:
                counts = {name: dict(counts) for name, counts in self._counts.items()}
                rejects = dict(self._rejects)
            return _response(start_response, 200, {"stage": read_stage(self._state), "routes": counts, "rejects": rejects})
        if not self._slots.acquire(blocking=False):
            return self._reject(start_response, "BUSY")
        try:
            return self._chat(environ, start_response)
        finally:
            self._slots.release()

    def _chat(self, environ, start_response):
        if read_stage(self._state) == "blocked":
            return self._reject(start_response, "ROLLOUT_BLOCKED")
        try:
            raw = _request_body(environ)
        except ShieldError as rejection:
            return self._reject(start_response, rejection.args[0])
        stage = read_stage(self._state)
        if stage == "blocked":
            return self._reject(start_response, "ROLLOUT_BLOCKED")
        route = "candidate" if self._draw(100) < PERCENTAGES[stage] else "stable"
        headers = [("X-DPDP-Release", route)]
        request = Request(f"{self._routes[route]}/v1/chat", data=raw, method="POST", headers={
            "Authorization": self._authorization.decode("ascii"), "Content-Type": "application/json",
        })
        status, result = self._dispatch(request)
        with self._lock:
            self._counts[route][str(status)] += 1
        if status == 200:
            return _response(start_response, 200, {"text": result}, headers)
        return ShieldAPI._error(start_response, result, headers)

    def _reject(self, start_response, code: str):
        with self._lock:
            self._rejects[code] += 1
        return ShieldAPI._error(start_response, code)

    def _dispatch(self, request) -> tuple[int, str]:
        try:
            try:
                response = self._open(request, timeout=25)
            except HTTPError as error:
                response = error
            with response:
                status = response.code
                body = response.read(MAX_HTTP_BODY + 1)
            if len(body) > MAX_HTTP_BODY:
                raise ValueError("INVALID_GATEWAY_RESPONSE")
            document = json.loads(body)
            if status == 200 and type(document.get("text")) is str:
                return 200, document["text"]
            code = document["error"]["code"]
            if type(code) is str and code in ERRORS and ERRORS[code][0] == status:
                return status, code
        except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
        # There is deliberately no second backend request after a failed attempt.
        return 502, "TRANSPORT_FAILED"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    subcommands = parser.add_subparsers(dest="action", required=True)
    route = subcommands.add_parser("serve")
    route.add_argument("--host", default="127.0.0.1")
    route.add_argument("--port", type=int, default=8080)
    change = subcommands.add_parser("stage")
    change.add_argument("target", choices=STAGES)
    subcommands.add_parser("status")
    args = parser.parse_args()
    try:
        if args.action == "serve":
            serve_http(RolloutAPI(args.state, _credential("DPDP_GATEWAY_TOKEN")), args.host, args.port)
        elif args.action == "stage":
            advance(args.state, args.target)
            print(read_stage(args.state))
        else:
            print(read_stage(args.state))
    except (OSError, ValueError, ImportError):
        print("ROLLOUT_COMMAND_FAILED", file=sys.stderr)
        return 2
    return 0
