"""Run Phase III and IV drills over loopback with a synthetic capture provider."""

import argparse
import json
import platform
import resource
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from pathlib import Path
from statistics import quantiles
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import perf_counter, sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from waitress import create_server, wasyncore

from dpdp_shield import DEFAULT_POLICY
from dpdp_shield.evaluation import benchmark, evaluate
from dpdp_shield.provider import OpenAIResponses, RESPONSES_URL
from dpdp_shield.rollout import RolloutAPI, advance
from dpdp_shield.server import HTTP_SERVER_OPTIONS, ShieldAPI


TOKEN = "staging-rehearsal-test-token"
RAW = ("ಕನ್ನಡ ಆಧಾರ್ ಸಂಖ್ಯೆ XXXX XXXX ೧೨೩೪ | பான் எண் AAAAA௦௦௦௦A | "
       "యూపీఐ ఐడీ: synthetic.rehearsal@fixturebank | फ़ोन: ९XXXX १२३४५ | Order REF-2048")
CHECKED = ("ಕನ್ನಡ ಆಧಾರ್ ಸಂಖ್ಯೆ [AADHAAR] | பான் எண் [PAN] | "
           "యూపీఐ ఐడీ: [UPI_ID] | फ़ोन: [PHONE] | Order REF-2048")
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
OPEN_LOCAL = build_opener(ProxyHandler({})).open


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


@contextmanager
def serve_local(app):
    server = create_server(app, host="127.0.0.1", port=0, **HTTP_SERVER_OPTIONS)
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.effective_port}"
    finally:
        server.trigger.pull_trigger(lambda: wasyncore.close_all(map=server._map))
        thread.join(timeout=5)
        server.task_dispatcher.shutdown()
        require(not thread.is_alive(), "server_shutdown")


class Capture:
    def __init__(self):
        self._lock = Lock()
        self.attempts = Counter()
        self.leaks = 0
        self.failed_model = None

    def record(self, body):
        valid = (body.get("store") is False and body.get("stream") is False and body.get("input")
                 and all(item["content"].rstrip(" ") == CHECKED for item in body["input"]))
        with self._lock:
            self.attempts[body["model"]] += 1
            if not valid:
                self.leaks += 1
            return valid and body["model"] != self.failed_model


@contextmanager
def capture_provider(capture):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if capture.record(data):
                status = 200
                body = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                         "content": [{"type": "output_text", "text": "synthetic summary"}]}]}
            else:
                status = 502
                body = {"error": {"message": "private provider diagnostic"}}
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, name="capture-provider", daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1/responses"
        finally:
            server.shutdown()
            worker.join(timeout=5)


def wire_request(base, payload=None, path="/v1/chat"):
    req = Request(base + path, data=payload, headers=HEADERS)
    try:
        response = OPEN_LOCAL(req, timeout=30)
    except HTTPError as error:
        response = error
    with response:
        return response.code, response.headers.get("X-DPDP-Release"), json.load(response)


def fixture(size=4096, fields=1):
    padding = " " * (size - len(RAW.encode("utf-8")))
    item = {"role": "user", "content": [RAW[:30], RAW[30:] + padding]}
    return json.dumps({"messages": [item] * fields}, ensure_ascii=False).encode()


def load(base, rate, duration):
    fixtures = (fixture(), fixture(65536), fixture(65536, 4))

    def invoke(payload, planned):
        code, _, body = wire_request(base, payload)
        return code, body.get("text") == "synthetic summary", (perf_counter() - planned) * 1000

    started = perf_counter()
    futures = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for index in range(rate * duration):
            planned = started + index / rate
            sleep(max(0, planned - perf_counter()))
            payload = fixtures[2 if index % 25 == 24 else 1 if index % 8 == 7 else 0]
            futures.append(pool.submit(invoke, payload, planned))
        results = [future.result() for future in futures]
    histogram = Counter(str(status) for status, _, _ in results)
    latency = quantiles((elapsed for _, _, elapsed in results), n=100, method="inclusive")
    return {
        "offered_rps": rate, "offered_requests": len(results), "responses": dict(histogram),
        "expected_successes": sum(code == 200 and valid for code, valid, _ in results),
        "end_to_end_p95_ms": round(latency[94], 2), "end_to_end_p99_ms": round(latency[98], 2),
    }


def rehearse(rate, duration, *, enforce_scan_budget=True):
    report = evaluate()
    thresholds = benchmark()
    require(all(report["gates"].values()), "holdout_gate")
    scan_budget_passed = thresholds["4096"]["p95_ms"] <= 10 and thresholds["65536"]["p99_ms"] <= 50
    if enforce_scan_budget:
        require(scan_budget_passed, "local_scan_budget")
    with TemporaryDirectory() as directory, ExitStack() as stack:
        state = Path(directory) / "stage"
        capture = Capture()
        upstream = stack.enter_context(capture_provider(capture))

        def local_provider(outbound, timeout):
            require(outbound.full_url == RESPONSES_URL, "unexpected_destination")
            return OPEN_LOCAL(Request(upstream, data=outbound.data, headers=dict(outbound.header_items())), timeout=timeout)

        gateways = {}
        for release in ("stable", "candidate"):
            transport = OpenAIResponses("synthetic-rehearsal-provider-key", release, open_request=local_provider)
            gateways[release] = stack.enter_context(serve_local(ShieldAPI(transport, TOKEN)))
        draws = count()
        route = RolloutAPI(state, TOKEN, **gateways, draw=lambda maximum: next(draws) % maximum)
        edge = stack.enter_context(serve_local(route))
        probe = fixture()
        require(wire_request(edge, probe)[2]["error"]["code"] == "ROLLOUT_BLOCKED", "initial_block")
        require(not capture.attempts, "initial_block_called_provider")

        stages = {}
        for stage, expected_candidate in (("stable", 0), ("5", 5), ("25", 25), ("100", 100)):
            advance(state, stage)
            routed = Counter()
            for _ in range(100):
                code, destination, result = wire_request(edge, probe)
                require(code == 200 and result.get("text") == "synthetic summary", "stage_probe")
                routed[destination] += 1
            require(routed["candidate"] == expected_candidate and routed["stable"] == 100 - expected_candidate,
                    "stage_distribution")
            stages[stage] = dict(routed)

        baseline = load(edge, rate, duration)
        peak = load(edge, rate * 2, duration)
        for result in (baseline, peak):
            require(result["expected_successes"] == result["offered_requests"], "load_dispatch")

        before = capture.attempts.copy()
        with patch("dpdp_shield.filter.matching_view", side_effect=RuntimeError("synthetic scanner failure")):
            status, _, result = wire_request(edge, probe)
        require(status == 503 and result["error"]["code"] == "SANITIZATION_FAILED", "scanner_drill")
        require(capture.attempts == before, "scanner_failure_called_provider")
        overflow = json.dumps({"messages": [{"role": "user", "content": "x" * 65537}]}).encode()
        status, _, result = wire_request(edge, overflow)
        require(status == 413 and result["error"]["code"] == "INPUT_TOO_LARGE", "overflow_drill")
        require(capture.attempts == before, "overflow_called_provider")

        capture.failed_model = "candidate"
        status, destination, result = wire_request(edge, probe)
        require(status == 502 and destination == "candidate" and result["error"]["code"] == "TRANSPORT_FAILED", "provider_drill")
        require(capture.attempts == before + Counter({"candidate": 1}), "provider_failure_fell_back")
        advance(state, "stable")
        require(wire_request(edge, probe) == (200, "stable", {"text": "synthetic summary"}), "stable_rollback")
        advance(state, "blocked")
        before_blocked = capture.attempts.copy()
        require(wire_request(edge, probe)[2]["error"]["code"] == "ROLLOUT_BLOCKED", "emergency_block")
        require(capture.attempts == before_blocked and capture.leaks == 0, "capture_leak_or_bypass")
        status, _, release_status = wire_request(edge, path="/release/status")
        require(status == 200 and release_status["stage"] == "blocked", "release_state_drift")
        for base in gateways.values():
            status, _, metrics = wire_request(base, path="/metrics")
            encoded = json.dumps(metrics)
            require(status == 200 and "synthetic.rehearsal" not in encoded and "diagnostic" not in encoded,
                    "unsafe_metrics")

    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_divisor = 1024**2 if sys.platform == "darwin" else 1024
    return {
        "scope": "local synthetic rehearsal with a capture provider",
        "time_utc": datetime.now(timezone.utc).isoformat(), "runtime": platform.python_version(),
        "worker": f"{platform.system()} {platform.machine()}", "policy_version": DEFAULT_POLICY.version,
        "holdout_fingerprint": report["corpus_sha256"], "holdout_gates": report["gates"],
        "local_scan_timings": thresholds, "scan_budget": {"enforced": enforce_scan_budget, "passed": scan_budget_passed},
        "rollout_probes": stages, "load": [baseline, peak],
        "capture": {"provider_attempts": dict(capture.attempts), "leaks": capture.leaks},
        "peak_rehearsal_rss_mib": round(peak_rss / rss_divisor, 1),
        "drills": {"scanner_failure": "blocked", "oversize": "blocked", "provider_failure": "isolated",
                   "rollback": "stable enforcement verified", "emergency_block": "no provider calls"},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rps", type=int, default=8, help="reference staging requests per second")
    parser.add_argument("--duration", type=int, default=5, help="seconds at each load level")
    parser.add_argument("--shared-runner", action="store_true", help="report scan timings without a hardware-dependent gate")
    args = parser.parse_args()
    if not 2 <= args.rps <= 32 or not 2 <= args.duration <= 60:
        parser.error("Expected 2–32 requests per second and 2–60 seconds per load level.")
    try:
        print(json.dumps(rehearse(args.rps, args.duration, enforce_scan_budget=not args.shared_runner), indent=2))
    except (RuntimeError, OSError) as error:
        code = error.args[0] if type(error) is RuntimeError else "network_failure"
        print(json.dumps({"rehearsal": "failed", "check": code}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
