"""An outbound boundary for allowlisted, fully assembled text messages."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from time import monotonic
from types import MappingProxyType
from typing import Callable, Generic, TypeVar

from .detectors import Entity
from .filter import redact_text
from .policy import DEFAULT_POLICY, Policy, ShieldError, text_size


Response = TypeVar("Response")
ROLES = frozenset({"system", "developer", "user", "assistant", "tool"})
MAX_MESSAGES = 128
MAX_CHUNKS = 1024


@dataclass(frozen=True, slots=True)
class TextMessage:
    role: str = field(repr=False)
    # All fragments in a tuple are literal chunks of the same text field.
    content: str | tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class SanitizedMessage:
    role: str
    content: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SanitizedRequest:
    messages: tuple[SanitizedMessage, ...]


class ShieldedModel(Generic[Response]):
    def __init__(
        self, transport: Callable[[SanitizedRequest], Response], policy: Policy = DEFAULT_POLICY,
        *, observe_redactions: Callable[[Mapping[Entity, int]], None] | None = None,
    ) -> None:
        if type(policy) is not Policy:
            raise ShieldError("INVALID_POLICY")
        if not callable(transport):
            raise ShieldError("INVALID_TRANSPORT")
        self._transport = transport
        self._policy = policy
        self._observe_redactions = observe_redactions

    def send(self, messages: list[TextMessage] | tuple[TextMessage, ...]) -> Response:
        if type(messages) not in (tuple, list) or not 0 < len(messages) <= MAX_MESSAGES:
            raise ShieldError("UNSUPPORTED_CONTENT")
        deadline = monotonic() + self._policy.max_scan_ms / 1000
        sanitized = []
        counts: Counter[Entity] = Counter()
        total = 0
        for message in tuple(messages):
            if (type(message) is not TextMessage or type(message.role) is not str
                    or message.role not in ROLES):
                raise ShieldError("UNSUPPORTED_CONTENT")
            text, size = self._assemble(message.content)
            total += size
            if total > self._policy.max_request_bytes:
                raise ShieldError("INPUT_TOO_LARGE")
            result = redact_text(text, self._policy)
            if monotonic() >= deadline:
                raise ShieldError("SCAN_TIMEOUT")
            sanitized.append(SanitizedMessage(message.role, result.text))
            counts.update(result.counts)

        # No provider call can start before every field has passed the filter.
        request = SanitizedRequest(tuple(sanitized))
        if self._observe_redactions is not None:
            self._observe_redactions(MappingProxyType(dict(counts)))
        try:
            return self._transport(request)
        except Exception:
            pass
        raise ShieldError("TRANSPORT_FAILED")

    def _assemble(self, content: str | tuple[str, ...]) -> tuple[str, int]:
        limit = self._policy.max_text_bytes
        if type(content) is str:
            return content, text_size(content, limit)
        if type(content) is not tuple or len(content) > MAX_CHUNKS:
            raise ShieldError("UNSUPPORTED_CONTENT")
        size = 0
        for chunk in content:
            size += text_size(chunk, limit - size)
        return "".join(content), size
