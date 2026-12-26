"""Verhoeff check digit for structural Aadhaar detection."""

MULTIPLY = (
    "0123456789", "1234067895", "2340178956", "3401289567", "4012395678",
    "5987604321", "6598710432", "7659821043", "8765932104", "9876543210",
)
PERMUTE = (
    "0123456789", "1576283094", "5803796142", "8916043527",
    "9453126870", "4286573901", "2793806415", "7046913258",
)


def aadhaar_checksum(digits: str) -> bool:
    checksum = 0
    for index, digit in enumerate(reversed(digits)):
        permuted = int(PERMUTE[index % 8][int(digit)])
        checksum = int(MULTIPLY[checksum][permuted])
    return checksum == 0
