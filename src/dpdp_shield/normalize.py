"""A matching view with a map back to the untouched input string."""

import unicodedata
from dataclasses import dataclass


PUNCTUATION = str.maketrans({
    "−": "-", "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
    "∗": "*", "×": "*", "•": "*", "●": "*", "◦": "*", "∙": "*",
})
ASCII_MATCH = tuple(
    "\n" if char in "\r\n\v\f" else " " if char.isspace() else char.lower()
    for char in map(chr, range(128))
)
ASCII_WHITESPACE = str.maketrans("\t\r\v\f\x1c\x1d\x1e\x1f", " \n\n\n    ")


@dataclass(frozen=True, slots=True)
class MatchingView:
    text: str
    origins: tuple[int, ...] | None = None

    def original_span(self, start: int, end: int) -> tuple[int, int]:
        if self.origins is None:
            return start, end
        return self.origins[start], self.origins[end - 1] + 1


def matching_view(source: str) -> MatchingView:
    if source.isascii():
        return MatchingView(source.lower().translate(ASCII_WHITESPACE))

    chars = []
    origins = []
    for index, char in enumerate(source):
        codepoint = ord(char)
        if codepoint < 128:
            chars.append(ASCII_MATCH[codepoint])
            origins.append(index)
            continue
        category = unicodedata.category(char)
        if category == "Cf" or 0xFE00 <= codepoint <= 0xFE0F:
            continue
        if char in "\r\n\v\f" or category in {"Zl", "Zp"}:
            normalized = "\n"
        elif char.isspace():
            normalized = " "
        elif category == "Nd":
            normalized = str(unicodedata.decimal(char))
        else:
            # Decompose vowel signs so composed and pasted decomposed forms match.
            normalized = unicodedata.normalize("NFKD", char).casefold().translate(PUNCTUATION)
        chars.append(normalized)
        origins.extend([index] * len(normalized))
    return MatchingView("".join(chars), tuple(origins))
