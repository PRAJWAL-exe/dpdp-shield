"""Versioned rules and request budgets."""

import re
from dataclasses import dataclass

# NPCI BHIM, Google Pay, PhonePe, Paytm and SBI documented handles. See README.md.
UPI_HANDLES = frozenset({
    "upi", "okaxis", "okhdfcbank", "okicici", "oksbi", "ibl", "ybl", "axl", "sbi",
    "ptaxis", "pthdfc", "ptsbi", "ptyes", "paytm",
})


class ShieldError(Exception):
    """A safe error code for callers. The exception never echoes the input."""


@dataclass(frozen=True, slots=True)
class Policy:
    version: str = "phase2.1"
    max_text_bytes: int = 64 * 1024
    max_request_bytes: int = 256 * 1024
    max_candidates: int = 4096
    max_scan_ms: int = 250
    upi_handles: frozenset[str] = UPI_HANDLES

    def __post_init__(self) -> None:
        valid = (
            type(self.version) is str
            and re.fullmatch(r"[a-zA-Z0-9._-]{1,40}", self.version)
            and type(self.max_text_bytes) is int and 0 < self.max_text_bytes <= 64 * 1024
            and type(self.max_request_bytes) is int
            and self.max_text_bytes <= self.max_request_bytes <= 256 * 1024
            and type(self.max_candidates) is int and 0 < self.max_candidates <= 4096
            and type(self.max_scan_ms) is int and 0 < self.max_scan_ms <= 1000
            and type(self.upi_handles) is frozenset
            and UPI_HANDLES <= self.upi_handles
            and all(type(handle) is str and re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", handle)
                    for handle in self.upi_handles)
        )
        if not valid:
            raise ShieldError("INVALID_POLICY")


DEFAULT_POLICY = Policy()


def text_size(text: str, limit: int) -> int:
    if type(text) is not str:
        raise ShieldError("UNSUPPORTED_CONTENT")
    # Every code point needs at least one UTF-8 byte. Avoid encoding oversized inputs.
    if len(text) > limit:
        raise ShieldError("INPUT_TOO_LARGE")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        size = None
    if size is None:
        raise ShieldError("INVALID_TEXT")
    if size > limit:
        raise ShieldError("INPUT_TOO_LARGE")
    return size
