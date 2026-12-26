"""Verify the reference network and rollout controls on a local Docker Engine."""

import argparse
import subprocess
import sys
from uuid import uuid4


TOKEN = "synthetic-gh-ci-rollout-token"
PROBE = '''import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
headers = {"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN}
with urlopen(Request("http://gateway:8080/release/status", headers=headers), timeout=3) as response:
    stage = json.load(response)["stage"]
raw = "ఆధార్ XXXX XXXX ౧౨౩౪, ಪ್ಯಾನ್ AAAAA0000A, யுபிஐ ஐடி shield.rehearsal@fixturebank, फ़ोन ९XXXX १२३४५"
checked = "ఆధార్ [AADHAAR], ಪ್ಯಾನ್ [PAN], யுபிஐ ஐடி [UPI_ID], फ़ोन [PHONE]"
body = json.dumps({"messages": [{"role": "user", "content": raw}]}).encode()
try:
    response = urlopen(Request("http://gateway:8080/v1/chat", body, headers), timeout=8)
except HTTPError as error:
    response = error
with response:
    route = response.headers.get("X-DPDP-Release")
    result = json.load(response)
    print(f"Stage {stage}, HTTP {response.code}, release {route or 'blocked'}.")
    assert stage == EXPECTED_STAGE and response.code == EXPECTED_STATUS and route == EXPECTED_RELEASE
    if response.code == 200:
        assert result["text"] == checked
'''

HEALTH = '''import time
from urllib.request import urlopen
for _ in range(25):
    try:
        for host in ("127.0.0.1", "stable", "candidate"):
            with urlopen(f"http://{host}:8080/healthz", timeout=1) as response:
                assert response.status == 200
        break
    except OSError:
        time.sleep(.2)
else:
    raise SystemExit("Services did not become healthy")
'''


def verify(image: str, context: str | None):
    docker = ["docker", "--context", context] if context else ["docker"]
    prefix = f"dpdp-check-{uuid4().hex[:8]}"
    app, core, egress, volume = (f"{prefix}-{name}" for name in ("app", "core", "egress", "state"))
    router = f"{prefix}-rollout"
    containers = []
    networks = []
    mount = f"type=volume,src={volume},dst=/run/dpdp-rollout"
    hardening = ("--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true")

    def call(*args, stdin=None, quiet=True, check=True):
        result = subprocess.run([*docker, *args], input=stdin, text=True, capture_output=True)
        if result.returncode and check:
            print(result.stdout, result.stderr, file=sys.stderr)
            result.check_returncode()
        if not quiet:
            print(result.stdout.strip(), flush=True)
        return result.stdout.strip()

    def start(name, *args):
        full_name = f"{prefix}-{name}"
        call("run", "-d", "--name", full_name, *hardening, *args)
        containers.append(full_name)
        return full_name

    def run_in_app(script):
        call("run", "--rm", "-i", "--network", app, *hardening, "--entrypoint", "python", image, "-",
             stdin=script, quiet=False)

    def stage(name):
        call("run", "--rm", "--network", "none", "--user", "0:0", *hardening, "--mount", mount,
             "--entrypoint", "dpdp-shield-rollout", image, "stage", name)

    def request(stage_name, status, release=None):
        values = (f"TOKEN={TOKEN!r}\nEXPECTED_STAGE={stage_name!r}\nEXPECTED_STATUS={status}\n"
                  f"EXPECTED_RELEASE={release!r}\n")
        run_in_app(values + PROBE)

    try:
        for name in (app, core):
            call("network", "create", "--internal", "-o", "com.docker.network.bridge.gateway_mode_ipv4=isolated", name)
            networks.append(name)
        call("network", "create", egress)
        networks.append(egress)
        call("volume", "create", volume)
        provider = start("provider", "--network", egress, "--entrypoint", "python", image, "-m", "http.server", "9090")
        for release in ("stable", "candidate"):
            name = start(release, "--network", egress, "--env", f"DPDP_GATEWAY_TOKEN={TOKEN}", image, "--demo")
            call("network", "connect", "--alias", release, core, name)
        start("rollout", "--network", core, "--env", f"DPDP_GATEWAY_TOKEN={TOKEN}", "--mount", mount + ",readonly",
              "--entrypoint", "dpdp-shield-rollout", image, "serve", "--host", "0.0.0.0")
        call("network", "connect", "--alias", "gateway", app, router)
        call("exec", "-i", router, "python", "-", stdin=HEALTH)
        call("run", "--rm", "--network", app, *hardening, "--entrypoint", "python", image,
             "/opt/dpdp-shield/check_isolation.py", quiet=False)
        targets = []
        for container, network, port in ((f"{prefix}-stable", core, 8080), (provider, egress, 9090)):
            address = call("inspect", "--format", '{{(index .NetworkSettings.Networks "' + network + '").IPAddress}}', container)
            targets.append((address, port))
        provider_target = targets[-1]
        call("exec", f"{prefix}-stable", "python", "-c",
             f"import socket; socket.create_connection({provider_target!r}, timeout=2).close()")
        run_in_app(f'''import socket
for target in {targets!r}:
    try:
        socket.create_connection(target, timeout=2).close()
    except OSError:
        continue
    raise SystemExit("Application reached a private endpoint")
print("Direct gateway and provider access is blocked from the application network.")
''')
        request("blocked", 503)
        for name in ("stable", "5", "25", "100"):
            stage(name)
        request("100", 200, "candidate")
        call("container", "stop", "-t", "1", f"{prefix}-candidate")
        request("100", 502, "candidate")
        stage("stable")
        request("stable", 200, "stable")
        stage("blocked")
        request("blocked", 503)
    finally:
        for name in reversed(containers):
            call("container", "stop", "-t", "1", name, check=False)
            call("container", "rm", name, check=False)
        for name in networks:
            call("network", "rm", name, check=False)
        call("volume", "rm", volume, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="dpdp-shield:0.3.0")
    parser.add_argument("--context")
    args = parser.parse_args()
    verify(args.image, args.context)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
