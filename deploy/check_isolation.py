"""Run in the application network to verify the gateway route and outbound isolation."""

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


def main():
    opener = build_opener(ProxyHandler({}))
    with opener.open("http://gateway:8080/healthz", timeout=5) as response:
        if json.load(response) != {"status": "ok"}:
            raise SystemExit("Gateway health check failed")
    request = Request("http://gateway:8080/v1/chat", method="POST", data=b"{}")
    try:
        opener.open(request, timeout=5).close()
    except HTTPError as error:
        with error:
            if error.code != 401:
                raise SystemExit("Gateway authentication check failed") from None
    else:
        raise SystemExit("Gateway accepted an unauthenticated request")

    for row in Path("/proc/net/route").read_text().splitlines()[1:]:
        columns = row.split()
        if columns[1] == "00000000" and int(columns[3], 16) & 1:
            raise SystemExit("Application container has an IPv4 default route")
    ipv6 = Path("/proc/net/ipv6_route")
    if ipv6.exists():
        for row in ipv6.read_text().splitlines():
            columns = row.split()
            if columns[0] == "0" * 32 and columns[1] == "00" and columns[-1] != "lo" and int(columns[-2], 16) & 1:
                raise SystemExit("Application container has an IPv6 default route")
    print("Gateway reachable and authenticated. Application container has no external default route.")


if __name__ == "__main__":
    main()
