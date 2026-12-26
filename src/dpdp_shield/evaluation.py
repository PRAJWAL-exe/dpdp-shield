"""Versioned offline holdout and release-gate report. Output contains only aggregate results."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from itertools import chain
from math import sqrt
from random import Random
from statistics import quantiles
from time import perf_counter

from .checksum import aadhaar_checksum
from .filter import Redaction, redact_text
from .gateway import ShieldedModel, TextMessage
from .policy import DEFAULT_POLICY
from .detectors import Entity


CORPUS_VERSION = "synthetic-2027-01"
COUNT = 220
ENTITIES = (Entity.AADHAAR, Entity.PAN, Entity.UPI_ID, Entity.PHONE)
LOCALES = (
    ("format", "0123456789", ("Identity", "Tax record", "Payee", "Contact")),
    ("hindi", "०१२३४५६७८९", ("मेरा आधार क्रम", "पैन का", "यूपीआई आईडी", "व्हाट्सऐप नंबर")),
    ("kannada", "೦೧೨೩೪೫೬೭೮೯", ("ನನ್ನ ಆಧಾರ ಸಂಖ್ಯೆ", "ಪ್ಯಾನ್ ಕಾರ್ಡ್", "ಪಾವತಿ ವಿಳಾಸ", "ದೂರವಾಣಿ ಸಂಖ್ಯೆ")),
    ("tamil", "௦௧௨௩௪௫௬௭௮௯", ("என் ஆதார் அட்டை", "பான் அட்டை", "யுபிஐ ஐடி", "அலைபேசி எண்")),
    ("telugu", "౦౧౨౩౪౫౬౭౮౯", ("నా ఆధార్ కార్డు", "ప్యాన్ సంఖ్య", "చెల్లింపు చిరునామా", "చరవాణి నంబర్")),
)
NEAR_MISSES = ("dates", "orders", "utrs", "amounts", "codes", "emails")


@dataclass(frozen=True, slots=True)
class Case:
    text: str = field(repr=False)
    span: Redaction | None = None
    slices: tuple[str, ...] = ()


def _aadhaar(rng: Random, leading_digit: int) -> str:
    stem = f"{leading_digit}{rng.randrange(10**10):010d}"
    return next(stem + digit for digit in "0123456789" if aadhaar_checksum(stem + digit))


def _value(rng: Random, entity: Entity, variant: int, index: int, partition: int) -> str:
    if entity is Entity.AADHAAR:
        number = _aadhaar(rng, partition + 2)
        return (
            number,
            f"{number[:4]}—{number[4:8]}\u202f{number[8:]}",
            f"XXXX XXXX {number[8:]}",
            f"{number[:4]} {number[4:6]}O{number[7]} {number[8:]}",
        )[variant]
    if entity is Entity.PAN:
        number = f"{rng.randrange(1, 10000):04d}"
        series = "KQXZ"[partition] + "".join(rng.choices("KLMNPQRSTUV", k=2)) + "PX"
        return (f"{series}{number}D", f"{series[:3]}\u200b{series[3:]}-{number}-D", f"{series}XX{number[2:]}D",
                " ".join(f"{series}{number}D"))[variant]
    if entity is Entity.UPI_ID:
        user = f"offline.{partition}.{rng.randrange(10**7, 10**8)}.{index}"
        return (f"{user}@okaxis", f"{user}［at］sbi", f"{user} @ fixturebank", f"{user}%40samplebank")[variant]
    number = f"98{765 + partition}{rng.randrange(10000, 100000)}"
    return (number, f"+91 {number[:5]}\u200b-{number[5:]}", f"{number[0]}XXXX {number[5:]}",
            " ".join(number))[variant]


def _negative(rng: Random, category: str, index: int) -> str:
    if category == "dates":
        return f"Date {index % 28 + 1:02d}/{index % 12 + 1:02d}/2027"
    if category == "orders":
        return f"Order number: 987{rng.randrange(1000000, 10000000)}"
    if category == "utrs":
        return f"UTR: {_aadhaar(rng, 8)}"
    if category == "amounts":
        return f"Invoice amount ₹987{rng.randrange(1000000, 10000000)}"
    if category == "codes":
        return f"SKU QRTPX{index:04d}D"
    return f"Email: review.{index}@okaxis.example"


def _positives(seed: int, *, mixed: bool, partition: int):
    rng = Random(seed)
    for locale, alphabet, cues in LOCALES:
        digits = str.maketrans("0123456789", alphabet)
        for position, entity in enumerate(ENTITIES):
            for index in range(COUNT):
                variant = index % (2 if locale == "format" else 4)
                if mixed:
                    negative = _negative(rng, NEAR_MISSES[index % len(NEAR_MISSES)], index)
                    separator = " | " if partition == 3 else " ; "
                    head = f"{negative}{separator}{cues[position]} → "
                else:
                    head = f"📎 {cues[position]} # " if partition == 2 else f"Check {cues[position]}: "
                value = _value(rng, entity, variant, index, partition).translate(digits)
                form = ("compact", "separated", "masked-or-unfamiliar", "noisy")[variant]
                yield Case(
                    f"{head}{value} ; note-27.", Redaction(len(head), len(head) + len(value), entity),
                    (locale, form),
                )


def _negatives(seed: int):
    rng = Random(seed)
    for category in NEAR_MISSES:
        for index in range(COUNT):
            yield Case(_negative(rng, category, index), slices=(category,))


def _metric(successes: int, total: int) -> dict:
    if not total:
        return {"correct": successes, "total": total, "rate": 0.0, "wilson_95": [0.0, 1.0]}
    rate = successes / total
    z_squared = 1.96**2
    center = (rate + z_squared / (2 * total)) / (1 + z_squared / total)
    radius = 1.96 * sqrt((rate * (1 - rate) + z_squared / (4 * total)) / total) / (1 + z_squared / total)
    return {"correct": successes, "total": total, "rate": rate,
            "wilson_95": [max(0.0, center - radius), min(1.0, center + radius)]}


def evaluate(*, development: bool = False) -> dict:
    recall_seed, precision_seed, negative_seed = (111, 222, 333) if development else (982327, 331609, 224711)
    partition = 0 if development else 2
    digest = hashlib.sha256()
    recall_total: Counter = Counter()
    recall_correct: Counter = Counter()
    prediction_total: Counter = Counter()
    prediction_correct: Counter = Counter()
    clean_total: Counter = Counter()
    clean_false: Counter = Counter()
    false_spans = 0
    for name, cases in (
        ("recall", _positives(recall_seed, mixed=False, partition=partition)),
        ("precision", chain(_positives(precision_seed, mixed=True, partition=partition + 1), _negatives(negative_seed))),
    ):
        for case in cases:
            span = case.span
            label = (span.start, span.end, span.entity) if span else None
            digest.update(json.dumps([name, case.text, label, case.slices], ensure_ascii=False).encode("utf-8"))
            digest.update(b"\n")
            predictions = redact_text(case.text).spans
            if name == "recall":
                # Count full coverage separately from exact matches used for precision.
                hit = any(item.start <= span.start and item.end >= span.end
                          and item.entity in (span.entity, Entity.REDACTED) for item in predictions)
                for key in (span.entity, *(f"{span.entity}/{item}" for item in case.slices)):
                    recall_total[key] += 1
                    recall_correct[key] += hit
            else:
                for item in predictions:
                    prediction_total[item.entity] += 1
                    prediction_correct[item.entity] += item == span
                if span is None:
                    category = case.slices[0]
                    clean_total[category] += 1
                    clean_false[category] += bool(predictions)
                    false_spans += len(predictions)

    recall = {key: _metric(recall_correct[key], recall_total[key]) for key in sorted(recall_total)}
    precision = {key: _metric(prediction_correct[key], prediction_total[key])
                 for key in sorted(set(ENTITIES) | set(prediction_total))}
    gates = {
        "recall_per_entity": all(recall[key]["total"] >= 1000 and recall[key]["rate"] >= 0.995 for key in ENTITIES),
        "recall_per_slice": all(row["total"] >= 200 and row["rate"] >= 0.99
                                for key, row in recall.items() if "/" in key),
        "precision_per_entity": all(precision[key]["rate"] >= 0.98 for key in ENTITIES),
    }
    return {
        "corpus": CORPUS_VERSION, "split": "development" if development else "holdout",
        "corpus_sha256": digest.hexdigest(), "policy_version": DEFAULT_POLICY.version,
        "recall": recall, "precision": precision,
        "clean_by_slice": {key: {"messages": clean_total[key], "false_redacted_messages": clean_false[key]}
                           for key in sorted(clean_total)},
        "false_spans_per_1000_clean_messages": 1000 * false_spans / clean_total.total(),
        "gates": gates,
    }


def benchmark() -> dict:
    # Short, synthetic mixed-script fixtures and a stub transport. No network.
    line = "ಆಧಾರ್ ಸಂಖ್ಯೆ: XXXX XXXX ೧೨೩೪ | பான் எண்: AAAAA0000A | UPI: fixture@upi | फ़ोन: 9XXXX 12345\n"
    fields = {}
    for size in (4096, 65536):
        line_bytes = len(line.encode("utf-8"))
        lines, remainder = divmod(size, line_bytes)
        fields[size] = line * lines + " " * remainder
    timings = {}
    for size, text in fields.items():
        redact_text(text)
        samples = []
        for _ in range(100):
            then = perf_counter()
            redact_text(text)
            samples.append(1000 * (perf_counter() - then))
        percentiles = quantiles(samples, n=100, method="inclusive")
        timings[str(size)] = {"p95_ms": percentiles[94], "p99_ms": percentiles[98]}
    model = ShieldedModel(lambda request: len(request.messages))
    then = perf_counter()
    model.send([TextMessage("user", fields[65536])] * 4)
    timings["262144"] = {"single_stub_request_ms": 1000 * (perf_counter() - then)}
    return timings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", action="store_true", help="use the separate development seed")
    parser.add_argument("--benchmark", action="store_true", help="include local synthetic timing measurements")
    args = parser.parse_args()
    report = evaluate(development=args.development)
    if args.benchmark:
        report["benchmark"] = benchmark()
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if all(report["gates"].values()) else 1
