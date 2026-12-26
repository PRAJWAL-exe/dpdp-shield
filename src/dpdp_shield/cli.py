"""Read UTF-8 text from stdin or a local file and print redacted text."""

import argparse
import json
import sys
from pathlib import Path

from .filter import redact_text
from .policy import DEFAULT_POLICY, ShieldError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, help="UTF-8 input file (default: stdin)")
    parser.add_argument("--json", action="store_true", help="include aggregate counts and policy version")
    args = parser.parse_args()
    limit = DEFAULT_POLICY.max_text_bytes
    try:
        if args.file is None:
            data = sys.stdin.buffer.read(limit + 1)
        else:
            with args.file.open("rb") as source:
                data = source.read(limit + 1)
        if len(data) > limit:
            raise ShieldError("INPUT_TOO_LARGE")
        result = redact_text(data.decode("utf-8"))
    except ShieldError as error:
        print(error, file=sys.stderr)
        return 2
    except UnicodeError:
        print("INVALID_TEXT", file=sys.stderr)
        return 2
    except OSError:
        print("INPUT_READ_FAILED", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({
            "text": result.text, "counts": dict(result.counts), "policy_version": result.policy_version,
        }, ensure_ascii=False))
    else:
        sys.stdout.write(result.text)
    return 0
