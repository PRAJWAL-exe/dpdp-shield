"""Public text filter and original-span replacement."""

from collections import Counter
from dataclasses import dataclass, field
from time import monotonic
from types import MappingProxyType
from typing import Mapping

from .detectors import (
    Candidate, Entity, context_candidates, identity_candidates, phone_candidates, upi_candidates,
)
from .normalize import matching_view
from .policy import DEFAULT_POLICY, Policy, ShieldError, text_size


@dataclass(frozen=True, slots=True)
class Redaction:
    start: int
    end: int
    entity: Entity


@dataclass(frozen=True, slots=True)
class FilterResult:
    text: str = field(repr=False)
    counts: Mapping[Entity, int]
    policy_version: str
    spans: tuple[Redaction, ...] = field(repr=False)


def _combine(left: Candidate, right: Candidate) -> Candidate:
    end = max(left.end, right.end)
    if left.entity == right.entity:
        return Candidate(left.start, end, left.entity, max(left.confidence, right.confidence))
    if left.end >= right.end:
        if left.entity == Entity.UPI_ID or left.confidence > right.confidence:
            return left
        if left.start == right.start and left.end == right.end and right.confidence > left.confidence:
            return right
    return Candidate(left.start, end, Entity.REDACTED, 4)


def redact_text(text: str, policy: Policy = DEFAULT_POLICY) -> FilterResult:
    """Return sanitized text and original Unicode code-point spans."""
    if type(policy) is not Policy:
        raise ShieldError("INVALID_POLICY")
    text_size(text, policy.max_text_bytes)
    deadline = monotonic() + policy.max_scan_ms / 1000

    def check_budget() -> None:
        if monotonic() >= deadline:
            raise ShieldError("SCAN_TIMEOUT")

    try:
        view = matching_view(text)
        candidates = []
        scans = (
            upi_candidates(view.text, policy),
            identity_candidates(view.text),
            context_candidates(view.text),
            phone_candidates(view.text, check_budget),
        )
        for scan in scans:
            check_budget()
            for candidate in scan:
                check_budget()
                if len(candidates) == policy.max_candidates:
                    raise ShieldError("CANDIDATE_LIMIT")
                start, end = view.original_span(candidate.start, candidate.end)
                candidates.append(Candidate(start, end, candidate.entity, candidate.confidence))
        candidates.sort(key=lambda candidate: (candidate.start, -candidate.end, -candidate.confidence))

        merged: list[Candidate] = []
        for candidate in candidates:
            if merged and candidate.start < merged[-1].end:
                merged[-1] = _combine(merged[-1], candidate)
            else:
                merged.append(candidate)

        pieces = []
        spans = []
        cursor = 0
        for span in merged:
            pieces.extend((text[cursor:span.start], f"[{span.entity.value}]"))
            spans.append(Redaction(span.start, span.end, span.entity))
            cursor = span.end
        pieces.append(text[cursor:])
        check_budget()
        return FilterResult(
            "".join(pieces), MappingProxyType(dict(Counter(span.entity for span in spans))),
            policy.version, tuple(spans),
        )
    except ShieldError:
        raise
    except Exception:
        pass
    # Raise outside the handler so upstream reporters cannot inspect the cause.
    raise ShieldError("SANITIZATION_FAILED")
