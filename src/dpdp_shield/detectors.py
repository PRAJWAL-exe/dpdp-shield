"""Recognize candidate spans in the normalized view."""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Iterator

import phonenumbers

from .checksum import aadhaar_checksum
from .policy import Policy, ShieldError
from .regional import (
    DIGIT_WORDS, PARTIAL_TERMS, PAYMENT_TERMS, QUALIFIERS, REFERENCE_TERMS, REGIONAL_LABELS, literal_terms,
)


class Entity(StrEnum):
    AADHAAR = "AADHAAR"
    PAN = "PAN"
    UPI_ID = "UPI_ID"
    PHONE = "PHONE"
    REDACTED = "REDACTED"


@dataclass(frozen=True, slots=True)
class Candidate:
    start: int
    end: int
    entity: Entity
    confidence: int


ENGLISH_LABELS = {
    Entity.AADHAAR: r"(?:aadhaara|aadhaar|aadhara|aadhar|adhar|adhaar)(?:[ -]{1,3}card)?",
    Entity.PAN: r"(?:pan|p[. ]a[. ]n)(?:[ -]{1,3}card)?",
    Entity.UPI_ID: r"(?:u[. ]?p[. ]?i|vpa|payment[ -]{1,3}(?:address|id))",
    Entity.PHONE: r"(?:mobile|mob\.?|phone|whats[ -]?app|tel\.?|contact|landline|call|"
                  r"mera[ ]{1,3}(?:number|no\.?|num))",
}
LABELS = {
    entity: rf"(?:{literal_terms(REGIONAL_LABELS[entity.value])}|{english})"
    for entity, english in ENGLISH_LABELS.items()
}
# Python's word class excludes vowel signs and other combining marks. Treat
# Indic marks as part of a word when checking labels and spelled-out digits.
INDIC_MARKS = "".join(
    char for char in map(chr, range(0x0900, 0x0E00)) if unicodedata.category(char).startswith("M")
)
WORD = rf"[\w{INDIC_MARKS}\u0300-\u036f]"
WORD_START = rf"(?<!{WORD})"
WORD_END = rf"(?!{WORD})"
# Identifiers can be adjacent to text in a different script. A boundary on
# letters, digits and underscores in the identifier's own alphabet is enough.
ID_CHAR = r"[a-z0-9_]"
ID_START = rf"(?<!{ID_CHAR})"
ID_END = rf"(?!{ID_CHAR})"
GLUE = r"[ \t\n:=#`\"'→-]{0,8}"
PARTIAL_TEXT = rf"(?:last(?: four| 4)?|ending(?: in)?|aakhri|{literal_terms(PARTIAL_TERMS)})"
QUALIFIER = (
    rf"(?:{PARTIAL_TEXT}|{literal_terms(QUALIFIERS)}|"
    r"number|num|no\.?|id|card|is|hai|he|ka|mera|pe|par|karo|save|sankhye|sankhya|nambar)"
)
LABEL_END = rf"(?:{WORD_END}|(?=[0-9]))"
LABEL_SEPARATOR = rf"{GLUE}(?:{QUALIFIER}{LABEL_END}{GLUE}){{0,3}}"
LABEL_ALIASES = "|".join(f"(?P<label_{entity.value}>{pattern})" for entity, pattern in LABELS.items())
# Written digits may immediately follow an otherwise complete native label.
LABEL_PREFIX = re.compile(rf"{WORD_START}(?:{LABEL_ALIASES}){LABEL_END}{LABEL_SEPARATOR}")
LABEL_BEFORE = {
    entity: re.compile(rf"{WORD_START}{pattern}{WORD_END}{LABEL_SEPARATOR}$")
    for entity, pattern in LABELS.items()
}
SUFFIX_CUE = literal_terms(("is", "hai", "he", "mera", "मेरे", "मेरा", "है", "ಇದು", "ನನ್ನ", "என்", "இது", "ఇది", "నా"))
LABEL_AFTER = {
    entity: re.compile(rf"^{GLUE}(?:{SUFFIX_CUE}{WORD_END}{GLUE}){{0,3}}{pattern}{WORD_END}")
    for entity, pattern in LABELS.items()
}
REFERENCE_BEFORE = re.compile(
    rf"(?:{WORD_START}(?:utr|ref(?:erence)?|txn|transaction|invoice|order|ticket|amount|price|rs\.?|sku|"
    rf"coupon|{literal_terms(REFERENCE_TERMS)}){WORD_END}{LABEL_SEPARATOR}|[₹$€£][ ]{{0,4}})$"
)
GENERIC_NUMBER_LABELS = frozenset({"नंबर", "नम्बर"})


def _labelled(text: str, start: int, end: int, entity: Entity) -> bool:
    return bool(
        LABEL_BEFORE[entity].search(text[max(0, start - 64):start])
        or LABEL_AFTER[entity].match(text[end:end + 48])
    )


AADHAAR_SHAPE = re.compile(
    r"(?<![a-z0-9_+])(?:[0-9]{12}|[0-9]{4}[ .\n-]{1,4}[0-9]{4}[ .\n-]{1,4}[0-9]{4}|"
    r"[x*]{4}[ .\n-]{0,4}[x*]{4}[ .\n-]{0,4}[0-9]{4})(?![a-z0-9_])"
)
PAN_SHAPE = re.compile(
    rf"{ID_START}[a-z]{{5}}[ .\n-]{{0,4}}[0-9]{{4}}[ .\n-]{{0,4}}[a-z]{ID_END}"
)
PAN_LABELED = re.compile(
    rf"[a-z*](?:[ .\n-]{{0,3}}[a-z*]){{4}}(?:[ .\n-]{{0,3}}[0-9x*oil]){{4}}[ .\n-]{{0,3}}[a-z*]{ID_END}"
)
PAN_HOLDER_TYPES = frozenset("abcfghjlpt")


def identity_candidates(text: str) -> Iterator[Candidate]:
    for match in AADHAAR_SHAPE.finditer(text):
        start, end = match.span()
        compact = re.sub(r"[ .\n-]", "", match[0])
        labelled = _labelled(text, start, end, Entity.AADHAAR)
        if labelled or compact[0] in "x*":
            yield Candidate(start, end, Entity.AADHAAR, 3)
        elif (compact[0] in "23456789" and aadhaar_checksum(compact)
              and not REFERENCE_BEFORE.search(text[max(0, start - 40):start])):
            yield Candidate(start, end, Entity.AADHAAR, 2)

    for match in PAN_SHAPE.finditer(text):
        start, end = match.span()
        compact = re.sub(r"[ .\n-]", "", match[0])
        labelled = _labelled(text, start, end, Entity.PAN)
        if labelled or (compact[3] in PAN_HOLDER_TYPES and compact[5:9] != "0000"
                        and not REFERENCE_BEFORE.search(text[max(0, start - 40):start])):
            yield Candidate(start, end, Entity.PAN, 3 if labelled else 2)


DIGIT_ALTERNATIVES = literal_terms(DIGIT_WORDS)
NUMERIC_TOKEN = re.compile(
    rf"[0-9x*]{{1,32}}{ID_END}|{DIGIT_ALTERNATIVES}{WORD_END}|[0-9oilx*]{{1,32}}{ID_END}"
)
NUMERIC_GAP = re.compile(r"[ .\n/()-]{1,4}")
DIAL_START = re.compile(r"(?:\+[ ]{0,3}|\([ ]{0,2})")
EXTENSION = re.compile(rf"[ ,;.]{{0,4}}(?:ext\.?|x|#)[ :=.-]{{0,3}}[0-9]{{1,6}}{ID_END}")
PARTIAL_CUE = re.compile(PARTIAL_TEXT)
OCR_DIGITS = str.maketrans("oil", "011")


def _labelled_number(text: str, start: int) -> tuple[str, int]:
    dial = DIAL_START.match(text, start)
    position = dial.end() if dial else start
    end = start
    parts = []
    while (token := NUMERIC_TOKEN.match(text, position)) is not None:
        parts.append(DIGIT_WORDS.get(token[0], token[0]))
        end = token.end()
        gap = NUMERIC_GAP.match(text, end)
        if len(parts) > 15 or gap is None or gap[0].count("\n") > 1:
            break
        position = gap.end()
    digits = "".join(parts)
    if sum(digits.count(char) for char in "oil") > 2:
        return "", start
    return digits.translate(OCR_DIGITS), end


def context_candidates(text: str) -> Iterator[Candidate]:
    for label in LABEL_PREFIX.finditer(text):
        start = label.end()
        if label["label_PAN"] is not None:
            match = PAN_LABELED.match(text, start)
            if match:
                yield Candidate(start, match.end(), Entity.PAN, 3)
            continue
        phone_label = label["label_PHONE"]
        if label["label_AADHAAR"] is None and phone_label is None:
            continue
        if (phone_label in GENERIC_NUMBER_LABELS
                and REFERENCE_BEFORE.search(text[max(0, label.start() - 40):label.start()])):
            continue

        digits, end = _labelled_number(text, start)
        partial = len(digits) == 4 and PARTIAL_CUE.search(label[0])
        if label["label_AADHAAR"] is not None:
            # The explicit label also protects values missing one or two digits.
            if 10 <= len(digits) <= 12 or partial:
                yield Candidate(start, end, Entity.AADHAAR, 3)
        else:
            visible_digits = sum(char.isdigit() for char in digits)
            short_masked = 8 <= len(digits) < 10 and 4 <= visible_digits < len(digits)
            if visible_digits and (10 <= len(digits) <= 15 or partial or short_masked):
                end = _phone_end(text, start, end)
                yield Candidate(start, end, Entity.PHONE, 3)


UPI_LINK = re.compile(r"(?<![a-z0-9_])upi(?:://|%3a%2f%2f)[^\s<>\"'`]+")
BROKEN_LINK = re.compile(r"\s{1,8}[@=&]")
VPA = re.compile(
    r"(?<![a-z0-9_.+%@-])(?P<local>[a-z0-9](?:[a-z0-9_.+%-]{0,62}[a-z0-9])?)"
    r"[ ]{0,3}(?:@|\[[ ]{0,2}at[ ]{0,2}\]|\([ ]{0,2}at[ ]{0,2}\)|%40)"
    r"[ ]{0,3}(?P<handle>[a-z0-9][a-z0-9-]{0,62}(?:\.[a-z0-9-]{1,63}){0,4})"
    r"(?![a-z0-9_@-]|\.[\w-])"
)
PAYMENT_BEFORE = re.compile(
    rf"{WORD_START}(?:pay(?:ment)?|bhejo|bhugtan|transfer|{literal_terms(PAYMENT_TERMS)}){WORD_END}"
    rf"{GLUE}(?:(?:to|at|kar(?:o|na)?|को|पे|पर){GLUE}){{0,2}}$"
)


def upi_candidates(text: str, policy: Policy) -> Iterator[Candidate]:
    for match in UPI_LINK.finditer(text):
        body = match[0].rstrip(").,;!]}।")
        if (body.endswith(("=", "&", "?", "%3d", "%26", "%3f"))
                or BROKEN_LINK.match(text, match.end())):
            raise ShieldError("UNSUPPORTED_CONTENT")
        yield Candidate(match.start(), match.start() + len(body), Entity.UPI_ID, 4)

    for match in VPA.finditer(text):
        start, end = match.span()
        handle = match["handle"]
        if (handle in policy.upi_handles or _labelled(text, start, end, Entity.UPI_ID)
                or ("." not in handle and PAYMENT_BEFORE.search(text[max(0, start - 40):start]))):
            yield Candidate(start, end, Entity.UPI_ID, 4)


PHONE_GAP = r"[ .\n-]{1,3}"
# Put formatted national alternatives before the compact one. Short local-only
# numbers need a separate policy because they readily collide with order IDs.
NATIONAL_BODY = (
    rf"(?:\([0-9]{{2,5}}\)[ .-]{{0,3}}[0-9]{{3,8}}(?:{PHONE_GAP}[0-9]{{3,4}})?|"
    rf"0[0-9]{{1,4}}{PHONE_GAP}[0-9]{{6,9}}|"
    rf"0?[0-9]{{5}}{PHONE_GAP}[0-9]{{5}}|"
    rf"0?[0-9]{{2,4}}{PHONE_GAP}[0-9]{{3,4}}{PHONE_GAP}[0-9]{{3,4}}|"
    rf"[0-9]{{2,4}}{PHONE_GAP}[0-9]{{6,8}}|0?[0-9]{{10}})"
)
PHONE_SHAPE = re.compile(
    rf"(?<![a-z0-9_+])(?P<body>(?:\+|00)[ .-]{{0,3}}91[ .\n()-]{{0,3}}{NATIONAL_BODY}|"
    rf"(?:\+|00)[ .-]{{0,3}}[0-9](?:[ .\n()-]{{0,3}}[0-9]){{7,14}}|"
    rf"91[0-9]{{10}}|(?:(?:91|0){PHONE_GAP})?{NATIONAL_BODY}){ID_END}"
)


def _phone_end(text: str, start: int, end: int) -> int:
    if text[start:end].count("(") > text[start:end].count(")") and text[end:end + 1] == ")":
        end += 1
    extension = EXTENSION.match(text, end)
    return extension.end() if extension else end


def _number_evidence(dial: str) -> int:
    try:
        number = phonenumbers.parse(dial, "IN")
    except phonenumbers.NumberParseException:
        return 0
    if number.country_code == 91 and len(phonenumbers.national_significant_number(number)) != 10:
        return 0
    if phonenumbers.is_valid_number(number):
        return 2
    return int(phonenumbers.is_possible_number(number))


def phone_candidates(text: str, check_budget: Callable[[], None]) -> Iterator[Candidate]:
    evidence_by_number: dict[str, int] = {}
    for match in PHONE_SHAPE.finditer(text):
        check_budget()
        start, end = match.span()
        body = match["body"]
        labelled = _labelled(text, start, end, Entity.PHONE) or text[max(0, start - 4):start] == "tel:"
        explicit = body.startswith(("+", "00"))
        if not explicit and REFERENCE_BEFORE.search(text[max(0, start - 40):start]):
            continue
        digits = re.sub(r"[^0-9]", "", body)
        if not explicit and digits.startswith("91") and len(digits) == 12:
            dial = "+" + digits
        elif explicit:
            dial = "+" + (digits[2:] if body.startswith("00") else digits)
        else:
            dial = digits
        if dial not in evidence_by_number:
            evidence_by_number[dial] = _number_evidence(dial)
        evidence = evidence_by_number[dial]
        if evidence == 2 or (labelled and evidence == 1):
            yield Candidate(start, _phone_end(text, start, end), Entity.PHONE, 3 if labelled or explicit else 2)
